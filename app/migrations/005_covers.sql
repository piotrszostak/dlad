-- 005_covers: registered cover images (T11, app/covers.py)
-- Files live under <cache_dir>/covers/; paths are relative to that folder.
-- source_url is NULL for images registered from bytes (upload, pasted URL after checks).

CREATE TABLE covers (
    id          TEXT PRIMARY KEY,    -- 32 hex chars: sha256 of the source URL or of the bytes
    source      TEXT NOT NULL,       -- models.Source
    source_url  TEXT,
    width       INTEGER NOT NULL,
    height      INTEGER NOT NULL,
    full_path   TEXT NOT NULL,       -- JPEG
    thumb_path  TEXT NOT NULL,       -- WebP, 300 px square
    created_at  REAL NOT NULL
);
