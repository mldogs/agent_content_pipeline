from __future__ import annotations

import json

from src.agents.base import AgentResult, BaseAgent
from src.db.database import Database
from src.db.models import Post
from src.db.repositories import PostRepository, TopicRepository
from src.utils.config import load_writer_config
from src.utils.logging import get_logger

log = get_logger("agents.writer")


class WriterAgent(BaseAgent):
    agent_name = "writer"
    stage = "write"

    def __init__(self, db: Database, archetype: str):
        super().__init__(db)
        self.archetype = archetype
        self.topics_repo = TopicRepository(db)
        self.posts_repo = PostRepository(db)
        self._config = load_writer_config(archetype)

    async def run(self, topic_id: int) -> AgentResult:
        """Write a post for a given topic using the configured archetype."""
        topic = await self.topics_repo.get_by_id(topic_id)
        if not topic:
            return AgentResult(success=False, error=f"Topic #{topic_id} not found")

        user_prompt = json.dumps({
            "task": "write_post",
            "topic": {
                "title": topic.title,
                "summary": topic.summary,
                "raw_data": topic.raw_data,
            },
            "archetype": self.archetype,
        })

        result = await self.invoke(
            user_prompt=user_prompt,
            system_prompt=self._config["system_prompt"],
            output_schema=self._config.get("output_schema"),
            input_data={"topic_id": topic_id, "archetype": self.archetype},
        )

        if not result.success:
            log.error("Writing failed for topic #%d: %s", topic_id, result.error)
            return result

        post = Post(
            topic_id=topic_id,
            writer_archetype=self.archetype,
            title=result.data.get("title"),
            content=result.data.get("content", ""),
            status="draft",
        )
        post_id = await self.posts_repo.create(post)
        await self.topics_repo.update_status(topic_id, "completed")

        log.info("Created post #%d for topic #%d (archetype=%s)", post_id, topic_id, self.archetype)
        result.data["post_id"] = post_id
        return result
