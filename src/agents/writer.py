"""Writer agent with ReAct (Reason + Act) loop.

Each writer archetype is a directory with:
  - soul.md     — persona / personality definition
  - config.json — tools, retriever config, output schema, writing instructions

The ReAct loop:
  1. Build system prompt from soul.md + writing instructions + tool descriptions
  2. Call Claude CLI with the conversation so far
  3. Parse response for tool calls or final answer
  4. If tool call → execute tool → feed result back → repeat
  5. If final answer → parse JSON output → save post
"""
from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

from src.agents.base import AgentResult, BaseAgent
from src.db.database import Database
from src.db.models import Post
from src.db.repositories import PostRepository, TopicRepository
from src.services.retriever import CorpusRetriever, RetrieverResult
from src.utils.config import load_writer_config
from src.utils.logging import get_logger

log = get_logger("agents.writer")

_TOOL_DESCRIPTIONS = {
    "search_works": {
        "name": "search_works",
        "description": "Поиск по корпусу работ автора (книги, статьи, цитаты). Возвращает релевантные отрывки.",
        "parameters": {
            "query": "Поисковый запрос (RU/EN)",
            "top_k": "Количество результатов (по умолчанию 3)",
        },
    },
    "web_search": {
        "name": "web_search",
        "description": "Поиск в интернете для получения актуальной информации, фактов, статистики.",
        "parameters": {
            "query": "Поисковый запрос",
        },
    },
}


