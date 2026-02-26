from __future__ import annotations

from aiogram.filters.callback_data import CallbackData


class PostAction(CallbackData, prefix="post"):
    action: str  # approve, reject, edit, schedule
    post_id: int


class ScheduleDelay(CallbackData, prefix="sched"):
    hours: int
    post_id: int
