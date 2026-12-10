-- 006_updates: yt-dlp update state (T22, app/updates.py). One row, id = 1.
-- latest_* come from PyPI; status is the state of the last install.

CREATE TABLE IF NOT EXISTS update_state (
    id           INTEGER PRIMARY KEY CHECK (id = 1),
    checked_at   REAL,                          -- last successful PyPI check (epoch s)
    latest       TEXT,                          -- newest yt-dlp on PyPI
    latest_ejs   TEXT,                          -- yt-dlp-ejs pinned by that release
    check_error  TEXT,                          -- Polish message of the last failed check
    status       TEXT NOT NULL DEFAULT 'idle',  -- idle | installing | done | error
    error        TEXT,                          -- Polish message of the last failed install
    started_at   REAL,
    finished_at  REAL
);

INSERT OR IGNORE INTO update_state (id) VALUES (1);
