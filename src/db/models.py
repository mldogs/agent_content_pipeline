from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime


@dataclass
class Source:
    id: int | None = None
    type: str = ""
    name: str = ""
    url: str | None = None
    query: str | None = None
    enabled: bool = True
    last_fetched_at: datetime | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class Topic:
    id: int | None = None
    source_id: int | None = None
    title: str = ""
    summary: str | None = None
    raw_data: str | None = None
    relevance_score: float | None = None
    novelty_score: float | None = None
    editor_comment: str | None = None
    assigned_writer: str | None = None
    status: str = "raw"
    pipeline_run_id: int | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class Post:
    id: int | None = None
    topic_id: int | None = None
    writer_archetype: str | None = None
    title: str | None = None
    content: str | None = None
    media_path: str | None = None
    media_prompt: str | None = None
    telegram_message_id: int | None = None
    scheduled_at: datetime | None = None
    posted_at: datetime | None = None
    status: str = "draft"
    admin_comment: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None


@dataclass
class EngagementSnapshot:
    id: int | None = None
    post_id: int = 0
    snapshot_type: str = ""
    views: int = 0
    forwards: int = 0
    reactions: int = 0
    comments: int = 0
    collected_at: datetime | None = None


@dataclass
class PipelineRun:
    id: int | None = None
    stage: str = ""
    agent: str = ""
    status: str = "started"
    input_data: str | None = None
    output_data: str | None = None
    error: str | None = None
    duration_ms: int | None = None
    created_at: datetime | None = None


@dataclass
class CommentReply:
    id: int | None = None
    post_id: int = 0
    comment_message_id: int = 0
    comment_text: str = ""
    reply_text: str | None = None
    reply_message_id: int | None = None
    status: str = "pending"
    created_at: datetime | None = None
