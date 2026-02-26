from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any

from src.db.database import Database
from src.db.repositories import PipelineRunRepository
from src.utils.config import get_pipeline_config
from src.utils.logging import get_logger

log = get_logger("agents.base")


@dataclass
class AgentResult:
    success: bool
    data: dict | None = None
    error: str | None = None
    duration_ms: int = 0
    raw_output: str = ""


class BaseAgent:
    """Base class for all Claude CLI agents."""

    agent_name: str = "base"
    stage: str = "unknown"

    def __init__(self, db: Database):
        self.db = db
        self.pipeline_runs = PipelineRunRepository(db)
        self._pipeline_config = get_pipeline_config()

    @property
    def agent_config(self) -> dict:
        return self._pipeline_config.get(self.agent_name, {})

    @property
    def max_turns(self) -> int:
        return self.agent_config.get("max_turns", 1)

    @property
    def timeout(self) -> int:
        return self.agent_config.get("timeout_seconds", 300)

    @property
    def retry_config(self) -> dict:
        return self._pipeline_config.get("retry", {})

    def _load_system_prompt(self, config: dict) -> str:
        return config.get("system_prompt", "")

    def _load_output_schema(self, config: dict) -> dict | None:
        return config.get("output_schema")

    def _build_command(
        self,
        user_prompt: str,
        system_prompt: str,
        output_schema: dict | None = None,
        allowed_tools: list[str] | None = None,
    ) -> list[str]:
        cmd = [
            "claude",
            "--print",
            user_prompt,
            "--output-format", "json",
            "--system-prompt", system_prompt,
            "--max-turns", str(self.max_turns),
        ]
        if output_schema:
            cmd.extend(["--json-schema", json.dumps(output_schema)])
        if allowed_tools:
            cmd.extend(["--allowedTools", ",".join(allowed_tools)])
        return cmd

    async def _invoke_cli(
        self,
        user_prompt: str,
        system_prompt: str,
        output_schema: dict | None = None,
        allowed_tools: list[str] | None = None,
    ) -> AgentResult:
        cmd = self._build_command(user_prompt, system_prompt, output_schema, allowed_tools)

        start = time.monotonic()
        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, stderr = await asyncio.wait_for(
                process.communicate(), timeout=self.timeout
            )
        except asyncio.TimeoutError:
            duration_ms = int((time.monotonic() - start) * 1000)
            return AgentResult(
                success=False,
                error=f"Agent timed out after {self.timeout}s",
                duration_ms=duration_ms,
            )
        except Exception as e:
            duration_ms = int((time.monotonic() - start) * 1000)
            return AgentResult(
                success=False,
                error=str(e),
                duration_ms=duration_ms,
            )

        duration_ms = int((time.monotonic() - start) * 1000)
        raw = stdout.decode("utf-8", errors="replace").strip()

        if process.returncode != 0:
            err = stderr.decode("utf-8", errors="replace").strip()
            return AgentResult(
                success=False,
                error=f"Exit code {process.returncode}: {err}",
                duration_ms=duration_ms,
                raw_output=raw,
            )

        try:
            parsed = json.loads(raw)
            # claude --print --output-format json wraps in {"type":"result","result":"..."}
            result_text = parsed.get("result", raw)
            # The result itself may be JSON string that needs parsing
            if isinstance(result_text, str):
                try:
                    data = json.loads(result_text)
                except json.JSONDecodeError:
                    data = {"text": result_text}
            else:
                data = result_text
        except json.JSONDecodeError:
            data = {"text": raw}

        return AgentResult(success=True, data=data, duration_ms=duration_ms, raw_output=raw)

    async def invoke(
        self,
        user_prompt: str,
        system_prompt: str,
        output_schema: dict | None = None,
        allowed_tools: list[str] | None = None,
        input_data: Any = None,
    ) -> AgentResult:
        """Invoke agent with retry and pipeline logging."""
        run_id = await self.pipeline_runs.start(self.stage, self.agent_name, input_data)

        retries = self.retry_config.get("max_retries", 3)
        backoffs = self.retry_config.get("backoff_seconds", [30, 60, 120])

        last_result = None
        for attempt in range(retries):
            log.info(
                "Agent %s attempt %d/%d", self.agent_name, attempt + 1, retries
            )
            result = await self._invoke_cli(
                user_prompt, system_prompt, output_schema, allowed_tools
            )
            last_result = result

            if result.success:
                await self.pipeline_runs.finish(
                    run_id, "success", result.data, duration_ms=result.duration_ms
                )
                return result

            log.warning(
                "Agent %s attempt %d failed: %s",
                self.agent_name, attempt + 1, result.error,
            )
            if attempt < retries - 1:
                wait = backoffs[min(attempt, len(backoffs) - 1)]
                log.info("Retrying in %ds...", wait)
                await asyncio.sleep(wait)

        await self.pipeline_runs.finish(
            run_id, "error", error=last_result.error, duration_ms=last_result.duration_ms
        )
        return last_result
