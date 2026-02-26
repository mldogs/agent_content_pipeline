#!/usr/bin/env python3
"""One-shot pipeline run: research → edit → manage → write → design."""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

from src.db.database import Database
from src.pipeline.orchestrator import PipelineOrchestrator
from src.services.openrouter import OpenRouterClient
from src.utils.logging import setup_logging, get_logger

log = get_logger("scripts.run_pipeline")


async def main() -> None:
    setup_logging()
    log.info("Starting one-shot pipeline run")

    async with Database() as db:
        try:
            openrouter = OpenRouterClient()
        except ValueError:
            log.warning("OPENROUTER_API_KEY not set, running without image generation")
            openrouter = None

        orchestrator = PipelineOrchestrator(db, openrouter)
        result = await orchestrator.run_full()

        log.info("Pipeline result: %s", result)
        if result.errors:
            log.error("Errors: %s", result.errors)

        if openrouter:
            await openrouter.close()


if __name__ == "__main__":
    asyncio.run(main())
