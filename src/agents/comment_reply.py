from __future__ import annotations

import json

from src.agents.base import AgentResult, BaseAgent
from src.db.database import Database
from src.db.models import CommentReply
from src.db.repositories import CommentReplyRepository, PostRepository
from src.utils.config import load_agent_config
from src.utils.logging import get_logger
from src.utils.text import strip_html

log = get_logger("agents.comment_reply")


class CommentReplyAgent(BaseAgent):
    agent_name = "comment_reply"
    stage = "comment_reply"

    def __init__(self, db: Database):
        super().__init__(db)
        self.posts_repo = PostRepository(db)
        self.replies_repo = CommentReplyRepository(db)
        self._config = load_agent_config("comment_reply")

    async def run(self, post_id: int, comment_text: str, comment_message_id: int) -> AgentResult:
        """Generate a reply to a comment on a specific post."""
        if await self.replies_repo.exists_for_comment(comment_message_id):
            log.info("Comment %d already processed, skipping", comment_message_id)
            return AgentResult(success=True, data={"skip": True, "reason": "already_processed"})

        post = await self.posts_repo.get_by_id(post_id)
        if not post:
            return AgentResult(success=False, error=f"Post #{post_id} not found")

        reply_record = CommentReply(
            post_id=post_id,
            comment_message_id=comment_message_id,
            comment_text=comment_text,
        )
        reply_id = await self.replies_repo.create(reply_record)

        plain_content = strip_html(post.content or "")
        user_prompt = json.dumps({
            "task": "reply_to_comment",
            "post_title": post.title,
            "post_content": plain_content[:2000],
            "comment": comment_text,
        })

        result = await self.invoke(
            user_prompt=user_prompt,
            system_prompt=self._config["system_prompt"],
            output_schema=self._config.get("output_schema"),
            input_data={"post_id": post_id, "comment": comment_text},
        )

        if not result.success:
            await self.replies_repo.set_status(reply_id, "error")
            return result

        if result.data.get("skip", False):
            await self.replies_repo.set_status(reply_id, "skipped")
            log.info("Skipping comment %d: %s", comment_message_id, result.data.get("reasoning", ""))
        else:
            result.data["reply_id"] = reply_id

        return result
