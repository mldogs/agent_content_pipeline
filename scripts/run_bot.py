#!/usr/bin/env python3
"""Run the Telegram bot (without scheduler)."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from src.bot.app import create_bot, create_dispatcher
from src.db.database import Database
from src.utils.logging import setup_logging, get_logger

log = get_logger("scripts.run_bot")


async def main() -> None:
    setup_logging()
    log.info("Starting Telegram bot")

    async with Database() as db:
        bot = create_bot()
        dp = create_dispatcher(db)

        try:
            await dp.start_polling(bot)
        finally:
            await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
