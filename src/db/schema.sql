PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    type TEXT NOT NULL CHECK(type IN ('rss', 'channel', 'links', 'search_query')),
    name TEXT NOT NULL,
    url TEXT,
    query TEXT,
    enabled INTEGER NOT NULL DEFAULT 1,
    last_fetched_at TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS topics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_id INTEGER REFERENCES sources(id),
    title TEXT NOT NULL,
    summary TEXT,
    raw_data TEXT,
    relevance_score REAL,
    novelty_score REAL,
    editor_comment TEXT,
    assigned_writer TEXT,
    status TEXT NOT NULL DEFAULT 'raw'
        CHECK(status IN ('raw', 'scored', 'approved', 'assigned', 'completed', 'rejected')),
    pipeline_run_id INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    topic_id INTEGER REFERENCES topics(id),
    writer_archetype TEXT,
    title TEXT,
    content TEXT,
    media_path TEXT,
    media_prompt TEXT,
    telegram_message_id INTEGER,
    scheduled_at TEXT,
    posted_at TEXT,
    status TEXT NOT NULL DEFAULT 'draft'
        CHECK(status IN ('draft', 'media_pending', 'review', 'approved', 'scheduled', 'posted', 'rejected')),
    admin_comment TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS engagement_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL REFERENCES posts(id),
    snapshot_type TEXT NOT NULL CHECK(snapshot_type IN ('24h', '48h', '7d', '30d')),
    views INTEGER DEFAULT 0,
    forwards INTEGER DEFAULT 0,
    reactions INTEGER DEFAULT 0,
    comments INTEGER DEFAULT 0,
    collected_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(post_id, snapshot_type)
);

CREATE TABLE IF NOT EXISTS pipeline_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    stage TEXT NOT NULL,
    agent TEXT NOT NULL,
    status TEXT NOT NULL CHECK(status IN ('started', 'success', 'error')),
    input_data TEXT,
    output_data TEXT,
    error TEXT,
    duration_ms INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS comment_replies (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    post_id INTEGER NOT NULL REFERENCES posts(id),
    comment_message_id INTEGER NOT NULL,
    comment_text TEXT NOT NULL,
    reply_text TEXT,
    reply_message_id INTEGER,
    status TEXT NOT NULL DEFAULT 'pending'
        CHECK(status IN ('pending', 'replied', 'skipped', 'error')),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_topics_status ON topics(status);
CREATE INDEX IF NOT EXISTS idx_posts_status ON posts(status);
CREATE INDEX IF NOT EXISTS idx_posts_scheduled ON posts(scheduled_at) WHERE status = 'scheduled';
CREATE INDEX IF NOT EXISTS idx_engagement_post ON engagement_metrics(post_id);
CREATE INDEX IF NOT EXISTS idx_pipeline_runs_stage ON pipeline_runs(stage, created_at);
