from __future__ import annotations

from datetime import datetime, timedelta

from aiogram import F, Router
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message

from src.bot.callbacks import PostAction, ScheduleDelay
from src.bot.keyboards import post_review_keyboard, schedule_keyboard
from src.bot.posting import PostPublisher
from src.db.database import Database
from src.db.repositories import PostRepository
from src.utils.config import get_channel_config
from src.utils.logging import get_logger
from src.utils.text import format_post_preview

log = get_logger("bot.handlers.admin")
router = Router(name="admin")


class EditPost(StatesGroup):
    waiting_for_text = State()


async def send_post_for_review(db: Database, bot, post_id: int, chat_id: int | str) -> None:
    """Send a post preview to admin for review."""
    posts_repo = PostRepository(db)
    post = await posts_repo.get_by_id(post_id)
    if not post:
        return

    preview = format_post_preview(post.title, post.content or "", post.id)
    keyboard = post_review_keyboard(post.id)

    archetype_info = f"\nWriter: <b>{post.writer_archetype or 'unknown'}</b>"
    media_info = f"\nMedia: {'yes' if post.media_path else 'no'}"
    header = f"<b>New post for review</b>{archetype_info}{media_info}\n{'─' * 30}\n\n"

    await bot.send_message(
        chat_id,
        header + preview,
        reply_markup=keyboard,
        parse_mode="HTML",
    )


@router.callback_query(PostAction.filter(F.action == "approve"))
async def on_approve(callback: CallbackQuery, callback_data: PostAction, db: Database) -> None:
    post_id = callback_data.post_id
    posts_repo = PostRepository(db)
    post = await posts_repo.get_by_id(post_id)
    if not post:
        await callback.answer("Post not found")
        return

    channel_cfg = get_channel_config()
    publisher = PostPublisher(callback.bot, channel_cfg["channel_id"])
    msg_id = await publisher.publish(post)

    if msg_id:
        await posts_repo.set_posted(post_id, msg_id)
        await callback.message.edit_text(
            f"Post #{post_id} published (message_id={msg_id})",
        )
        log.info("Admin approved and published post #%d", post_id)
    else:
        await callback.answer("Failed to publish")

    await callback.answer()


@router.callback_query(PostAction.filter(F.action == "reject"))
async def on_reject(callback: CallbackQuery, callback_data: PostAction, db: Database) -> None:
    post_id = callback_data.post_id
    posts_repo = PostRepository(db)
    await posts_repo.update_status(post_id, "rejected")
    await callback.message.edit_text(f"Post #{post_id} rejected.")
    log.info("Admin rejected post #%d", post_id)
    await callback.answer()


@router.callback_query(PostAction.filter(F.action == "schedule"))
async def on_schedule(callback: CallbackQuery, callback_data: PostAction) -> None:
    keyboard = schedule_keyboard(callback_data.post_id)
    await callback.message.edit_reply_markup(reply_markup=keyboard)
    await callback.answer("Choose delay:")


@router.callback_query(ScheduleDelay.filter())
async def on_schedule_delay(
    callback: CallbackQuery, callback_data: ScheduleDelay, db: Database
) -> None:
    post_id = callback_data.post_id
    scheduled_at = datetime.utcnow() + timedelta(hours=callback_data.hours)

    posts_repo = PostRepository(db)
    await posts_repo.schedule(post_id, scheduled_at.isoformat())

    await callback.message.edit_text(
        f"Post #{post_id} scheduled for {scheduled_at.strftime('%Y-%m-%d %H:%M')} UTC"
    )
    log.info("Admin scheduled post #%d for %s", post_id, scheduled_at)
    await callback.answer()


@router.callback_query(PostAction.filter(F.action == "edit"))
async def on_edit(
    callback: CallbackQuery, callback_data: PostAction, state: FSMContext
) -> None:
    await state.set_state(EditPost.waiting_for_text)
    await state.update_data(post_id=callback_data.post_id)
    await callback.message.edit_text(
        f"Send the edited text for post #{callback_data.post_id}:"
    )
    await callback.answer()


@router.message(EditPost.waiting_for_text)
async def on_edit_text(message: Message, state: FSMContext, db: Database) -> None:
    data = await state.get_data()
    post_id = data["post_id"]

    posts_repo = PostRepository(db)
    await posts_repo.update_content(post_id, message.html_text)

    keyboard = post_review_keyboard(post_id)
    await message.answer(
        f"Post #{post_id} updated. Review again:",
        reply_markup=keyboard,
    )
    await state.clear()
    log.info("Admin edited post #%d", post_id)
