from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from src.db.database import Database
from src.db.models import (
    CommentReply,
    EngagementSnapshot,
    PipelineRun,
    Post,
    Source,
    Topic,
)


def _now() -> str:
    return datetime.utcnow().isoformat()


class SourceRepository:
    def __init__(self, db: Database):
        self.db = db

    async def create(self, source: Source) -> int:
        cur = await self.db.conn.execute(
            "INSERT INTO sources (type, name, url, query, enabled) VALUES (?, ?, ?, ?, ?)",
            (source.type, source.name, source.url, source.query, int(source.enabled)),
        )
        await self.db.conn.commit()
        return cur.lastrowid

    async def get_enabled(self) -> list[Source]:
        cur = await self.db.conn.execute("SELECT * FROM sources WHERE enabled = 1")
        rows = await cur.fetchall()
        return [Source(**dict(r)) for r in rows]

    async def update_last_fetched(self, source_id: int) -> None:
        await self.db.conn.execute(
            "UPDATE sources SET last_fetched_at = ?, updated_at = ? WHERE id = ?",
            (_now(), _now(), source_id),
        )
        await self.db.conn.commit()


class TopicRepository:
    def __init__(self, db: Database):
        self.db = db

    async def create(self, topic: Topic) -> int:
        cur = await self.db.conn.execute(
            """INSERT INTO topics (source_id, title, summary, raw_data, status, pipeline_run_id)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (
                topic.source_id,
                topic.title,
                topic.summary,
                topic.raw_data,
                topic.status,
                topic.pipeline_run_id,
            ),
        )
        await self.db.conn.commit()
        return cur.lastrowid

    async def create_many(self, topics: list[Topic]) -> list[int]:
        ids = []
        for t in topics:
            ids.append(await self.create(t))
        return ids

    async def get_by_status(self, status: str) -> list[Topic]:
        cur = await self.db.conn.execute(
            "SELECT * FROM topics WHERE status = ? ORDER BY created_at DESC", (status,)
        )
        rows = await cur.fetchall()
        return [Topic(**dict(r)) for r in rows]

    async def get_by_id(self, topic_id: int) -> Topic | None:
        cur = await self.db.conn.execute("SELECT * FROM topics WHERE id = ?", (topic_id,))
        row = await cur.fetchone()
        return Topic(**dict(row)) if row else None

    async def update_scores(
        self,
        topic_id: int,
        relevance: float,
        novelty: float,
        comment: str | None = None,
    ) -> None:
        await self.db.conn.execute(
            """UPDATE topics
               SET relevance_score = ?, novelty_score = ?, editor_comment = ?,
                   status = 'scored', updated_at = ?
               WHERE id = ?""",
            (relevance, novelty, comment, _now(), topic_id),
        )
        await self.db.conn.commit()

    async def update_status(self, topic_id: int, status: str) -> None:
        await self.db.conn.execute(
            "UPDATE topics SET status = ?, updated_at = ? WHERE id = ?",
            (status, _now(), topic_id),
        )
        await self.db.conn.commit()

    async def assign_writer(self, topic_id: int, writer: str) -> None:
        await self.db.conn.execute(
            """UPDATE topics SET assigned_writer = ?, status = 'assigned', updated_at = ?
               WHERE id = ?""",
            (writer, _now(), topic_id),
        )
        await self.db.conn.commit()

    async def get_recent(self, limit: int = 50) -> list[Topic]:
        cur = await self.db.conn.execute(
            "SELECT * FROM topics ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        rows = await cur.fetchall()
        return [Topic(**dict(r)) for r in rows]


class PostRepository:
    def __init__(self, db: Database):
        self.db = db

    async def create(self, post: Post) -> int:
        cur = await self.db.conn.execute(
            """INSERT INTO posts (topic_id, writer_archetype, title, content, status)
               VALUES (?, ?, ?, ?, ?)""",
            (post.topic_id, post.writer_archetype, post.title, post.content, post.status),
        )
        await self.db.conn.commit()
        return cur.lastrowid

    async def get_by_id(self, post_id: int) -> Post | None:
        cur = await self.db.conn.execute("SELECT * FROM posts WHERE id = ?", (post_id,))
        row = await cur.fetchone()
        return Post(**dict(row)) if row else None

    async def get_by_status(self, status: str) -> list[Post]:
        cur = await self.db.conn.execute(
            "SELECT * FROM posts WHERE status = ? ORDER BY created_at DESC", (status,)
        )
        rows = await cur.fetchall()
        return [Post(**dict(r)) for r in rows]

    async def update_status(self, post_id: int, status: str) -> None:
        await self.db.conn.execute(
            "UPDATE posts SET status = ?, updated_at = ? WHERE id = ?",
            (status, _now(), post_id),
        )
        await self.db.conn.commit()

    async def update_content(self, post_id: int, content: str) -> None:
        await self.db.conn.execute(
            "UPDATE posts SET content = ?, updated_at = ? WHERE id = ?",
            (content, _now(), post_id),
        )
        await self.db.conn.commit()

    async def set_media(self, post_id: int, media_path: str, media_prompt: str) -> None:
        await self.db.conn.execute(
            "UPDATE posts SET media_path = ?, media_prompt = ?, updated_at = ? WHERE id = ?",
            (media_path, media_prompt, _now(), post_id),
        )
        await self.db.conn.commit()

    async def set_posted(self, post_id: int, telegram_message_id: int) -> None:
        await self.db.conn.execute(
            """UPDATE posts
               SET telegram_message_id = ?, posted_at = ?, status = 'posted', updated_at = ?
               WHERE id = ?""",
            (telegram_message_id, _now(), _now(), post_id),
        )
        await self.db.conn.commit()

    async def schedule(self, post_id: int, scheduled_at: str) -> None:
        await self.db.conn.execute(
            "UPDATE posts SET scheduled_at = ?, status = 'scheduled', updated_at = ? WHERE id = ?",
            (scheduled_at, _now(), post_id),
        )
        await self.db.conn.commit()

    async def get_scheduled_ready(self) -> list[Post]:
        cur = await self.db.conn.execute(
            "SELECT * FROM posts WHERE status = 'scheduled' AND scheduled_at <= ?",
            (_now(),),
        )
        rows = await cur.fetchall()
        return [Post(**dict(r)) for r in rows]

    async def get_for_engagement(self, snapshot_type: str) -> list[Post]:
        """Get posted posts that don't yet have this snapshot type collected."""
        cur = await self.db.conn.execute(
            """SELECT p.* FROM posts p
               WHERE p.status = 'posted'
               AND p.telegram_message_id IS NOT NULL
               AND p.id NOT IN (
                   SELECT post_id FROM engagement_metrics WHERE snapshot_type = ?
               )""",
            (snapshot_type,),
        )
        rows = await cur.fetchall()
        return [Post(**dict(r)) for r in rows]

    async def get_recent(self, limit: int = 20) -> list[Post]:
        cur = await self.db.conn.execute(
            "SELECT * FROM posts ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        rows = await cur.fetchall()
        return [Post(**dict(r)) for r in rows]

    async def get_by_telegram_message_id(self, message_id: int) -> Post | None:
        cur = await self.db.conn.execute(
            "SELECT * FROM posts WHERE telegram_message_id = ?", (message_id,)
        )
        row = await cur.fetchone()
        return Post(**dict(row)) if row else None


class EngagementRepository:
    def __init__(self, db: Database):
        self.db = db

    async def upsert(self, snapshot: EngagementSnapshot) -> None:
        await self.db.conn.execute(
            """INSERT INTO engagement_metrics (post_id, snapshot_type, views, forwards, reactions, comments)
               VALUES (?, ?, ?, ?, ?, ?)
               ON CONFLICT(post_id, snapshot_type) DO UPDATE SET
                   views = excluded.views,
                   forwards = excluded.forwards,
                   reactions = excluded.reactions,
                   comments = excluded.comments,
                   collected_at = datetime('now')""",
            (
                snapshot.post_id,
                snapshot.snapshot_type,
                snapshot.views,
                snapshot.forwards,
                snapshot.reactions,
                snapshot.comments,
            ),
        )
        await self.db.conn.commit()

    async def get_by_post(self, post_id: int) -> list[EngagementSnapshot]:
        cur = await self.db.conn.execute(
            "SELECT * FROM engagement_metrics WHERE post_id = ? ORDER BY collected_at",
            (post_id,),
        )
        rows = await cur.fetchall()
        return [EngagementSnapshot(**dict(r)) for r in rows]


class PipelineRunRepository:
    def __init__(self, db: Database):
        self.db = db

    async def start(self, stage: str, agent: str, input_data: Any = None) -> int:
        cur = await self.db.conn.execute(
            "INSERT INTO pipeline_runs (stage, agent, status, input_data) VALUES (?, ?, 'started', ?)",
            (stage, agent, json.dumps(input_data) if input_data else None),
        )
        await self.db.conn.commit()
        return cur.lastrowid

    async def finish(
        self,
        run_id: int,
        status: str,
        output_data: Any = None,
        error: str | None = None,
        duration_ms: int | None = None,
    ) -> None:
        await self.db.conn.execute(
            """UPDATE pipeline_runs
               SET status = ?, output_data = ?, error = ?, duration_ms = ?
               WHERE id = ?""",
            (
                status,
                json.dumps(output_data) if output_data else None,
                error,
                duration_ms,
                run_id,
            ),
        )
        await self.db.conn.commit()

    async def get_recent(self, limit: int = 50) -> list[PipelineRun]:
        cur = await self.db.conn.execute(
            "SELECT * FROM pipeline_runs ORDER BY created_at DESC LIMIT ?", (limit,)
        )
        rows = await cur.fetchall()
        return [PipelineRun(**dict(r)) for r in rows]


class CommentReplyRepository:
    def __init__(self, db: Database):
        self.db = db

    async def create(self, reply: CommentReply) -> int:
        cur = await self.db.conn.execute(
            """INSERT INTO comment_replies (post_id, comment_message_id, comment_text, status)
               VALUES (?, ?, ?, ?)""",
            (reply.post_id, reply.comment_message_id, reply.comment_text, reply.status),
        )
        await self.db.conn.commit()
        return cur.lastrowid

    async def set_replied(self, reply_id: int, reply_text: str, reply_message_id: int) -> None:
        await self.db.conn.execute(
            """UPDATE comment_replies
               SET reply_text = ?, reply_message_id = ?, status = 'replied'
               WHERE id = ?""",
            (reply_text, reply_message_id, reply_id),
        )
        await self.db.conn.commit()

    async def set_status(self, reply_id: int, status: str) -> None:
        await self.db.conn.execute(
            "UPDATE comment_replies SET status = ? WHERE id = ?",
            (status, reply_id),
        )
        await self.db.conn.commit()

    async def exists_for_comment(self, comment_message_id: int) -> bool:
        cur = await self.db.conn.execute(
            "SELECT 1 FROM comment_replies WHERE comment_message_id = ?",
            (comment_message_id,),
        )
        return await cur.fetchone() is not None
