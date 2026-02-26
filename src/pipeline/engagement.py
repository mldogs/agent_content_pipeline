from __future__ import annotations

from datetime import datetime, timedelta

from aiogram import Bot

from src.db.database import Database
from src.db.models import EngagementSnapshot
from src.db.repositories import EngagementRepository, PostRepository
from src.services.telegram_api import TelegramStatsService
from src.utils.config import get_channel_config, get_pipeline_config
from src.utils.logging import get_logger

log = get_logger("pipeline.engagement")

# How long after posting each snapshot type should be collected
SNAPSHOT_DELAYS = {
    "24h": timedelta(hours=24),
    "48h": timedelta(hours=48),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


class EngagementCollector:
    """Collects engagement metrics for posted content at scheduled intervals."""

    def __init__(self, db: Database, bot: Bot):
        self.db = db
        self.posts_repo = PostRepository(db)
        self.engagement_repo = EngagementRepository(db)
        channel_cfg = get_channel_config()
        self.stats_service = TelegramStatsService(bot, channel_cfg["channel_id"])

    async def collect_snapshot(self, snapshot_type: str) -> int:
        """Collect a specific snapshot type for eligible posts. Returns count collected."""
        posts = await self.posts_repo.get_for_engagement(snapshot_type)
        delay = SNAPSHOT_DELAYS.get(snapshot_type)

        collected = 0
        for post in posts:
            if not post.telegram_message_id:
                continue

            # Check if enough time has passed since posting
            if post.posted_at and delay:
                posted_dt = datetime.fromisoformat(str(post.posted_at))
                if datetime.utcnow() < posted_dt + delay:
                    continue

            stats = await self.stats_service.get_message_stats(post.telegram_message_id)
            if stats is None:
                continue

            snapshot = EngagementSnapshot(
                post_id=post.id,
                snapshot_type=snapshot_type,
                views=stats.views,
                forwards=stats.forwards,
                reactions=stats.reactions,
                comments=stats.comments,
            )
            await self.engagement_repo.upsert(snapshot)
            collected += 1
            log.info(
                "Collected %s snapshot for post #%d: views=%d, forwards=%d",
                snapshot_type, post.id, stats.views, stats.forwards,
            )

        return collected

    async def collect_all_due(self) -> dict[str, int]:
        """Collect all due snapshots. Returns counts per snapshot type."""
        pipeline_cfg = get_pipeline_config()
        snapshot_types = pipeline_cfg.get("engagement_snapshots", ["24h", "48h", "7d", "30d"])

        results = {}
        for st in snapshot_types:
            count = await self.collect_snapshot(st)
            results[st] = count
            if count > 0:
                log.info("Collected %d '%s' snapshots", count, st)

        return results
