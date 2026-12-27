-- 007_job_history: when the user cleared a finished job from the queue list (NULL = still listed).
-- The job stays in the download history; app/jobs.py decides which list it belongs to.
-- Databases older than per-number tracking (app/db.py) may count 003 as applied without having its table.
CREATE TABLE IF NOT EXISTS job_meta (
    job_id         TEXT PRIMARY KEY REFERENCES jobs(id) ON DELETE CASCADE,
    title          TEXT NOT NULL DEFAULT '',
    artist         TEXT NOT NULL DEFAULT '',
    search_text    TEXT NOT NULL DEFAULT '',   -- casefolded "title artist" for ?q=
    cover_thumb    TEXT,
    folder         TEXT,
    needs_review   INTEGER NOT NULL DEFAULT 0,
    review_reasons TEXT NOT NULL DEFAULT '[]', -- JSON list of Polish strings
    track_titles   TEXT NOT NULL DEFAULT '{}'  -- JSON {track_key: title}
);

ALTER TABLE job_meta ADD COLUMN cleared_at REAL;
