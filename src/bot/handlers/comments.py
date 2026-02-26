from __future__ import annotations

from aiogram import F, Router
from aiogram.types import Message

from src.agents.comment_reply import CommentReplyAgent
from src.db.database import Database
from src.db.repositories import CommentReplyRepository, PostRepository
from src.utils.config import get_env
from src.utils.logging import get_logger

log = get_logger("bot.handlers.comments")
router = Router(name="comments")


@router.message(F.reply_to_message)
async def on_discussion_reply(message: Message, db: Database) -> None:
    """Handle replies in the discussion group linked to the channel."""
    # Only process messages in the discussion group
    discussion_group_id = get_env("DISCUSSION_GROUP_ID", "")
    if not discussion_group_id or str(message.chat.id) != discussion_group_id:
        return

    # The original channel post is forwarded to discussion group
    # reply_to_message.forward_from_message_id links back to channel message
    reply_to = message.reply_to_message
    if not reply_to:
        return

    # Find the original channel message ID
    forward_msg_id = reply_to.forward_from_message_id
    if not forward_msg_id:
        return

    # Don't reply to our own messages
    if message.from_user and message.from_user.id == message.bot.id:
        return

    posts_repo = PostRepository(db)
    post = await posts_repo.get_by_telegram_message_id(forward_msg_id)
    if not post:
        return

    comment_text = message.text or message.caption or ""
    if not comment_text.strip():
        return

    # Check if already replied
    replies_repo = CommentReplyRepository(db)
    if await replies_repo.exists_for_comment(message.message_id):
        return

    log.info("Processing comment on post #%d: %s", post.id, comment_text[:100])

    agent = CommentReplyAgent(db)
    result = await agent.run(
        post_id=post.id,
        comment_text=comment_text,
        comment_message_id=message.message_id,
    )

    if not result.success:
        log.error("Comment reply failed: %s", result.error)
        return

    if result.data.get("skip"):
        return

    reply_text = result.data.get("reply", "")
    if not reply_text:
        return

    try:
        sent = await message.reply(reply_text, parse_mode="HTML")
        reply_id = result.data.get("reply_id")
        if reply_id:
            await replies_repo.set_replied(reply_id, reply_text, sent.message_id)
        log.info("Replied to comment %d on post #%d", message.message_id, post.id)
    except Exception as e:
        log.error("Failed to send reply: %s", e)
