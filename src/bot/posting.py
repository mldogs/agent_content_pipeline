from __future__ import annotations

from pathlib import Path

from aiogram import Bot
from aiogram.types import FSInputFile

from src.db.models import Post
from src.utils.logging import get_logger
from src.utils.text import truncate

log = get_logger("bot.posting")


class PostPublisher:
    """Publishes posts to the Telegram channel."""

    def __init__(self, bot: Bot, channel_id: str | int):
        self.bot = bot
        self.channel_id = channel_id

    async def publish(self, post: Post) -> int | None:
        """Publish a post to the channel. Returns telegram message ID."""
        content = truncate(post.content or "", max_length=4096)

        if post.media_path and Path(post.media_path).exists():
            photo = FSInputFile(post.media_path)
            # Telegram caption limit is 1024 chars
            if len(content) <= 1024:
                msg = await self.bot.send_photo(
                    self.channel_id,
                    photo=photo,
                    caption=content,
                    parse_mode="HTML",
                )
            else:
                # Send photo first, then text
                await self.bot.send_photo(self.channel_id, photo=photo)
                msg = await self.bot.send_message(
                    self.channel_id,
                    text=content,
                    parse_mode="HTML",
                )
        else:
            msg = await self.bot.send_message(
                self.channel_id,
                text=content,
                parse_mode="HTML",
            )

        log.info("Published post #%d as message %d", post.id, msg.message_id)
        return msg.message_id