class WriterAgent(BaseAgent):
    agent_name = "writer"
    stage = "write"

    def __init__(self, db: Database, archetype: str):
        super().__init__(db)
        self.archetype = archetype
        self.topics_repo = TopicRepository(db)
        self.posts_repo = PostRepository(db)
        self._config = load_writer_config(archetype)
        self._retriever: CorpusRetriever | None = None

        # Setup retriever if enabled
        retriever_cfg = self._config.get("retriever", {})
        if retriever_cfg.get("enabled"):
            index_dir = retriever_cfg.get("index_dir", f"data/retriever/{archetype}")
            # Resolve relative to project root
            if not Path(index_dir).is_absolute():
                index_dir = Path(__file__).parents[2] / index_dir
            self._retriever = CorpusRetriever(
                index_dir=index_dir,
                mode=retriever_cfg.get("mode", "hybrid_rrf"),
            )

    @property
    def react_config(self) -> dict:
        return self._config.get("react", {})

    @property
    def max_iterations(self) -> int:
        return self.react_config.get("max_iterations", 5)

    @property
    def react_timeout(self) -> int:
        return self.react_config.get("timeout_seconds", 600)

    def _build_system_prompt(self, topic_context: str) -> str:
        """Build full system prompt from soul.md + writing instructions + tools."""
        parts = []

        # 1. Soul / persona
        soul = self._config.get("soul", "")
        if soul:
            parts.append(soul)

        # 2. Writing instructions
        writing = self._config.get("writing_instructions", "")
        if writing:
            parts.append(f"\n\n--- ИНСТРУКЦИИ ПО НАПИСАНИЮ ---\n{writing}")

        # 3. Available tools
        tools_cfg = self._config.get("tools", {})
        enabled_tools = [name for name, enabled in tools_cfg.items() if enabled]
        if enabled_tools:
            tools_block = self._format_tools_block(enabled_tools)
            parts.append(f"\n\n--- ДОСТУПНЫЕ ИНСТРУМЕНТЫ ---\n{tools_block}")

        # 4. Task instructions
        parts.append(f"""

--- ЗАДАЧА ---
Тебе дана тема для поста в Telegram-канал. Напиши пост от своего лица.

{topic_context}

ПРОЦЕСС РАБОТЫ (ReAct):
1. Подумай о теме и определи, нужна ли дополнительная информация
2. Если нужна — вызови инструмент через JSON-формат (см. ниже)
3. Получив результат, продолжи рассуждение
4. Когда готов — верни финальный ответ

ФОРМАТ ВЫЗОВА ИНСТРУМЕНТА:
Если хочешь вызвать инструмент, верни JSON:
{{"action": "tool_call", "tool": "<имя_инструмента>", "input": {{"query": "..."}}}}

ФОРМАТ ФИНАЛЬНОГО ОТВЕТА:
Когда пост готов, верни JSON:
{{"action": "final_answer", "output": {{"title": "...", "content": "...<HTML для Telegram>...", "hashtags": ["..."]}}}}

ВАЖНО: Возвращай ТОЛЬКО JSON, без дополнительного текста.""")

        return "\n".join(parts)

    def _format_tools_block(self, enabled_tools: list[str]) -> str:
        lines = []
        for tool_name in enabled_tools:
            desc = _TOOL_DESCRIPTIONS.get(tool_name)
            if desc:
                params = ", ".join(f'{k}: {v}' for k, v in desc["parameters"].items())
                lines.append(f'- **{desc["name"]}**: {desc["description"]}\n  Параметры: {params}')

                # Note about retriever availability
                if tool_name == "search_works" and self._retriever and not self._retriever.available:
                    lines.append("  (Индекс пока не создан — инструмент вернёт пустой результат)")
        return "\n".join(lines)

    async def _execute_tool(self, tool_name: str, tool_input: dict) -> str:
        """Execute a tool call and return result as string."""
        if tool_name == "search_works":
            return await self._tool_search_works(tool_input)
        elif tool_name == "web_search":
            return await self._tool_web_search(tool_input)
        else:
            return f"Неизвестный инструмент: {tool_name}"

    async def _tool_search_works(self, input_data: dict) -> str:
        """Search the writer's corpus."""
        if not self._retriever:
            return "(Корпус работ не подключен для этого автора)"

        query = input_data.get("query", "")
        top_k = min(input_data.get("top_k", 3), 10)

        try:
            results = await self._retriever.search(query, top_k=top_k)
        except Exception as e:
            log.warning("Retriever search failed: %s", e)
            return f"(Ошибка поиска: {e})"

        if not results:
            return "(По корпусу ничего релевантного не найдено)"

        lines = []
        for i, r in enumerate(results, 1):
            score_str = f" (score={r.score:.4f})" if r.score else ""
            text = r.text[:1400] if len(r.text) > 1400 else r.text
            lines.append(f"[{i}] {r.source}{score_str}\n{text}")

        return "\n\n---\n\n".join(lines)

    async def _tool_web_search(self, input_data: dict) -> str:
        """Web search via Claude CLI with WebSearch tool."""
        query = input_data.get("query", "")
        if not query:
            return "(Пустой поисковый запрос)"

        cmd = [
            "claude", "--print",
            json.dumps({"task": "search", "query": query}),
            "--output-format", "json",
            "--system-prompt", f"Найди информацию по запросу и верни краткую выжимку фактов. Запрос: {query}",
            "--max-turns", "3",
            "--allowedTools", "WebSearch,WebFetch",
        ]

        try:
            process = await asyncio.create_subprocess_exec(
                *cmd,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
            )
            stdout, _ = await asyncio.wait_for(process.communicate(), timeout=120)
            raw = stdout.decode("utf-8", errors="replace").strip()

            try:
                parsed = json.loads(raw)
                text = parsed.get("result", raw)
                if isinstance(text, str):
                    return text[:3000]
                return json.dumps(text, ensure_ascii=False)[:3000]
            except json.JSONDecodeError:
                return raw[:3000]
        except asyncio.TimeoutError:
            return "(Поиск превысил таймаут)"
        except Exception as e:
            return f"(Ошибка поиска: {e})"

    def _parse_response(self, data: dict) -> tuple[str, dict]:
        """Parse agent response. Returns (action_type, payload).

        action_type: 'tool_call' | 'final_answer' | 'unknown'
        """
        action = data.get("action", "")

        if action == "tool_call":
            return "tool_call", {
                "tool": data.get("tool", ""),
                "input": data.get("input", {}),
            }
        elif action == "final_answer":
            return "final_answer", data.get("output", data)

        # Fallback: if response has title+content, treat as final answer
        if "title" in data and "content" in data:
            return "final_answer", data

        # If response has text field, it might be a non-structured response
        if "text" in data:
            return "unknown", data

        return "unknown", data

    async def run(self, topic_id: int) -> AgentResult:
        """Write a post using the ReAct loop."""
        topic = await self.topics_repo.get_by_id(topic_id)
        if not topic:
            return AgentResult(success=False, error=f"Topic #{topic_id} not found")

        topic_context = (
            f"Тема: {topic.title}\n"
            f"Краткое описание: {topic.summary or 'нет'}\n"
        )
        if topic.raw_data:
            try:
                raw = json.loads(topic.raw_data)
                if raw.get("angle"):
                    topic_context += f"Предложенный угол подачи: {raw['angle']}\n"
                if raw.get("sources"):
                    topic_context += f"Источники: {', '.join(raw['sources'][:5])}\n"
            except (json.JSONDecodeError, TypeError):
                pass

        system_prompt = self._build_system_prompt(topic_context)

        # Log pipeline run
        run_id = await self.pipeline_runs.start(
            self.stage, f"writer.{self.archetype}",
            {"topic_id": topic_id, "archetype": self.archetype},
        )

        start = time.monotonic()
        conversation_history: list[str] = []

        try:
            result_data = await self._react_loop(system_prompt, topic_context, conversation_history)
        except Exception as e:
            duration_ms = int((time.monotonic() - start) * 1000)
            await self.pipeline_runs.finish(run_id, "error", error=str(e), duration_ms=duration_ms)
            return AgentResult(success=False, error=str(e), duration_ms=duration_ms)

        duration_ms = int((time.monotonic() - start) * 1000)

        if result_data is None:
            await self.pipeline_runs.finish(run_id, "error", error="No final answer", duration_ms=duration_ms)
            return AgentResult(success=False, error="Writer did not produce a final answer", duration_ms=duration_ms)

        # Save post
        post = Post(
            topic_id=topic_id,
            writer_archetype=self.archetype,
            title=result_data.get("title"),
            content=result_data.get("content", ""),
            status="draft",
        )
        post_id = await self.posts_repo.create(post)
        await self.topics_repo.update_status(topic_id, "completed")

        result_data["post_id"] = post_id
        await self.pipeline_runs.finish(run_id, "success", result_data, duration_ms=duration_ms)

        log.info(
            "Created post #%d for topic #%d (archetype=%s, iterations=%d, %dms)",
            post_id, topic_id, self.archetype, len(conversation_history), duration_ms,
        )
        return AgentResult(success=True, data=result_data, duration_ms=duration_ms)

    async def _react_loop(
        self,
        system_prompt: str,
        topic_context: str,
        conversation_history: list[str],
    ) -> dict | None:
        """Execute the ReAct loop: Think → Act → Observe → Repeat."""
        tools_cfg = self._config.get("tools", {})
        has_tools = any(tools_cfg.values())

        # If no tools enabled, single-shot call
        if not has_tools:
            return await self._single_shot(system_prompt)

        # Multi-turn ReAct loop
        accumulated_context = ""

        for iteration in range(self.max_iterations):
            log.info(
                "Writer %s ReAct iteration %d/%d",
                self.archetype, iteration + 1, self.max_iterations,
            )

            # Build the prompt for this iteration
            if iteration == 0:
                user_prompt = "Напиши пост по заданной теме. Используй инструменты если нужна дополнительная информация."
            else:
                user_prompt = accumulated_context + "\n\nПродолжи работу. Если готов — верни финальный ответ."

            result = await self._invoke_cli(
                user_prompt=user_prompt,
                system_prompt=system_prompt,
            )

            if not result.success:
                log.warning("ReAct iteration %d failed: %s", iteration + 1, result.error)
                # Try one more time on failure
                continue

            data = result.data or {}
            action_type, payload = self._parse_response(data)

            if action_type == "final_answer":
                conversation_history.append(f"iteration_{iteration + 1}: final_answer")
                return payload

            if action_type == "tool_call":
                tool_name = payload.get("tool", "")
                tool_input = payload.get("input", {})
                log.info("Tool call: %s(%s)", tool_name, json.dumps(tool_input, ensure_ascii=False)[:200])

                # Check if tool is enabled
                if not tools_cfg.get(tool_name):
                    tool_result = f"Инструмент '{tool_name}' не доступен для этого автора."
                else:
                    tool_result = await self._execute_tool(tool_name, tool_input)

                conversation_history.append(f"iteration_{iteration + 1}: {tool_name}")

                # Accumulate context for next iteration
                accumulated_context += (
                    f"\n\nРезультат инструмента {tool_name} (запрос: {tool_input.get('query', '')}):\n"
                    f"{tool_result}"
                )
                continue

            # Unknown action — try to extract content
            if "text" in data:
                # Try to parse the text as JSON
                try:
                    parsed = json.loads(data["text"])
                    act, pay = self._parse_response(parsed)
                    if act == "final_answer":
                        return pay
                except (json.JSONDecodeError, TypeError):
                    pass

            conversation_history.append(f"iteration_{iteration + 1}: unknown")
            # On unknown response, nudge towards final answer
            accumulated_context += "\n\nТвой предыдущий ответ не был в правильном формате. Верни финальный ответ в JSON."

        log.warning("Writer %s exhausted %d iterations", self.archetype, self.max_iterations)
        return None

    async def _single_shot(self, system_prompt: str) -> dict | None:
        """Single-shot call without ReAct loop (for writers without tools)."""
        result = await self._invoke_cli(
            user_prompt="Напиши пост по заданной теме.",
            system_prompt=system_prompt,
        )

        if not result.success:
            return None

        data = result.data or {}
        action_type, payload = self._parse_response(data)
        if action_type == "final_answer":
            return payload

        # Fallback: if data has content, use it directly
        if "content" in data:
            return data

        return None

    async def close(self) -> None:
        if self._retriever:
            await self._retriever.close()
