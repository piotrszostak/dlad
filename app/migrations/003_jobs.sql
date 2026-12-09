-- 003_jobs: extra job data for the queue screen and download history (T13).
-- Kept apart from `jobs` (001 is a contract) and filled by app/jobs.py only.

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
