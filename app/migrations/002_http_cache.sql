-- 002_http_cache: cache of responses from external services (T02, app/fetch.py)
-- JSON bodies are stored in `body`; binary responses (images) are files under
-- <cache_dir>/http/ and `file` holds the path relative to that folder.

CREATE TABLE http_cache (
    key        TEXT PRIMARY KEY,     -- sha256 of method + URL + sorted params
    kind       TEXT NOT NULL,        -- fetch.CacheKind: metadata | cover | search
    url        TEXT NOT NULL,
    body       TEXT,                 -- JSON (get_json)
    file       TEXT,                 -- relative file name (get_bytes)
    fetched_at REAL NOT NULL,
    expires_at REAL NOT NULL
);
CREATE INDEX http_cache_expires ON http_cache(expires_at);
