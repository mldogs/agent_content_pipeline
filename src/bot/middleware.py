from __future__ import annotations

from typing import Any, Awaitable, Callable

from aiogram import BaseMiddleware
from aiogram.types import Message, CallbackQuery, TelegramObject

from src.utils.config import get_env
from src.utils.logging import get_logger

log = get_logger("bot.middleware")


class AdminOnlyMiddleware(BaseMiddleware):
    """Only allow messages from admin users."""

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: dict[str, Any],
    ) -> Any:
        admin_id = int(get_env("ADMIN_CHAT_ID"))

        user_id = None
        if isinstance(event, Message):
            user_id = event.from_user.id if event.from_user else None
        elif isinstance(event, CallbackQuery):
            user_id = event.from_user.id if event.from_user else None

        if user_id is not None and user_id != admin_id:
            log.warning("Unauthorized access attempt from user %d", user_id)
            return None

        return await handler(event, data)
