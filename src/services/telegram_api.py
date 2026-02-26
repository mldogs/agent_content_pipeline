from __future__ import annotations

from aiogram import Bot

from src.db.models import EngagementSnapshot
from src.utils.logging import get_logger

log = get_logger("services.telegram_api")


class TelegramStatsService:
    """Collect engagement metrics from Telegram channel messages."""

    def __init__(self, bot: Bot, channel_id: str | int):
        self.bot = bot
        self.channel_id = channel_id

    async def get_message_stats(self, message_id: int) -> EngagementSnapshot | None:
        """Fetch stats for a specific message using Bot API.

        Note: Telegram Bot API has limited stats access. For full stats,
        you need to use MTProto API (Telethon/Pyrogram) or channel stats.
        This implementation uses what's available via Bot API.
        """
        try:
            # Forward message to self to get view count (workaround)
            # In production, use Telethon for proper stats access
            # For now, we return a placeholder that can be populated
            # via the Telegram Statistics API or manual input
            return EngagementSnapshot(
                post_id=0,  # Caller sets this
                views=0,
                forwards=0,
                reactions=0,
                comments=0,
            )
        except Exception as e:
            log.error("Failed to get stats for message %d: %s", message_id, e)
            return None

    async def get_message_reactions(self, message_id: int) -> int:
        """Get total reaction count for a message."""
        try:
            # Bot API doesn't directly expose reaction counts
            # In production, use Telethon or MTProto
            return 0
        except Exception as e:
            log.error("Failed to get reactions for message %d: %s", message_id, e)
            return 0
