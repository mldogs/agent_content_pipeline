from __future__ import annotations

import json

from src.agents.base import AgentResult, BaseAgent
from src.db.database import Database
from src.db.repositories import TopicRepository
from src.utils.config import load_agent_config
from src.utils.logging import get_logger

log = get_logger("agents.manager")


class ManagerAgent(BaseAgent):
    agent_name = "manager"
    stage = "manage"

    def __init__(self, db: Database):
        super().__init__(db)
        self.topics_repo = TopicRepository(db)
        self._config = load_agent_config("manager")

    async def run(self, topic_ids: list[int] | None = None) -> AgentResult:
        """Assign writer archetypes to approved topics."""
        if topic_ids:
            topics = []
            for tid in topic_ids:
                t = await self.topics_repo.get_by_id(tid)
                if t and t.status == "approved":
                    topics.append(t)
        else:
            topics = await self.topics_repo.get_by_status("approved")

        if not topics:
            log.info("No approved topics to assign")
            return AgentResult(success=True, data={"assignments": []})

        topics_for_assign = [
            {
                "topic_id": t.id,
                "title": t.title,
                "summary": t.summary,
                "relevance_score": t.relevance_score,
                "novelty_score": t.novelty_score,
            }
            for t in topics
        ]

        user_prompt = json.dumps({
            "task": "assign_writers",
            "topics": topics_for_assign,
            "available_archetypes": ["jung", "musk", "human"],
        })

        result = await self.invoke(
            user_prompt=user_prompt,
            system_prompt=self._config["system_prompt"],
            output_schema=self._config.get("output_schema"),
            input_data={"topic_ids": [t.id for t in topics]},
        )

        if not result.success:
            log.error("Manager assignment failed: %s", result.error)
            return result

        assigned_topics = []
        for assignment in result.data.get("assignments", []):
            tid = assignment["topic_id"]
            writer = assignment["writer"]
            await self.topics_repo.assign_writer(tid, writer)
            log.info("Topic #%d assigned to '%s': %s", tid, writer, assignment.get("reasoning", ""))
            if writer != "human":
                assigned_topics.append({"topic_id": tid, "writer": writer})

        result.data["assigned_topics"] = assigned_topics
        return result
