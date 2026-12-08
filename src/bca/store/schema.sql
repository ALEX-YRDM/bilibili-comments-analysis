-- Core schema. SQLite in WAL mode; all timestamps are unix seconds.

CREATE TABLE IF NOT EXISTS targets (
    oid             INTEGER NOT NULL,
    type            INTEGER NOT NULL,
    url             TEXT,
    title           TEXT,
    author_mid      INTEGER,
    author_name     TEXT,
    content         TEXT,
    meta_json       TEXT,
    first_seen_at   INTEGER NOT NULL,
    last_updated_at INTEGER NOT NULL,
    PRIMARY KEY (oid, type)
);

CREATE TABLE IF NOT EXISTS comments (
    rpid             INTEGER PRIMARY KEY,
    oid              INTEGER NOT NULL,
    type             INTEGER NOT NULL,
    root             INTEGER NOT NULL DEFAULT 0,
    parent           INTEGER NOT NULL DEFAULT 0,
    dialog           INTEGER NOT NULL DEFAULT 0,
    depth            INTEGER NOT NULL DEFAULT 1,
    mid              INTEGER NOT NULL DEFAULT 0,
    uname            TEXT,
    message          TEXT,
    ctime            INTEGER NOT NULL DEFAULT 0,
    like_count       INTEGER NOT NULL DEFAULT 0,
    reply_count      INTEGER NOT NULL DEFAULT 0,  -- rcount / 直接回复
    reply_count_total INTEGER NOT NULL DEFAULT 0, -- count / 含嵌套
    location_raw     TEXT,
    location_norm    TEXT,
    level            INTEGER,
    sex              TEXT,
    vip_type         INTEGER,
    vip_status       INTEGER,
    official_type    INTEGER,
    official_desc    TEXT,
    medal_name       TEXT,
    medal_level      INTEGER,
    following_up     INTEGER NOT NULL DEFAULT 0,
    up_liked         INTEGER NOT NULL DEFAULT 0,
    up_replied       INTEGER NOT NULL DEFAULT 0,
    state            INTEGER NOT NULL DEFAULT 0,
    content_hash     TEXT,
    first_seen_at    INTEGER NOT NULL,
    last_seen_at     INTEGER NOT NULL,
    deleted_at       INTEGER,
    raw_json         TEXT
);

CREATE INDEX IF NOT EXISTS idx_comments_oid ON comments(oid, type);
CREATE INDEX IF NOT EXISTS idx_comments_root ON comments(root);
CREATE INDEX IF NOT EXISTS idx_comments_mid ON comments(mid);
CREATE INDEX IF NOT EXISTS idx_comments_ctime ON comments(ctime);
CREATE INDEX IF NOT EXISTS idx_comments_location ON comments(location_norm);

CREATE TABLE IF NOT EXISTS runs (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    oid         INTEGER NOT NULL,
    type        INTEGER NOT NULL,
    mode        TEXT NOT NULL,
    limit_n     INTEGER,
    started_at  INTEGER NOT NULL,
    finished_at INTEGER,
    complete    INTEGER NOT NULL DEFAULT 0,
    status      TEXT NOT NULL DEFAULT 'running',  -- running|done|paused|failed
    stats_json  TEXT,
    cursor      TEXT,
    error       TEXT
);

CREATE INDEX IF NOT EXISTS idx_runs_target ON runs(oid, type, started_at);

CREATE TABLE IF NOT EXISTS crawl_state (
    oid        INTEGER NOT NULL,
    type       INTEGER NOT NULL,
    mode       TEXT NOT NULL,
    key        TEXT NOT NULL,
    value      TEXT,
    updated_at INTEGER NOT NULL,
    PRIMARY KEY (oid, type, mode, key)
);

CREATE TABLE IF NOT EXISTS reply_queue (
    oid           INTEGER NOT NULL,
    type          INTEGER NOT NULL,
    root_rpid     INTEGER NOT NULL,
    priority      INTEGER NOT NULL DEFAULT 0,
    fetched_pages INTEGER NOT NULL DEFAULT 0,
    fetched_count INTEGER NOT NULL DEFAULT 0,
    done          INTEGER NOT NULL DEFAULT 0,
    updated_at    INTEGER NOT NULL,
    PRIMARY KEY (oid, type, root_rpid)
);

CREATE INDEX IF NOT EXISTS idx_reply_queue_pending
    ON reply_queue(oid, type, done, priority DESC);

CREATE TABLE IF NOT EXISTS classifications (
    rpid        INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    model       TEXT NOT NULL,
    prompt_ver  TEXT NOT NULL,
    stance      TEXT,
    sentiment   INTEGER,
    intensity   INTEGER,
    flags_json  TEXT,
    confidence  REAL,
    reason      TEXT,
    raw_json    TEXT,
    created_at  INTEGER NOT NULL,
    PRIMARY KEY (rpid, content_hash, model, prompt_ver)
);

CREATE INDEX IF NOT EXISTS idx_classifications_stance
    ON classifications(stance);

CREATE TABLE IF NOT EXISTS corrections (
    rpid       INTEGER PRIMARY KEY,
    stance     TEXT,
    sentiment  INTEGER,
    note       TEXT,
    created_at INTEGER NOT NULL
);
