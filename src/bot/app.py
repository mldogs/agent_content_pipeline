from __future__ import annotations

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.fsm.storage.memory import MemoryStorage

from src.bot.handlers import admin, commands, comments
from src.bot.middleware import AdminOnlyMiddleware
from src.db.database import Database
from src.utils.config import get_env
from src.utils.logging import get_logger

log = get_logger("bot.app")


def create_bot() -> Bot:
    token = get_env("TELEGRAM_BOT_TOKEN")
    return Bot(token=token, default=DefaultBotProperties(parse_mode="HTML"))


def create_dispatcher(db: Database) -> Dispatcher:
    dp = Dispatcher(storage=MemoryStorage())

    # Inject database into handler context
    dp["db"] = db

    # Register middleware
    dp.message.middleware(AdminOnlyMiddleware())
    dp.callback_query.middleware(AdminOnlyMiddleware())

    # Register routers — commands first, then admin, then comments
    dp.include_router(commands.router)
    dp.include_router(admin.router)
    dp.include_router(comments.router)

    return dp


async def notify_admin_new_posts(db: Database, bot: Bot) -> None:
    """Send review notifications for any posts in review status."""
    from src.bot.handlers.admin import send_post_for_review
    from src.db.repositories import PostRepository

    admin_chat_id = get_env("ADMIN_CHAT_ID")
    posts_repo = PostRepository(db)
    review_posts = await posts_repo.get_by_status("review")

    for post in review_posts:
        await send_post_for_review(db, bot, post.id, admin_chat_id)
