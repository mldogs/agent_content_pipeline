from __future__ import annotations

from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

from src.bot.callbacks import PostAction, ScheduleDelay


def post_review_keyboard(post_id: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[
        [
            InlineKeyboardButton(
                text="Approve & Post",
                callback_data=PostAction(action="approve", post_id=post_id).pack(),
            ),
            InlineKeyboardButton(
                text="Schedule",
                callback_data=PostAction(action="schedule", post_id=post_id).pack(),
            ),
        ],
        [
            InlineKeyboardButton(
                text="Edit",
                callback_data=PostAction(action="edit", post_id=post_id).pack(),
            ),
            InlineKeyboardButton(
                text="Reject",
                callback_data=PostAction(action="reject", post_id=post_id).pack(),
            ),
        ],
    ])


def schedule_keyboard(post_id: int) -> InlineKeyboardMarkup:
    options = [
        (1, "1h"), (3, "3h"), (6, "6h"), (12, "12h"), (24, "24h"),
    ]
    buttons = [
        InlineKeyboardButton(
            text=label,
            callback_data=ScheduleDelay(hours=hours, post_id=post_id).pack(),
        )
        for hours, label in options
    ]
    return InlineKeyboardMarkup(inline_keyboard=[buttons])
