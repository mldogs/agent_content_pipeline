#!/usr/bin/env python3
"""Manually collect engagement metrics for posted content."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from src.bot.app import create_bot
from src.db.database import Database
from src.pipeline.engagement import EngagementCollector
from src.utils.logging import setup_logging, get_logger

log = get_logger("scripts.collect_engagement")


async def main() -> None:
    setup_logging()
    log.info("Collecting engagement metrics")

    async with Database() as db:
        bot = create_bot()

        collector = EngagementCollector(db, bot)
        results = await collector.collect_all_due()

        for snapshot_type, count in results.items():
            log.info("  %s: %d snapshots collected", snapshot_type, count)

        total = sum(results.values())
        log.info("Total snapshots collected: %d", total)

        await bot.session.close()


if __name__ == "__main__":
    asyncio.run(main())
