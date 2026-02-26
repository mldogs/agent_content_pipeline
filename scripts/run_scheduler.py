#!/usr/bin/env python3
"""Run the Telegram bot with APScheduler for automated pipeline + engagement."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from src.bot.app import create_bot, create_dispatcher
from src.db.database import Database
from src.pipeline.scheduler import PipelineScheduler
from src.utils.logging import setup_logging, get_logger

log = get_logger("scripts.run_scheduler")


async def main() -> None:
    setup_logging()
    log.info("Starting bot + scheduler")

    async with Database() as db:
        bot = create_bot()
        dp = create_dispatcher(db)

        scheduler = PipelineScheduler(db, bot)
        scheduler.setup()
        scheduler.start()

        try:
            await dp.start_polling(bot)
        finally:
            scheduler.shutdown()
            await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
