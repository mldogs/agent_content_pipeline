from __future__ import annotations

from aiogram import Bot
from apscheduler.schedulers.asyncio import AsyncIOScheduler

from src.db.database import Database
from src.db.repositories import PostRepository
from src.pipeline.engagement import EngagementCollector
from src.pipeline.orchestrator import PipelineOrchestrator
from src.services.openrouter import OpenRouterClient
from src.utils.config import get_channel_config, get_env
from src.utils.logging import get_logger

log = get_logger("pipeline.scheduler")


class PipelineScheduler:
    """APScheduler-based scheduler for pipeline tasks."""

    def __init__(self, db: Database, bot: Bot):
        self.db = db
        self.bot = bot
        self.scheduler = AsyncIOScheduler()
        self._admin_chat_id = get_env("ADMIN_CHAT_ID")

    def setup(self) -> None:
        channel_cfg = get_channel_config()
        schedule = channel_cfg.get("schedule", {})
        cron_expr = schedule.get("research_cron", "0 9 * * *")
        parts = cron_expr.split()

        # Research + full pipeline
        self.scheduler.add_job(
            self._run_pipeline,
            "cron",
            minute=parts[0] if len(parts) > 0 else "0",
            hour=parts[1] if len(parts) > 1 else "9",
            day=parts[2] if len(parts) > 2 else "*",
            month=parts[3] if len(parts) > 3 else "*",
            day_of_week=parts[4] if len(parts) > 4 else "*",
            id="pipeline_research",
            name="Content research pipeline",
        )

        # Scheduled posts check — every 5 minutes
        self.scheduler.add_job(
            self._publish_scheduled,
            "interval",
            minutes=5,
            id="publish_scheduled",
            name="Publish scheduled posts",
        )

        # Engagement collection — every hour
        self.scheduler.add_job(
            self._collect_engagement,
            "interval",
            hours=1,
            id="collect_engagement",
            name="Collect engagement metrics",
        )

        log.info("Scheduler configured: research=%s", cron_expr)

    def start(self) -> None:
        self.scheduler.start()
        log.info("Scheduler started")

    def shutdown(self) -> None:
        self.scheduler.shutdown(wait=False)
        log.info("Scheduler shut down")

    async def _run_pipeline(self) -> None:
        log.info("Scheduled pipeline run starting")
        try:
            openrouter = OpenRouterClient()
            orchestrator = PipelineOrchestrator(self.db, openrouter)
            result = await orchestrator.run_full()
            log.info("Pipeline run complete: %s", result)

            if result.posts_written > 0:
                await self.bot.send_message(
                    self._admin_chat_id,
                    f"Pipeline complete: {result.posts_written} new posts in review queue.",
                )
            if result.errors:
                await self.bot.send_message(
                    self._admin_chat_id,
                    f"Pipeline errors:\n" + "\n".join(result.errors[:5]),
                )
        except Exception as e:
            log.exception("Pipeline run failed")
            try:
                await self.bot.send_message(
                    self._admin_chat_id,
                    f"Pipeline CRITICAL ERROR: {e}",
                )
            except Exception:
                log.exception("Failed to send alert")

    async def _publish_scheduled(self) -> None:
        from src.bot.posting import PostPublisher

        posts_repo = PostRepository(self.db)
        ready = await posts_repo.get_scheduled_ready()
        if not ready:
            return

        channel_cfg = get_channel_config()
        publisher = PostPublisher(self.bot, channel_cfg["channel_id"])

        for post in ready:
            try:
                msg_id = await publisher.publish(post)
                if msg_id:
                    await posts_repo.set_posted(post.id, msg_id)
                    log.info("Published scheduled post #%d", post.id)
            except Exception as e:
                log.error("Failed to publish scheduled post #%d: %s", post.id, e)

    async def _collect_engagement(self) -> None:
        try:
            collector = EngagementCollector(self.db, self.bot)
            results = await collector.collect_all_due()
            total = sum(results.values())
            if total > 0:
                log.info("Engagement collection: %s", results)
        except Exception:
            log.exception("Engagement collection failed")
