from __future__ import annotations

import json

from src.agents.base import AgentResult, BaseAgent
from src.db.database import Database
from src.db.repositories import TopicRepository
from src.utils.config import load_agent_config
from src.utils.logging import get_logger

log = get_logger("agents.editor")


class EditorAgent(BaseAgent):
    agent_name = "editor"
    stage = "edit"

    def __init__(self, db: Database):
        super().__init__(db)
        self.topics_repo = TopicRepository(db)
        self._config = load_agent_config("editor")

    async def run(self, topic_ids: list[int] | None = None) -> AgentResult:
        """Score raw topics for relevance and novelty."""
        if topic_ids:
            topics = []
            for tid in topic_ids:
                t = await self.topics_repo.get_by_id(tid)
                if t:
                    topics.append(t)
        else:
            topics = await self.topics_repo.get_by_status("raw")

        if not topics:
            log.info("No raw topics to evaluate")
            return AgentResult(success=True, data={"evaluations": []})

        recent = await self.topics_repo.get_recent(limit=50)
        published_titles = [t.title for t in recent if t.status in ("completed", "assigned")]

        topics_for_eval = [
            {"topic_id": t.id, "title": t.title, "summary": t.summary}
            for t in topics
        ]

        user_prompt = json.dumps({
            "task": "evaluate_topics",
            "topics": topics_for_eval,
            "already_published": published_titles,
        })

        result = await self.invoke(
            user_prompt=user_prompt,
            system_prompt=self._config["system_prompt"],
            output_schema=self._config.get("output_schema"),
            input_data={"topic_ids": [t.id for t in topics]},
        )

        if not result.success:
            log.error("Editor scoring failed: %s", result.error)
            return result

        rel_threshold = self.agent_config.get("relevance_threshold", 0.6)
        nov_threshold = self.agent_config.get("novelty_threshold", 0.5)

        approved_ids = []
        for ev in result.data.get("evaluations", []):
            tid = ev["topic_id"]
            await self.topics_repo.update_scores(
                tid, ev["relevance"], ev["novelty"], ev.get("comment")
            )
            if ev.get("approved") and ev["relevance"] >= rel_threshold and ev["novelty"] >= nov_threshold:
                await self.topics_repo.update_status(tid, "approved")
                approved_ids.append(tid)
                log.info("Topic #%d approved (rel=%.2f, nov=%.2f)", tid, ev["relevance"], ev["novelty"])
            else:
                await self.topics_repo.update_status(tid, "rejected")
                log.info("Topic #%d rejected (rel=%.2f, nov=%.2f)", tid, ev["relevance"], ev["novelty"])

        result.data["approved_topic_ids"] = approved_ids
        return result
