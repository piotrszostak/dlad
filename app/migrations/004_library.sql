-- 004_library (T20): library scan state and cached album cover ids

-- One row (id = 1): state of the last library scan, shown in GET /library.
CREATE TABLE library_scan (
    id          INTEGER PRIMARY KEY CHECK (id = 1),
    state       TEXT NOT NULL CHECK (state IN ('running', 'done', 'error', 'cancelled')),
    full        INTEGER NOT NULL DEFAULT 0,
    started_at  REAL NOT NULL,
    finished_at REAL,
    files       INTEGER NOT NULL DEFAULT 0,  -- audio files seen
    added       INTEGER NOT NULL DEFAULT 0,  -- tracks added or re-read
    removed     INTEGER NOT NULL DEFAULT 0,  -- tracks whose file disappeared
    unreadable  INTEGER NOT NULL DEFAULT 0,  -- files mutagen could not read
    error       TEXT
);

-- Cover shown in the library grid: a cover registered in app/covers.py (thumbnail cache),
-- made from cover.jpg or the picture embedded in the first track. Re-made when the source
-- file changes (path, size or mtime differ).
CREATE TABLE library_covers (
    album_id    INTEGER PRIMARY KEY REFERENCES library_albums(id) ON DELETE CASCADE,
    source_path TEXT NOT NULL,
    source_size INTEGER NOT NULL,
    source_mtime REAL NOT NULL,
    cover_id    TEXT                         -- NULL: no usable picture
);

CREATE INDEX library_albums_downloaded ON library_albums(downloaded_at, id);
CREATE INDEX library_albums_review ON library_albums(needs_review);
