from __future__ import annotations

import json

from src.agents.base import AgentResult, BaseAgent
from src.db.database import Database
from src.db.repositories import PostRepository
from src.services.openrouter import OpenRouterClient
from src.utils.config import get_pipeline_config, load_agent_config
from src.utils.logging import get_logger
from src.utils.text import strip_html

log = get_logger("agents.designer")


class DesignerAgent(BaseAgent):
    agent_name = "designer"
    stage = "design"

    def __init__(self, db: Database, openrouter: OpenRouterClient):
        super().__init__(db)
        self.posts_repo = PostRepository(db)
        self.openrouter = openrouter
        self._config = load_agent_config("designer")

    async def run(self, post_id: int) -> AgentResult:
        """Decide if post needs an image, generate it if yes."""
        post = await self.posts_repo.get_by_id(post_id)
        if not post:
            return AgentResult(success=False, error=f"Post #{post_id} not found")

        plain_text = strip_html(post.content or "")
        user_prompt = json.dumps({
            "task": "design_image",
            "post_title": post.title,
            "post_content": plain_text[:2000],
            "archetype": post.writer_archetype,
        })

        result = await self.invoke(
            user_prompt=user_prompt,
            system_prompt=self._config["system_prompt"],
            output_schema=self._config.get("output_schema"),
            input_data={"post_id": post_id},
        )

        if not result.success:
            log.warning("Designer failed for post #%d, proceeding without image: %s", post_id, result.error)
            await self.posts_repo.update_status(post_id, "review")
            return AgentResult(success=True, data={"post_id": post_id, "needs_image": False, "skipped": True})

        if not result.data.get("needs_image", False):
            log.info("Post #%d doesn't need an image", post_id)
            await self.posts_repo.update_status(post_id, "review")
            result.data["post_id"] = post_id
            return result

        image_prompt = result.data.get("image_prompt", "")
        if not image_prompt:
            await self.posts_repo.update_status(post_id, "review")
            result.data["post_id"] = post_id
            return result

        pipeline_cfg = get_pipeline_config()
        designer_cfg = pipeline_cfg.get("designer", {})
        model = designer_cfg.get("image_model", "google/gemini-2.0-flash-exp:free")

        try:
            image_path = await self.openrouter.generate_image(
                prompt=image_prompt,
                model=model,
                filename=f"post_{post_id}",
            )
            await self.posts_repo.set_media(post_id, str(image_path), image_prompt)
            log.info("Generated image for post #%d: %s", post_id, image_path)
        except Exception as e:
            log.warning("Image generation failed for post #%d: %s", post_id, e)

        await self.posts_repo.update_status(post_id, "review")
        result.data["post_id"] = post_id
        return result
