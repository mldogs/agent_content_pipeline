from __future__ import annotations

from aiogram import Router
from aiogram.filters import Command
from aiogram.types import Message

from src.db.database import Database
from src.db.repositories import PipelineRunRepository, PostRepository, TopicRepository
from src.pipeline.orchestrator import PipelineOrchestrator
from src.services.openrouter import OpenRouterClient
from src.utils.logging import get_logger

log = get_logger("bot.handlers.commands")
router = Router(name="commands")


@router.message(Command("start"))
async def cmd_start(message: Message) -> None:
    await message.answer(
        "<b>Content Pipeline Bot</b>\n\n"
        "Commands:\n"
        "/status — Pipeline status\n"
        "/queue — Posts in review\n"
        "/stats — Recent pipeline stats\n"
        "/research — Run research pipeline now\n",
        parse_mode="HTML",
    )


@router.message(Command("status"))
async def cmd_status(message: Message, db: Database) -> None:
    topics_repo = TopicRepository(db)
    posts_repo = PostRepository(db)

    raw = await topics_repo.get_by_status("raw")
    scored = await topics_repo.get_by_status("scored")
    approved = await topics_repo.get_by_status("approved")
    assigned = await topics_repo.get_by_status("assigned")

    drafts = await posts_repo.get_by_status("draft")
    review = await posts_repo.get_by_status("review")
    scheduled = await posts_repo.get_by_status("scheduled")
    posted = await posts_repo.get_by_status("posted")

    text = (
        "<b>Pipeline Status</b>\n\n"
        f"<b>Topics:</b>\n"
        f"  Raw: {len(raw)}\n"
        f"  Scored: {len(scored)}\n"
        f"  Approved: {len(approved)}\n"
        f"  Assigned: {len(assigned)}\n\n"
        f"<b>Posts:</b>\n"
        f"  Drafts: {len(drafts)}\n"
        f"  In review: {len(review)}\n"
        f"  Scheduled: {len(scheduled)}\n"
        f"  Posted: {len(posted)}"
    )
    await message.answer(text, parse_mode="HTML")


@router.message(Command("queue"))
async def cmd_queue(message: Message, db: Database) -> None:
    from src.bot.handlers.admin import send_post_for_review

    posts_repo = PostRepository(db)
    review_posts = await posts_repo.get_by_status("review")

    if not review_posts:
        await message.answer("No posts in review queue.")
        return

    await message.answer(f"<b>{len(review_posts)} posts in review:</b>", parse_mode="HTML")
    for post in review_posts[:10]:
        await send_post_for_review(db, message.bot, post.id, message.chat.id)


@router.message(Command("stats"))
async def cmd_stats(message: Message, db: Database) -> None:
    runs_repo = PipelineRunRepository(db)
    recent = await runs_repo.get_recent(limit=20)

    if not recent:
        await message.answer("No pipeline runs yet.")
        return

    lines = ["<b>Recent Pipeline Runs</b>\n"]
    for run in recent[:15]:
        status_icon = {"success": "OK", "error": "ERR", "started": "..."}.get(run.status, "?")
        duration = f" ({run.duration_ms}ms)" if run.duration_ms else ""
        lines.append(f"[{status_icon}] {run.stage}/{run.agent}{duration}")

    await message.answer("\n".join(lines), parse_mode="HTML")


@router.message(Command("research"))
async def cmd_research(message: Message, db: Database) -> None:
    await message.answer("Starting research pipeline...")

    try:
        openrouter = OpenRouterClient()
    except ValueError:
        openrouter = None

    orchestrator = PipelineOrchestrator(db, openrouter)
    result = await orchestrator.run_full()

    text = (
        f"<b>Pipeline Complete</b>\n\n"
        f"Topics found: {result.topics_found}\n"
        f"Topics approved: {result.topics_approved}\n"
        f"Topics assigned: {result.topics_assigned}\n"
        f"Posts written: {result.posts_written}\n"
        f"Posts with media: {result.posts_with_media}"
    )
    if result.errors:
        text += "\n\n<b>Errors:</b>\n" + "\n".join(result.errors[:5])

    await message.answer(text, parse_mode="HTML")
