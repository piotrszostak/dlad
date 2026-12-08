-- 001_core: tables shared by several tasks (contract, ZADANIA.md 4.6)

CREATE TABLE settings (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL              -- JSON
);

CREATE TABLE presets (
    id       TEXT PRIMARY KEY,
    name     TEXT NOT NULL,
    data     TEXT NOT NULL,          -- JSON
    builtin  INTEGER NOT NULL DEFAULT 0,
    position INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE previews (
    id         TEXT PRIMARY KEY,
    url        TEXT NOT NULL,
    data       TEXT NOT NULL,        -- JSON of models.Preview
    created_at REAL NOT NULL,
    updated_at REAL NOT NULL
);

CREATE TABLE jobs (
    id          TEXT PRIMARY KEY,
    preview_id  TEXT NOT NULL,
    spec        TEXT NOT NULL,       -- JSON of models.JobSpec
    state       TEXT NOT NULL,       -- models.JobState
    error       TEXT,
    log_path    TEXT,
    created_at  REAL NOT NULL,
    started_at  REAL,
    finished_at REAL
);
CREATE INDEX jobs_state ON jobs(state);
CREATE INDEX jobs_created ON jobs(created_at);

CREATE TABLE job_tracks (
    job_id        TEXT NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    track_key     TEXT NOT NULL,
    state         TEXT NOT NULL,     -- models.TrackState
    tmp_path      TEXT,
    final_path    TEXT,
    error_code    TEXT,
    error_message TEXT,
    attempts      INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (job_id, track_key)
);

-- chapter_index = -1 means "no chapter" (NULL in a SQLite primary key misbehaves)
CREATE TABLE archive (
    video_id      TEXT NOT NULL,
    chapter_index INTEGER NOT NULL DEFAULT -1,
    format        TEXT NOT NULL,
    path          TEXT NOT NULL,
    album_id      INTEGER REFERENCES library_albums(id) ON DELETE SET NULL,
    downloaded_at REAL NOT NULL,
    PRIMARY KEY (video_id, chapter_index, format)
);

CREATE TABLE library_albums (
    id                  INTEGER PRIMARY KEY,
    folder_path         TEXT NOT NULL UNIQUE,
    layout              TEXT NOT NULL CHECK (layout IN ('album', 'single', 'playlist')),
    album_artist        TEXT,
    album               TEXT,
    release_year        INTEGER,
    mb_release_id       TEXT,
    mb_release_group_id TEXT,
    formats             TEXT NOT NULL DEFAULT '[]',   -- JSON list, e.g. ["opus", "mp3"]
    cover_path          TEXT,
    origin              TEXT NOT NULL CHECK (origin IN ('dlad', 'scan')),
    needs_review        INTEGER NOT NULL DEFAULT 0,
    review_reasons      TEXT NOT NULL DEFAULT '[]',   -- JSON list of Polish strings
    downloaded_at       REAL
);
CREATE INDEX library_albums_artist ON library_albums(album_artist COLLATE NOCASE);
CREATE INDEX library_albums_mb ON library_albums(mb_release_id);

CREATE TABLE library_tracks (
    id              INTEGER PRIMARY KEY,
    album_id        INTEGER NOT NULL REFERENCES library_albums(id) ON DELETE CASCADE,
    path            TEXT NOT NULL UNIQUE,
    format          TEXT NOT NULL,
    disc            INTEGER,
    track           INTEGER,
    title           TEXT,
    artist          TEXT,
    duration_s      REAL,
    video_id        TEXT,
    chapter_index   INTEGER,
    mb_recording_id TEXT
);
CREATE INDEX library_tracks_album ON library_tracks(album_id);
