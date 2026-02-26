from __future__ import annotations

import json

from src.agents.base import AgentResult, BaseAgent
from src.db.database import Database
from src.db.models import Topic
from src.db.repositories import SourceRepository, TopicRepository
from src.utils.config import get_sources_config, load_agent_config
from src.utils.logging import get_logger

log = get_logger("agents.researcher")


class ResearcherAgent(BaseAgent):
    agent_name = "researcher"
    stage = "research"

    def __init__(self, db: Database):
        super().__init__(db)
        self.topics_repo = TopicRepository(db)
        self.sources_repo = SourceRepository(db)
        self._config = load_agent_config("researcher")

    async def run(self) -> AgentResult:
        """Run research: fetch sources, search for topics, return structured results."""
        sources_config = get_sources_config()
        recent_topics = await self.topics_repo.get_recent(limit=50)
        existing_titles = [t.title for t in recent_topics]

        user_prompt = json.dumps({
            "task": "research_topics",
            "sources": sources_config["sources"],
            "existing_topics": existing_titles,
            "max_topics": self.agent_config.get("max_topics", 10),
        })

        allowed_tools = self.agent_config.get("allowed_tools", ["WebSearch", "WebFetch", "Read"])

        result = await self.invoke(
            user_prompt=user_prompt,
            system_prompt=self._config["system_prompt"],
            output_schema=self._config.get("output_schema"),
            allowed_tools=allowed_tools,
            input_data={"sources": sources_config["sources"]},
        )

        if not result.success:
            log.error("Research failed: %s", result.error)
            return result

        topics_data = result.data.get("topics", [])
        topic_ids = []
        for t in topics_data:
            topic = Topic(
                title=t["title"],
                summary=t.get("summary", ""),
                raw_data=json.dumps(t),
                status="raw",
            )
            tid = await self.topics_repo.create(topic)
            topic_ids.append(tid)
            log.info("Created topic #%d: %s", tid, t["title"])

        result.data["topic_ids"] = topic_ids
        return result
