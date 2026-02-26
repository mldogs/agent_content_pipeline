from __future__ import annotations

from dataclasses import dataclass, field

from src.agents.designer import DesignerAgent
from src.agents.editor import EditorAgent
from src.agents.manager import ManagerAgent
from src.agents.researcher import ResearcherAgent
from src.agents.writer import WriterAgent
from src.db.database import Database
from src.services.openrouter import OpenRouterClient
from src.utils.logging import get_logger

log = get_logger("pipeline.orchestrator")


@dataclass
class PipelineResult:
    topics_found: int = 0
    topics_approved: int = 0
    topics_assigned: int = 0
    posts_written: int = 0
    posts_with_media: int = 0
    errors: list[str] = field(default_factory=list)


class PipelineOrchestrator:
    """Orchestrates the full content pipeline: research → edit → manage → write → design."""

    def __init__(self, db: Database, openrouter: OpenRouterClient | None = None):
        self.db = db
        self.openrouter = openrouter

    async def run_full(self) -> PipelineResult:
        """Execute all pipeline stages sequentially."""
        result = PipelineResult()

        # 1. Research
        log.info("=== Stage 1: RESEARCH ===")
        researcher = ResearcherAgent(self.db)
        research_result = await researcher.run()
        if not research_result.success:
            result.errors.append(f"Research failed: {research_result.error}")
            return result
        topic_ids = research_result.data.get("topic_ids", [])
        result.topics_found = len(topic_ids)
        log.info("Research complete: %d topics found", result.topics_found)

        if not topic_ids:
            log.info("No topics found, stopping pipeline")
            return result

        # 2. Edit / Score
        log.info("=== Stage 2: EDIT ===")
        editor = EditorAgent(self.db)
        edit_result = await editor.run(topic_ids=topic_ids)
        if not edit_result.success:
            result.errors.append(f"Editing failed: {edit_result.error}")
            return result
        approved_ids = edit_result.data.get("approved_topic_ids", [])
        result.topics_approved = len(approved_ids)
        log.info("Editing complete: %d topics approved", result.topics_approved)

        if not approved_ids:
            log.info("No topics approved, stopping pipeline")
            return result

        # 3. Manage / Assign
        log.info("=== Stage 3: MANAGE ===")
        manager = ManagerAgent(self.db)
        manage_result = await manager.run(topic_ids=approved_ids)
        if not manage_result.success:
            result.errors.append(f"Management failed: {manage_result.error}")
            return result
        assigned = manage_result.data.get("assigned_topics", [])
        result.topics_assigned = len(assigned)
        log.info("Management complete: %d topics assigned", result.topics_assigned)

        if not assigned:
            log.info("No topics assigned to AI writers, stopping pipeline")
            return result

        # 4. Write
        log.info("=== Stage 4: WRITE ===")
        post_ids = []
        for assignment in assigned:
            tid = assignment["topic_id"]
            archetype = assignment["writer"]
            writer = WriterAgent(self.db, archetype=archetype)
            write_result = await writer.run(topic_id=tid)
            if write_result.success:
                post_ids.append(write_result.data.get("post_id"))
                result.posts_written += 1
            else:
                result.errors.append(f"Writing topic #{tid} failed: {write_result.error}")

        log.info("Writing complete: %d posts written", result.posts_written)

        if not post_ids:
            return result

        # 5. Design
        log.info("=== Stage 5: DESIGN ===")
        if self.openrouter:
            designer = DesignerAgent(self.db, self.openrouter)
            for pid in post_ids:
                if pid is None:
                    continue
                design_result = await designer.run(post_id=pid)
                if design_result.success and not design_result.data.get("skipped"):
                    if design_result.data.get("needs_image"):
                        result.posts_with_media += 1
        else:
            log.info("OpenRouter not configured, skipping image generation")
            from src.db.repositories import PostRepository
            posts_repo = PostRepository(self.db)
            for pid in post_ids:
                if pid is not None:
                    await posts_repo.update_status(pid, "review")

        log.info(
            "Pipeline complete: %d topics → %d approved → %d posts → %d with media",
            result.topics_found,
            result.topics_approved,
            result.posts_written,
            result.posts_with_media,
        )
        return result

    async def run_from_stage(self, stage: str) -> PipelineResult:
        """Resume pipeline from a specific stage (edit, manage, write, design)."""
        result = PipelineResult()

        if stage == "edit":
            editor = EditorAgent(self.db)
            edit_result = await editor.run()
            if not edit_result.success:
                result.errors.append(f"Edit failed: {edit_result.error}")
                return result
            approved_ids = edit_result.data.get("approved_topic_ids", [])
            result.topics_approved = len(approved_ids)
            stage = "manage"
        else:
            approved_ids = None

        if stage == "manage":
            manager = ManagerAgent(self.db)
            manage_result = await manager.run(topic_ids=approved_ids)
            if not manage_result.success:
                result.errors.append(f"Manage failed: {manage_result.error}")
                return result
            assigned = manage_result.data.get("assigned_topics", [])
            result.topics_assigned = len(assigned)
            stage = "write"
        else:
            assigned = None

        if stage == "write" and assigned:
            post_ids = []
            for assignment in assigned:
                writer = WriterAgent(self.db, archetype=assignment["writer"])
                write_result = await writer.run(topic_id=assignment["topic_id"])
                if write_result.success:
                    post_ids.append(write_result.data.get("post_id"))
                    result.posts_written += 1
            stage = "design"
        else:
            post_ids = None

        if stage == "design" and post_ids and self.openrouter:
            designer = DesignerAgent(self.db, self.openrouter)
            for pid in post_ids:
                if pid:
                    await designer.run(post_id=pid)

        return result
