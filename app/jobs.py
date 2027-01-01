"""Queue, scheduler, archive, resume, album finalization (T13).

API shapes (contract, coordinator):
- POST /jobs {"preview_id", "preset_id", "format", "target_root",
              "overrides": {"collision_policy"?, "sponsorblock"?: bool, "replaygain"?: bool,
                            "ydl_extra"?: dict, "template"?: str}} -> 201 {"id"}
- Job dict (GET /jobs items, GET /jobs/{id}, SSE "job.state" data):
    {"id", "preview_id", "state": JobState, "title": album or playlist name, "artist",
     "cover_thumb": str|None (app URL), "format", "target_root", "folder": str|None,
     "created_at", "started_at", "finished_at", "error": {"code", "message_pl"}|None,
     "needs_review": bool, "review_reasons": [str],
     "progress": {"done": int, "total": int, "percent": float},
     "tracks": [{"key", "title", "state": TrackState, "percent": float|None,
                 "error_code": str|None, "error_message": str|None, "final_path": str|None}],
     "album_id": int|None (library album of the first placed track; derived, see decyzje.md)}
- SSE topic "job:<id>": "job.state" (job dict), "job.progress" (to_dict(ProgressEvent)).
- SSE topic "queue": "queue.changed" (JobManager.status()), "system.brake" on topic "system":
    {"reason": str (Polish), "until": float epoch} or {"reason": None, "until": None}.
- GET /queue -> JobManager.status(): {"active": int, "queued": int,
    "brake": {"reason", "until"}|None}

Implementation notes (T13):
- Job rows live in `jobs`/`job_tracks` (001); title, artist, cover, folder and the review
  state live in `job_meta` (003). Track download percent is kept in memory only.
- State groups for GET/DELETE /jobs: active = queued/downloading/processing/tagging,
  done = done + cancelled, error = error, history = both, the last finished first. A history
  page also has "failed": jobs that POST /jobs/retry-failed would take, i.e. those that failed
  since the app started.
  DELETE /jobs takes only state=history and removes the jobs and their logs for good.
  (job_meta.cleared_at from 007 is no longer used.)
- Work per album: archive check -> free space check -> downloads (pool, parallel_tracks at
  a time) -> PROCESSING (wait for metadata, naming in the helper) -> TAGGING (cover, basic
  tags, ReplayGain) -> move into place -> cover.jpg (ALBUM only) -> archive + library ->
  one album gain also in older files of the album -> temp folder removed. Heavy work
  (mutagen, ffmpeg, Pillow, file moves) runs in threads.
- The brake (bot_check / rate_limited) stops every running job; their unfinished tracks
  go back to the queue (not an error) and the jobs restart when the brake ends.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import re
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from app import (
    config,
    covers,
    db,
    events,
    fetch,
    paths,
    playlists,
    pool,
    preview,
    replaygain,
    settings,
    tagging,
)
from app.i18n import N_, begins_like, localize, tr
from app.models import (
    BRAKE_CODES,
    ERROR_MESSAGES_PL,
    FOLDER_CHARS_PROBLEM,
    SINGLES_FOLDER,
    AudioOrigin,
    BasicTags,
    JobSpec,
    JobState,
    LayoutMode,
    PathResult,
    Preview,
    ProgressEvent,
    Source,
    TrackMeta,
    TrackState,
    error_message,
    from_dict,
    to_dict,
)
from app.redact import redact_secrets

log = logging.getLogger("dlad.jobs")

BRAKE_SECONDS = 600
REPLAYGAIN_FAILED = N_("Nie udało się zmierzyć głośności (ReplayGain).")
LOG_RETENTION_DAYS = 30
METADATA_WAIT_S = 60.0

ORPHAN_TMP_DAYS = 7
PURGE_INTERVAL_S = 86400.0
INFO_MAX_AGE_S = 4 * 3600  # stream URLs in a full extraction expire after a few hours
ESTIMATE_BITRATE_BPS = 160_000  # YouTube audio is ~130-160 kb/s
ESTIMATE_DURATION_S = 300.0  # unknown track length
SPACE_MARGIN = 1.2
STOP_GRACE_S = 10.0

ACTIVE_STATES = (JobState.QUEUED, JobState.DOWNLOADING, JobState.PROCESSING, JobState.TAGGING)
RUNNING_STATES = (JobState.DOWNLOADING, JobState.PROCESSING, JobState.TAGGING)
STATE_GROUPS: dict[str, tuple[JobState, ...]] = {
    "active": ACTIVE_STATES,
    "done": (JobState.DONE, JobState.CANCELLED),
    "error": (JobState.ERROR,),
    "history": (JobState.DONE, JobState.CANCELLED, JobState.ERROR),
}
_FINISHED_AT = "COALESCE(j.finished_at, j.created_at)"
# one parameter: when the app started, older failures are retried one by one only
_RETRY_FAILED_SQL = (
    f"FROM jobs j WHERE j.finished_at >= ? AND (j.state = '{JobState.ERROR.value}' "
    f"OR (j.state = '{JobState.DONE.value}' AND EXISTS (SELECT 1 FROM job_tracks t "
    f"WHERE t.job_id = j.id AND t.state = '{TrackState.ERROR.value}')))"
)
_FINISHED_TRACK = (TrackState.DONE, TrackState.SKIPPED, TrackState.ERROR)
_HAS_TMP_FILE = (TrackState.DOWNLOADED, TrackState.TAGGED)
_TRACK_WEIGHT = {
    TrackState.QUEUED: 0.0,
    TrackState.DOWNLOADING: 0.0,
    TrackState.DOWNLOADED: 0.9,
    TrackState.TAGGED: 0.95,
    TrackState.DONE: 1.0,
    TrackState.SKIPPED: 1.0,
    TrackState.ERROR: 1.0,
}


# Columns of a job row. album_id is derived at read time: the library album that holds the
# job's first placed track (null for jobs without one, e.g. removed from the library or left
# in a music folder that is no longer used).
def _job_columns() -> tuple[str, tuple[Any, ...]]:
    """The columns and the parameters they need, which come before those of the WHERE."""
    here, params = paths.in_roots_sql("lt.path")
    return (
        "j.*, m.title, m.artist, m.cover_thumb, m.folder, m.needs_review, m.review_reasons, "
        "m.track_titles, (SELECT lt.album_id FROM job_tracks t "
        "JOIN library_tracks lt ON lt.path = t.final_path "
        f"WHERE t.job_id = j.id AND {here} ORDER BY t.rowid LIMIT 1) AS album_id",
        params,
    )


# Interrupt reasons of a running job.
_CANCEL = "cancel"
_BRAKE = "brake"
_STOP = "stop"

_URL_RE = re.compile(r"https?://[^\s\"'<>]+")
_VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


class JobError(Exception):
    """A request that cannot be served (unknown job, wrong state). `message_pl` for the UI."""

    def __init__(self, code: str, message_pl: str) -> None:
        super().__init__(message_pl)
        self.code = code
        self.message_pl = message_pl


class _Failed(Exception):
    """Ends a job with an error (code from models.ERROR_CODES)."""

    def __init__(self, code: str, message_pl: str | None = None, detail: str | None = None):
        super().__init__(message_pl or error_message(code))
        self.code = code if code in ERROR_MESSAGES_PL else "unknown"
        self.message_pl = message_pl or error_message(self.code)
        self.detail = detail


def _reachable(root: Path) -> bool:
    """The target folder is there, or can be created (a new library)."""
    try:
        root.mkdir(parents=True, exist_ok=True)
        with os.scandir(root) as entries:  # a disk just pulled out fails only when read
            next(entries, None)
    except OSError as exc:
        log.warning("Target folder %s: %s", root, exc)
        return False
    return True


def _disconnected(root: str) -> _Failed:
    return _Failed(
        "folder_denied",
        tr(
            "Folder {folder} jest odłączony albo niedostępny. Podłącz dysk i kliknij „Ponów”.",
            folder=root,
        ),
    )


class _Cancelled(Exception):
    """Raised inside finalization when the user cancelled the job."""


# ---------------------------------------------------------------- log redaction


def _short_url(match: re.Match[str]) -> str:
    url = match.group(0)
    try:
        parts = urlsplit(url)
    except ValueError:
        return "[adres]"
    host = parts.hostname or "?"
    video_id = (parse_qs(parts.query).get("v") or [None])[0]
    if not video_id:
        video_id = next((seg for seg in parts.path.split("/") if _VIDEO_ID_RE.match(seg)), None)
    return f"{host}/…{video_id}" if video_id else f"{host}/…"


def redact(text: str) -> str:
    """Log line without cookies and with URLs shortened to the domain and video id."""
    text = redact_secrets(text)
    return _URL_RE.sub(_short_url, text)


# ---------------------------------------------------------------- small helpers


def _now() -> float:
    return time.time()


def _error_json(code: str, message_pl: str) -> str:
    return db.dumps({"code": code, "message_pl": message_pl})


def _ensure_schema() -> None:
    """003 may be skipped on a database already past it (migrations 005 ran earlier)."""
    if db.query_one("SELECT name FROM sqlite_master WHERE type='table' AND name='job_meta'"):
        return
    sql = (db.MIGRATIONS_DIR / "003_jobs.sql").read_text(encoding="utf-8")
    with db.tx() as conn:
        for statement in db._split_sql(sql):
            conn.execute(statement)


def current_preview(preview_id: str) -> Preview | None:
    try:
        found = preview.get_preview(preview_id)
    except NotImplementedError:  # T14 not merged yet
        found = None
    return found or preview.load_preview(preview_id)


async def _settled_preview(preview_id: str) -> Preview | None:
    try:
        found = await preview.wait_settled(preview_id, METADATA_WAIT_S)
    except NotImplementedError:  # T14 not merged yet
        found = None
    return found or current_preview(preview_id)


def _preview_title(p: Preview) -> tuple[str, str]:
    """(title, artist) shown on the queue card."""
    if p.layout is LayoutMode.PLAYLIST:
        return p.playlist_name or tr("Playlista"), ""
    if p.layout is LayoutMode.SINGLE or p.release is None:
        first = next((t for t in p.tracks if t.selected), p.tracks[0] if p.tracks else None)
        if first is None:
            return p.url, ""
        return first.title, first.artist
    return p.release.album, p.release.album_artist


def _cover_thumb(p: Preview) -> str | None:
    if not p.chosen_cover:
        return None
    for candidate in p.covers:
        if candidate.id == p.chosen_cover:
            return candidate.thumb_url
    return covers.thumb_url(p.chosen_cover)


def _parent(rel: str) -> str:
    return rel.rsplit("/", 1)[0] if "/" in rel else ""


def _download_url(track: TrackMeta) -> str:
    if track.origin is AudioOrigin.OFFICIAL:
        return f"https://music.youtube.com/watch?v={track.video_id}"
    return f"https://www.youtube.com/watch?v={track.video_id}"


def _info_path_for(p: Preview, track: TrackMeta) -> str | None:
    """Full extraction from the preview, when fresh and about this very video."""
    if not p.full_info_path or p.full_info_fetched_at is None:
        return None
    if _now() - p.full_info_fetched_at >= INFO_MAX_AGE_S:
        return None
    if track.video_id not in Path(p.full_info_path).name:
        return None
    return p.full_info_path


def _estimate_bytes(tracks: list[TrackMeta]) -> int:
    seconds = sum(t.duration_s or ESTIMATE_DURATION_S for t in tracks)
    return int(seconds * ESTIMATE_BITRATE_BPS / 8 * SPACE_MARGIN)


def _estimate_need(p: Preview, tracks: list[TrackMeta]) -> int:
    """Bytes the downloads need: every track, plus the whole source video of chapters,
    which lies in the temp folder next to the chapters cut out of it."""
    seconds = sum(t.duration_s or ESTIMATE_DURATION_S for t in tracks)
    for video_id in {t.video_id for t in tracks if t.origin is AudioOrigin.CHAPTER}:
        chapters = [
            t for t in p.tracks if t.origin is AudioOrigin.CHAPTER and t.video_id == video_id
        ]
        ends = [t.chapter_end_s for t in chapters if t.chapter_end_s]
        seconds += max(ends) if ends else sum(t.duration_s or ESTIMATE_DURATION_S for t in chapters)
    return int(seconds * ESTIMATE_BITRATE_BPS / 8 * SPACE_MARGIN)


def _existing_files(target_root: str, dirs: set[str]) -> list[str]:
    """Relative paths of files already lying in the target folders (for naming collisions)."""
    found: list[str] = []
    for rel_dir in sorted(dirs):
        try:
            folder = (
                paths.safe_join(target_root, rel_dir)
                if rel_dir
                else paths.ensure_allowed(target_root)
            )
        except paths.PathError:
            continue
        if not folder.is_dir():
            continue
        for entry in folder.iterdir():
            if entry.is_file():
                found.append(f"{rel_dir}/{entry.name}" if rel_dir else entry.name)
    return found


def _older_album_files(new: set[Path], tags: BasicTags, fmt: str) -> tuple[list[Path], list[str]]:
    """Files of this album and format lying next to the `new` ones, and what could not be read."""
    from app import library

    album = library.same_album_key(tags.album_artist, tags.album)
    older: list[Path] = []
    errors: list[str] = []
    for folder in sorted({path.parent for path in new}) if album else []:
        for path in sorted(folder.iterdir()):
            if path in new or path.suffix.lower() != f".{fmt}" or path.name.startswith("."):
                continue
            if path.is_symlink() or not path.is_file():
                continue
            try:
                found = tagging.read_tags(path)
            except Exception as exc:  # a broken file; nobody knows whose it is
                errors.append(f"{path.name}: {type(exc).__name__}: {exc}")
                continue
            if library.same_album_key(found["album_artist"], found["album"]) == album:
                older.append(path)
    return older, errors


def _may_overwrite(spec: JobSpec, p: Preview, key: str, rel: str) -> bool:
    """Whether the track may replace a file at `rel`. The answer "overwrite" given in the preview
    covers only the files it was about; names may change and files appear until the job ends."""
    if spec.collision_policy != "overwrite":
        return False
    agreed = (p.sources.get(Source.USER) or {}).get("overwrite_files")
    if agreed is None:  # chosen in the settings or by the API caller, or an older preview
        return True
    old = agreed.get(key)
    # The playlists folder may have been renamed by a language change since the answer.
    return old is not None and playlists.current_path(
        spec.target_root, old
    ) == playlists.current_path(spec.target_root, rel)


def _file_exists(path: str) -> bool:
    try:
        return paths.ensure_allowed(path).is_file()
    except paths.PathError:
        return False


def _in_music_folders(path: str) -> bool:
    return any(Path(path).is_relative_to(root) for root in paths.allowed_roots())


def _remove_old_logs(logs_dir: Path, max_age_days: int) -> int:
    if not logs_dir.is_dir():
        return 0
    cutoff = _now() - max_age_days * 86400
    removed = 0
    for entry in logs_dir.iterdir():
        if entry.suffix != ".log" or not entry.is_file():
            continue
        with contextlib.suppress(OSError, paths.PathError):
            if entry.stat().st_mtime < cutoff and paths.safe_unlink(entry):
                removed += 1
    return removed


# ---------------------------------------------------------------- manager


class JobManager:
    def __init__(self, *, resume: bool = True) -> None:
        """`resume=False` (CLI): only jobs submitted to this manager run; others are left alone."""
        self._resume = resume
        self._since = _now()
        self._only_ids: set[str] | None = None if resume else set()
        self._running: dict[str, asyncio.Task[None]] = {}
        self._interrupts: dict[str, str] = {}
        self._level_lock = asyncio.Lock()
        self._percent: dict[str, dict[str, float]] = {}
        self._brake_until: float | None = None
        self._brake_reason: str | None = None
        self._brake_timer: asyncio.TimerHandle | None = None
        self._purge_task: asyncio.Task[None] | None = None
        self._started = False
        self._stopping = False

    # -------------------------------------------------------- lifecycle

    async def start(self) -> None:
        """Resume interrupted jobs, clean logs/orphans, start the scheduler."""
        if self._started:
            return
        _ensure_schema()
        self._stopping = False
        if self._resume:
            self._requeue_interrupted()
            active = {
                r["id"]
                for r in db.query(
                    "SELECT id FROM jobs WHERE state IN (?, ?, ?, ?)",
                    tuple(s.value for s in ACTIVE_STATES),
                )
            }
            try:
                removed = await asyncio.to_thread(
                    paths.cleanup_orphan_tmp, ORPHAN_TMP_DAYS, active_job_ids=active
                )
                if removed:
                    log.info("Removed %d orphaned temp folders", removed)
            except Exception:
                log.exception("Orphan temp cleanup failed")
            try:
                await asyncio.to_thread(
                    _remove_old_logs, config.get_config().logs_dir, LOG_RETENTION_DAYS
                )
            except Exception:
                log.exception("Old log cleanup failed")
            self._purge_task = asyncio.create_task(self._purge_loop())
        self._started = True
        self._kick()

    async def stop(self) -> None:
        self._stopping = True
        if self._brake_timer is not None:
            self._brake_timer.cancel()
            self._brake_timer = None
        if self._purge_task is not None:
            self._purge_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._purge_task
            self._purge_task = None
        running = dict(self._running)
        for job_id in running:
            self._interrupts.setdefault(job_id, _STOP)
            with contextlib.suppress(Exception):
                await self._pool().cancel(job_id)
        if running:
            _done, pending = await asyncio.wait(running.values(), timeout=STOP_GRACE_S)
            for task in pending:
                task.cancel()
            if pending:
                await asyncio.wait(pending, timeout=2)
        self._started = False

    async def _purge_loop(self) -> None:
        while True:
            try:
                removed = await asyncio.to_thread(fetch.purge_expired)
                log.info("HTTP cache: %d expired entries removed", removed)
            except Exception:
                log.exception("HTTP cache purge failed")
            await asyncio.sleep(PURGE_INTERVAL_S)

    def _requeue_interrupted(self) -> None:
        with db.tx() as conn:
            conn.execute(
                "UPDATE jobs SET state = ? WHERE state IN (?, ?, ?)",
                (JobState.QUEUED.value, *(s.value for s in RUNNING_STATES)),
            )
            conn.execute(
                "UPDATE job_tracks SET state = ? WHERE state = ?",
                (TrackState.QUEUED.value, TrackState.DOWNLOADING.value),
            )

    @staticmethod
    def _pool() -> pool.WorkerPool:
        return pool.get_pool()

    # -------------------------------------------------------- submit / control

    @staticmethod
    def _require_music_folder() -> None:
        if not config.get_config().library_chosen:
            raise JobError("no_music_folder", tr("Najpierw wybierz folder na muzykę."))

    async def submit(self, spec: JobSpec) -> str:
        self._require_music_folder()
        _ensure_schema()
        p = current_preview(spec.preview_id)
        if p is None:
            raise JobError("preview_not_found", tr("Nie znaleziono podglądu. Wklej link ponownie."))
        by_key = {t.key: t for t in p.tracks}
        keys = [k for k in dict.fromkeys(spec.selected_keys) if k in by_key and by_key[k].video_id]
        if not keys:
            raise JobError("nothing_selected", tr("Nie wybrano żadnego utworu do pobrania."))
        spec.selected_keys = keys
        # The choice made in the preview counts as it is now, like the format; the key is outside
        # JobSpec (a contract) and jobs without it are what their preview says.
        stored = to_dict(spec)
        if len(keys) == 1 and preview.saves_as_single(p):
            stored["save_as"] = "single"
            p = preview.as_single(p)
        job_id = uuid.uuid4().hex
        title, artist = _preview_title(p)
        folder = None
        first = p.paths.get(keys[0])
        if p.folder_override:
            folder = p.folder_override
        elif first is not None:
            folder = _parent(first.rel_path) or None
        now = _now()
        log_path = config.get_config().logs_dir / f"{job_id}.log"
        with db.tx() as conn:
            conn.execute(
                "INSERT INTO jobs (id, preview_id, spec, state, error, log_path, created_at) "
                "VALUES (?, ?, ?, ?, NULL, ?, ?)",
                (job_id, p.id, db.dumps(stored), JobState.QUEUED.value, str(log_path), now),
            )
            conn.execute(
                "INSERT INTO job_meta (job_id, title, artist, search_text, cover_thumb, folder, "
                "track_titles) VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    job_id,
                    title,
                    artist,
                    f"{title} {artist}".casefold(),
                    _cover_thumb(p),
                    folder,
                    db.dumps({k: by_key[k].name_override or by_key[k].title for k in keys}),
                ),
            )
            conn.executemany(
                "INSERT INTO job_tracks (job_id, track_key, state) VALUES (?, ?, ?)",
                [(job_id, k, TrackState.QUEUED.value) for k in keys],
            )
        if self._only_ids is not None:
            self._only_ids.add(job_id)
        self._log(
            job_id,
            tr(
                "Zadanie utworzone: {title} – {artist} ({n} utw., format {value}, folder {target_root}).",
                title=title,
                artist=artist,
                n=len(keys),
                value=spec.format.value,
                target_root=spec.target_root,
            ),
        )
        self._publish_state(job_id)
        self._kick()
        return job_id

    async def cancel(self, job_id: str) -> None:
        row = self._job_row_or_raise(job_id)
        state = JobState(row["state"])
        if state not in ACTIVE_STATES:
            raise JobError("not_active", tr("To zadanie już się zakończyło."))
        if job_id in self._running:
            self._interrupts[job_id] = _CANCEL
            await self._pool().cancel(job_id)
            return  # the job task finishes as CANCELLED
        self._finish_cancelled(job_id, row["spec"])
        self._kick()

    async def retry(self, job_id: str) -> None:
        self._require_music_folder()
        row = self._job_row_or_raise(job_id)
        if JobState(row["state"]) in ACTIVE_STATES or job_id in self._running:
            raise JobError("busy", tr("To zadanie jeszcze trwa."))
        if not self._requeue_job(job_id):
            raise JobError("nothing_to_retry", tr("W tym zadaniu nie ma czego ponawiać."))
        if self._only_ids is not None:
            self._only_ids.add(job_id)
        self._log(job_id, tr("Ponowienie nieudanych utworów."))
        self._leave_old_folder(job_id, row["spec"])
        self._publish_state(job_id)
        self._kick()

    def _leave_old_folder(self, job_id: str, spec_text: str) -> None:
        """A job aimed at a folder that is no longer used goes to the present library."""
        spec = db.loads(spec_text)
        target = Path(spec["target_root"]).expanduser().resolve()
        if target in paths.allowed_roots():
            return
        spec["target_root"] = str(config.get_config().library)
        self._set_job(job_id, spec=db.dumps(spec))
        self._log(
            job_id,
            tr(
                "Folder {old} nie jest już używany, pobieram do {new}.",
                old=target,
                new=spec["target_root"],
            ),
        )

    async def retry_failed(self) -> int:
        """Jobs that failed, wholly or in some tracks, since the app started."""
        self._require_music_folder()
        rows = db.query(f"SELECT j.id {_RETRY_FAILED_SQL} ORDER BY j.created_at", (self._since,))
        count = 0
        for job_id in [r["id"] for r in rows]:
            try:
                await self.retry(job_id)
                count += 1
            except JobError:
                continue
        return count

    def _requeue_job(self, job_id: str) -> bool:
        """Failed and unfinished tracks back to QUEUED, job to QUEUED. False if none."""
        with db.tx() as conn:
            cur = conn.execute(
                "UPDATE job_tracks SET state = ?, error_code = NULL, error_message = NULL "
                "WHERE job_id = ? AND state = ?",
                (TrackState.QUEUED.value, job_id, TrackState.ERROR.value),
            )
            pending = conn.execute(
                "SELECT COUNT(*) FROM job_tracks WHERE job_id = ? AND state NOT IN (?, ?)",
                (job_id, TrackState.DONE.value, TrackState.SKIPPED.value),
            ).fetchone()[0]
            if not cur.rowcount and not pending:
                return False
            conn.execute(
                "UPDATE jobs SET state = ?, error = NULL, finished_at = NULL WHERE id = ?",
                (JobState.QUEUED.value, job_id),
            )
        return True

    def clear(self, state: str) -> int:
        """Delete the finished jobs for good, with their logs. The archive and the files stay."""
        if state != "history":
            raise JobError("bad_state", tr("Można wyczyścić tylko historię pobrań."))
        states = [s.value for s in STATE_GROUPS[state]]
        rows = db.query(
            f"SELECT id FROM jobs WHERE state IN ({','.join('?' * len(states))})", states
        )
        ids = [r["id"] for r in rows if r["id"] not in self._running]
        if not ids:
            return 0
        with db.tx() as conn:
            conn.executemany("DELETE FROM jobs WHERE id = ?", [(i,) for i in ids])
        for job_id in ids:
            with contextlib.suppress(OSError, paths.PathError):
                paths.safe_unlink(self.log_path(job_id))
        self._publish_queue()
        return len(ids)

    async def resume(self) -> None:
        """Release the brake."""
        self._release_brake()

    def status(self) -> dict:
        queued = db.query_one(
            "SELECT COUNT(*) AS n FROM jobs WHERE state = ?", (JobState.QUEUED.value,)
        )
        brake = None
        if self._brake_active():
            brake = {"reason": self._brake_reason, "until": self._brake_until}
        return {
            "active": len(self._running),
            "queued": int(queued["n"]) if queued else 0,
            "brake": brake,
        }

    # -------------------------------------------------------- reading

    def list_jobs(
        self,
        *,
        state: str | None = None,
        q: str | None = None,
        cursor: str | None = None,
        limit: int = 50,
    ) -> dict:
        """{"items": [job dict], "next_cursor": str|None}, for the history also "failed": int"""
        if state is not None and state not in STATE_GROUPS:
            raise JobError("bad_state", tr("Nieznany filtr stanu zadań."))
        limit = max(1, min(int(limit), 200))
        ascending = state == "active"
        sort_key = _FINISHED_AT if state == "history" else "j.created_at"
        where: list[str] = []
        params: list[Any] = []
        if state is not None:
            states = [s.value for s in STATE_GROUPS[state]]
            where.append(f"j.state IN ({','.join('?' * len(states))})")
            params.extend(states)
        if q and q.strip():
            for word in q.casefold().split():
                escaped = word.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
                where.append("m.search_text LIKE ? ESCAPE '\\'")
                params.append(f"%{escaped}%")
        if cursor:
            try:
                key_text, cursor_id = cursor.split(":", 1)
                key = float(key_text)
            except ValueError as exc:
                raise JobError("bad_cursor", tr("Nieprawidłowy kursor listy.")) from exc
            where.append(f"({sort_key}, j.id) {'>' if ascending else '<'} (?, ?)")
            params.extend([key, cursor_id])
        order = "ASC" if ascending else "DESC"
        columns, column_params = _job_columns()
        sql = (
            f"SELECT {columns}, {sort_key} AS sort_key "
            "FROM jobs j LEFT JOIN job_meta m ON m.job_id = j.id"
            + (" WHERE " + " AND ".join(where) if where else "")
            + f" ORDER BY sort_key {order}, j.id {order} LIMIT ?"
        )
        rows = db.query(sql, (*column_params, *params, limit + 1))
        more = len(rows) > limit
        rows = rows[:limit]
        tracks = self._tracks_for([r["id"] for r in rows])
        items = [self._job_dict(r, tracks.get(r["id"], [])) for r in rows]
        next_cursor = f"{rows[-1]['sort_key']!r}:{rows[-1]['id']}" if more and rows else None
        page = {"items": items, "next_cursor": next_cursor}
        if state == "history":
            failed = db.query_one(f"SELECT COUNT(*) AS n {_RETRY_FAILED_SQL}", (self._since,))
            page["failed"] = failed["n"]
        return page

    def get_job(self, job_id: str) -> dict | None:
        row = self._job_row(job_id)
        if row is None:
            return None
        return self._job_dict(row, self._tracks_for([job_id]).get(job_id, []))

    def job_log(self, job_id: str) -> str:
        if self._job_row(job_id) is None:
            raise JobError("not_found", tr("Nie ma takiego zadania."))
        path = self.log_path(job_id)
        try:
            return path.read_text(encoding="utf-8", errors="replace")
        except FileNotFoundError:
            return ""

    def _job_row(self, job_id: str) -> Any:
        columns, params = _job_columns()
        return db.query_one(
            f"SELECT {columns} FROM jobs j LEFT JOIN job_meta m ON m.job_id = j.id WHERE j.id = ?",
            (*params, job_id),
        )

    def _job_row_or_raise(self, job_id: str) -> Any:
        row = self._job_row(job_id)
        if row is None:
            raise JobError("not_found", tr("Nie ma takiego zadania."))
        return row

    @staticmethod
    def _tracks_for(job_ids: list[str]) -> dict[str, list[Any]]:
        if not job_ids:
            return {}
        marks = ",".join("?" * len(job_ids))
        out: dict[str, list[Any]] = {}
        for r in db.query(
            f"SELECT rowid, * FROM job_tracks WHERE job_id IN ({marks}) ORDER BY rowid",
            tuple(job_ids),
        ):
            out.setdefault(r["job_id"], []).append(r)
        return out

    def _job_dict(self, row: Any, tracks: list[Any]) -> dict:
        spec = db.loads(row["spec"], {}) or {}
        titles = db.loads(row["track_titles"], {}) or {}
        percents = self._percent.get(row["id"], {})
        track_items = []
        weight = 0.0
        done = 0
        for t in tracks:
            state = TrackState(t["state"])
            pct: float | None = None
            if state is TrackState.DOWNLOADING:
                pct = percents.get(t["track_key"], 0.0)
                weight += 0.9 * pct / 100
            else:
                weight += _TRACK_WEIGHT[state]
            if state in (TrackState.DONE, TrackState.SKIPPED):
                pct = 100.0
                done += 1
            track_items.append(
                {
                    "key": t["track_key"],
                    "title": titles.get(t["track_key"], t["track_key"]),
                    "state": state.value,
                    "percent": pct,
                    "error_code": t["error_code"],
                    "error_message": localize(t["error_message"]),
                    "final_path": t["final_path"],
                }
            )
        total = len(tracks)
        error = db.loads(row["error"]) if row["error"] else None
        if error is not None:
            error["message_pl"] = localize(error.get("message_pl"))
        return {
            "id": row["id"],
            "preview_id": row["preview_id"],
            "state": row["state"],
            "title": row["title"] or "",
            "artist": row["artist"] or "",
            "cover_thumb": row["cover_thumb"],
            "format": spec.get("format"),
            "target_root": spec.get("target_root"),
            "folder": row["folder"],
            "created_at": row["created_at"],
            "started_at": row["started_at"],
            "finished_at": row["finished_at"],
            "error": error,
            "needs_review": bool(row["needs_review"]),
            "review_reasons": [localize(r) for r in db.loads(row["review_reasons"], []) or []],
            "progress": {
                "done": done,
                "total": total,
                "percent": round(100 * weight / total, 1) if total else 0.0,
            },
            "tracks": track_items,
            "album_id": row["album_id"],
        }

    # -------------------------------------------------------- persistence helpers

    @staticmethod
    def _set_job(job_id: str, **fields: Any) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        db.execute(f"UPDATE jobs SET {cols} WHERE id = ?", (*fields.values(), job_id))

    @staticmethod
    def _set_meta(job_id: str, **fields: Any) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        db.execute(f"UPDATE job_meta SET {cols} WHERE job_id = ?", (*fields.values(), job_id))

    @staticmethod
    def _set_track(job_id: str, key: str, **fields: Any) -> None:
        cols = ", ".join(f"{k} = ?" for k in fields)
        db.execute(
            f"UPDATE job_tracks SET {cols} WHERE job_id = ? AND track_key = ?",
            (*fields.values(), job_id, key),
        )

    @staticmethod
    def _track_rows(job_id: str) -> list[Any]:
        return db.query("SELECT * FROM job_tracks WHERE job_id = ? ORDER BY rowid", (job_id,))

    def log_path(self, job_id: str) -> Path:
        return config.get_config().logs_dir / f"{job_id}.log"

    def _log(self, job_id: str, message: str) -> None:
        line = f"{time.strftime('%Y-%m-%d %H:%M:%S')} {redact(message)}\n"
        try:
            folder = paths.ensure_allowed(config.get_config().logs_dir)
            folder.mkdir(parents=True, exist_ok=True)
            target = paths.ensure_allowed(folder / f"{job_id}.log")
            with target.open("a", encoding="utf-8") as fh:
                fh.write(line)
        except (OSError, paths.PathError):
            log.exception("Cannot write job log")

    # -------------------------------------------------------- events

    def _publish_state(self, job_id: str) -> None:
        job = self.get_job(job_id)
        if job is not None:
            events.publish(f"job:{job_id}", "job.state", job)
        self._publish_queue()

    def _publish_queue(self) -> None:
        events.publish("queue", "queue.changed", self.status())

    def _progress(
        self,
        job_id: str,
        track_key: str | None,
        stage: str,
        percent: float | None = None,
        message: str | None = None,
    ) -> None:
        event = ProgressEvent(job_id, track_key, stage, percent, None, None, message)
        events.publish(f"job:{job_id}", "job.progress", to_dict(event))

    def _on_worker_event(self, job_id: str, event: dict) -> None:
        kind = event.get("type")
        if kind == "log":
            self._log(job_id, str(event.get("message") or ""))
            return
        if kind != "progress":
            return
        key = event.get("track_key")
        pct = event.get("percent")
        if (
            isinstance(key, str)
            and isinstance(pct, (int, float))
            and event.get("stage") == "download"
        ):
            self._percent.setdefault(job_id, {})[key] = float(pct)
        progress = ProgressEvent(
            job_id=job_id,
            track_key=key if isinstance(key, str) else None,
            stage=str(event.get("stage") or "download"),
            percent=float(pct) if isinstance(pct, (int, float)) else None,
            speed_bps=event.get("speed_bps"),
            eta_s=event.get("eta_s"),
            message=event.get("message"),
        )
        events.publish(f"job:{job_id}", "job.progress", to_dict(progress))

    # -------------------------------------------------------- brake

    def _brake_active(self) -> bool:
        if self._brake_until is None:
            return False
        if _now() >= self._brake_until:
            self._brake_until = self._brake_reason = None
            return False
        return True

    def _trigger_brake(self, code: str) -> None:
        if self._brake_active():
            return
        self._brake_until = _now() + BRAKE_SECONDS
        self._brake_reason = error_message(code)
        log.warning("Queue brake for %s s (%s)", BRAKE_SECONDS, code)
        events.publish(
            "system", "system.brake", {"reason": self._brake_reason, "until": self._brake_until}
        )
        for job_id in list(self._running):
            self._interrupts.setdefault(job_id, _BRAKE)
            self._log(
                job_id,
                tr(
                    "Hamulec: kolejka wstrzymana na {brake_seconds} min ({code}).",
                    brake_seconds=BRAKE_SECONDS // 60,
                    code=code,
                ),
            )
            asyncio.get_running_loop().create_task(self._pool().cancel(job_id))
        if self._brake_timer is not None:
            self._brake_timer.cancel()
        self._brake_timer = asyncio.get_running_loop().call_later(
            BRAKE_SECONDS, self._release_brake
        )
        self._publish_queue()

    def _release_brake(self) -> None:
        was_on = self._brake_until is not None
        self._brake_until = self._brake_reason = None
        if self._brake_timer is not None:
            self._brake_timer.cancel()
            self._brake_timer = None
        if was_on:
            events.publish("system", "system.brake", {"reason": None, "until": None})
        self._kick()
        self._publish_queue()

    # -------------------------------------------------------- scheduler

    def _kick(self) -> None:
        if not self._started or self._stopping or self._brake_active():
            return
        limit = int(settings.get_settings().get("parallel_albums") or 1)
        if len(self._running) >= limit:
            return
        rows = db.query(
            "SELECT id FROM jobs WHERE state = ? ORDER BY created_at, rowid",
            (JobState.QUEUED.value,),
        )
        started = False
        for r in rows:
            if len(self._running) >= limit:
                break
            job_id = r["id"]
            if job_id in self._running:
                continue
            if self._only_ids is not None and job_id not in self._only_ids:
                continue
            self._interrupts.pop(job_id, None)
            self._running[job_id] = asyncio.get_running_loop().create_task(self._run_job(job_id))
            started = True
        if started:
            self._publish_queue()

    async def _run_job(self, job_id: str) -> None:
        try:
            await self._process(job_id)
        except _Failed as exc:
            self._fail(job_id, exc.code, exc.message_pl, exc.detail)
        except _Cancelled:
            self._finish_cancelled(job_id)
        except asyncio.CancelledError:
            self._log(job_id, tr("Zadanie przerwane przy zamykaniu aplikacji."))
            raise
        except Exception as exc:
            log.exception("Job %s failed", job_id)
            self._fail(job_id, "unknown", None, f"{type(exc).__name__}: {exc}")
        finally:
            self._running.pop(job_id, None)
            self._interrupts.pop(job_id, None)
            self._percent.pop(job_id, None)
            if not self._stopping:
                self._kick()
                self._publish_queue()

    def _fail(self, job_id: str, code: str, message_pl: str | None, detail: str | None) -> None:
        message = message_pl or error_message(code)
        self._log(
            job_id,
            tr("Błąd zadania [{code}]: {message}", code=code, message=message)
            + (f" ({detail})" if detail else ""),
        )
        self._set_job(
            job_id,
            state=JobState.ERROR.value,
            error=_error_json(code, message),
            finished_at=_now(),
        )
        self._publish_state(job_id)

    def _requeue_after_interrupt(self, job_id: str) -> None:
        with db.tx() as conn:
            conn.execute(
                "UPDATE job_tracks SET state = ? WHERE job_id = ? AND state = ?",
                (TrackState.QUEUED.value, job_id, TrackState.DOWNLOADING.value),
            )
            conn.execute("UPDATE jobs SET state = ? WHERE id = ?", (JobState.QUEUED.value, job_id))
        self._log(job_id, tr("Zadanie wraca do kolejki."))
        self._publish_state(job_id)

    def _finish_cancelled(self, job_id: str, spec_json: str | None = None) -> None:
        with db.tx() as conn:
            conn.execute(
                "UPDATE job_tracks SET state = ? WHERE job_id = ? AND state = ?",
                (TrackState.QUEUED.value, job_id, TrackState.DOWNLOADING.value),
            )
            conn.execute(
                "UPDATE jobs SET state = ?, error = ?, finished_at = ? WHERE id = ?",
                (
                    JobState.CANCELLED.value,
                    _error_json("cancelled", error_message("cancelled")),
                    _now(),
                    job_id,
                ),
            )
        spec = db.loads(spec_json) if spec_json else None
        if spec is None:
            row = db.query_one("SELECT spec FROM jobs WHERE id = ?", (job_id,))
            spec = db.loads(row["spec"]) if row else None
        if spec:
            self._remove_tmp(job_id, spec.get("target_root"))
        self._log(job_id, tr("Zadanie anulowane."))
        self._publish_state(job_id)

    def _remove_tmp(self, job_id: str, target_root: str | None) -> None:
        """Remove the job's temp folder (both possible places) and an empty .dlad-tmp."""
        candidates = [config.get_config().tmp_dir / job_id]
        if target_root:
            for root in paths.allowed_roots():
                candidates.append(root / paths.TMP_DIR_NAME / job_id)
        for folder in candidates:
            if folder.is_dir():
                try:
                    paths.safe_rmtree(folder)
                except (OSError, paths.PathError):
                    log.exception("Cannot remove temp folder")
            parent = folder.parent
            if parent.name == paths.TMP_DIR_NAME:
                with contextlib.suppress(OSError):
                    parent.rmdir()  # only when empty: the library stays clean

    # -------------------------------------------------------- one album

    async def _process(self, job_id: str) -> None:
        row = self._job_row_or_raise(job_id)
        stored = db.loads(row["spec"])
        spec = from_dict(JobSpec, stored)
        single = stored.get("save_as") == "single"
        p = current_preview(spec.preview_id)
        if p is None:
            raise _Failed(
                "unknown", tr("Podgląd tego zadania już nie istnieje. Wklej link ponownie.")
            )
        if single:
            p = preview.as_single(p)
        self._set_job(
            job_id,
            state=JobState.DOWNLOADING.value,
            error=None,
            started_at=row["started_at"] or _now(),
        )
        self._log(job_id, tr("Start zadania."))
        self._publish_state(job_id)
        if not await asyncio.to_thread(_reachable, Path(spec.target_root)):
            raise _disconnected(spec.target_root)
        try:
            tmp = await asyncio.to_thread(paths.tmp_dir_for, spec.target_root, job_id)
        except paths.PathError as exc:
            raise _Failed("folder_denied", None, exc.detail) from exc

        to_download = await self._prepare_tracks(job_id, spec, p, tmp)
        if to_download:
            need = _estimate_need(p, to_download)
            for where in (spec.target_root, str(tmp)):
                free = await asyncio.to_thread(paths.free_space, where)
                if free < need:
                    raise _Failed(
                        "no_space",
                        tr(
                            "{no_space} Potrzeba ok. {need} MB, wolne {free} MB.",
                            no_space=error_message("no_space"),
                            need=need // 2**20,
                            free=free // 2**20,
                        ),
                        where,
                    )
            await self._download_all(job_id, spec, p, to_download, tmp)

        reason = self._interrupts.get(job_id)
        if reason == _CANCEL:
            self._finish_cancelled(job_id)
            return
        if reason in (_BRAKE, _STOP):
            self._requeue_after_interrupt(job_id)
            return
        await self._finalize(job_id, spec, tmp, single)

    async def _prepare_tracks(
        self, job_id: str, spec: JobSpec, p: Preview, tmp: Path
    ) -> list[TrackMeta]:
        """Resume and archive rules; returns the tracks that still need downloading."""
        by_key = {t.key: t for t in p.tracks}
        out: list[TrackMeta] = []
        archived_elsewhere: list[tuple[TrackMeta, str]] = []
        for r in self._track_rows(job_id):
            key = r["track_key"]
            state = TrackState(r["state"])
            if state in _HAS_TMP_FILE:
                if r["tmp_path"] and _file_exists(r["tmp_path"]):
                    continue  # downloaded before a restart
                state = TrackState.QUEUED
                self._set_track(job_id, key, state=state.value, tmp_path=None)
            if state is TrackState.DOWNLOADING:
                state = TrackState.QUEUED
            if state is not TrackState.QUEUED:
                continue
            track = by_key.get(key)
            if track is None or not track.video_id:
                self._set_track(
                    job_id,
                    key,
                    state=TrackState.ERROR.value,
                    error_code="unavailable",
                    error_message=tr("Utworu nie ma już w podglądzie."),
                )
                continue
            chapter = track.chapter_index if track.chapter_index is not None else -1
            archived = db.query_one(
                "SELECT path FROM archive WHERE video_id = ? AND chapter_index = ? AND format = ?",
                (track.video_id, chapter, spec.format.value),
            )
            if archived is not None:
                if _file_exists(archived["path"]):
                    archived_elsewhere.append((track, archived["path"]))
                    continue
                if _in_music_folders(archived["path"]):
                    why = N_(
                        "{title}: plik z archiwum zniknął z dysku ({path}), pobieram ponownie."
                    )
                else:
                    why = N_("{title}: plik leży poza Biblioteką ({path}), pobieram ponownie.")
                self._log(job_id, tr(why, title=track.title, path=archived["path"]))
            # == T19: chapters ==
            _t19_sponsorblock_choice(spec, p)
            # == end T19 ==
            out.append(track)
        if archived_elsewhere:
            await self._reuse_archived(job_id, spec, p, tmp, archived_elsewhere)
        return out

    async def _reuse_archived(
        self,
        job_id: str,
        spec: JobSpec,
        p: Preview,
        tmp: Path,
        archived: list[tuple[TrackMeta, str]],
    ) -> None:
        """Tracks already in the archive: skip when the file is where this job would put it,
        otherwise copy it into the job (e.g. a single downloaded before its album), so the
        album gets the track with its own number and tags without downloading it again
        (docs/decyzje.md, 2026-12-10)."""
        planned = await self._naming(p, spec, [t for t, _ in archived], [])
        for track, old in archived:
            res = planned.get(track.key)
            try:
                same = res is None
                if res is not None:
                    new = paths.safe_join(spec.target_root, res.rel_path)
                    kept = paths.ensure_allowed(old)
                    # An untitled chapter ("Chapter 3") is named in the interface language, so
                    # after a language change the same file has another name.
                    untitled = track.chapter_index is not None and begins_like(
                        track.name_override or track.title, N_("Rozdział {i}")
                    )
                    same = new == kept or (untitled and new.parent == kept.parent)
            except paths.PathError:
                same = True  # cannot tell where it would go: keep the old rule and skip
            if same:
                self._set_track(
                    job_id,
                    track.key,
                    state=TrackState.SKIPPED.value,
                    final_path=old,
                    error_message=tr("Już pobrany w tym formacie."),
                )
                self._log(
                    job_id, tr("{title}: już pobrany ({old}), pomijam.", title=track.title, old=old)
                )
                continue
            copy = tmp / f"archived-{uuid.uuid4().hex}{Path(old).suffix}"
            try:
                await asyncio.to_thread(paths.safe_copy, old, copy)
            except (paths.PathError, OSError) as exc:
                self._track_error(job_id, track, "unknown", tr("Nie udało się skopiować pliku."))
                self._log(
                    job_id, tr("{title}: kopia z {old}: {exc}", title=track.title, old=old, exc=exc)
                )
                continue
            self._set_track(
                job_id, track.key, state=TrackState.DOWNLOADED.value, tmp_path=str(copy)
            )
            self._log(
                job_id,
                tr(
                    "{title}: już pobrany ({old}), kopiuję do tego albumu.",
                    title=track.title,
                    old=old,
                ),
            )

    async def _download_all(
        self, job_id: str, spec: JobSpec, p: Preview, tracks: list[TrackMeta], tmp: Path
    ) -> None:
        current = settings.get_settings()
        limit = asyncio.Semaphore(max(1, int(current.get("parallel_tracks") or 3)))
        cookie = settings.cookie_file()
        common = {
            "format": spec.format.value,
            "tmp_dir": str(tmp),
            "cookiefile": str(cookie) if cookie else None,
            "rate_limit_bps": current.get("rate_limit_bps"),
            "retries": int(current.get("retries") or 0),
            "sponsorblock": spec.sponsorblock,
            "ydl_extra": spec.ydl_extra,
        }

        async def one(track: TrackMeta) -> None:
            async with limit:
                await self._download_one(job_id, p, track, common, tmp)

        # == T19: chapters ==
        # One download per chapter video (it cuts all its queued chapters), under the same
        # limit and after the same free space check as the tracks.
        chapter_videos: dict[str, TrackMeta] = {}
        for t in tracks:
            if t.origin is AudioOrigin.CHAPTER:
                chapter_videos.setdefault(t.video_id or "", t)

        async def chapters(first: TrackMeta) -> None:
            async with limit:
                await _t19_download_chapters(self, job_id, spec, p, tmp, first)

        tracks = [t for t in tracks if t.origin is not AudioOrigin.CHAPTER]
        await asyncio.gather(
            *(chapters(t) for t in chapter_videos.values()), *(one(t) for t in tracks)
        )
        # == end T19 ==

    async def _download_one(
        self, job_id: str, p: Preview, track: TrackMeta, common: dict, tmp: Path
    ) -> None:
        if self._interrupts.get(job_id) or self._brake_active():
            return
        key = track.key
        db.execute(
            "UPDATE job_tracks SET state = ?, attempts = attempts + 1, error_code = NULL, "
            "error_message = NULL WHERE job_id = ? AND track_key = ?",
            (TrackState.DOWNLOADING.value, job_id, key),
        )
        self._percent.setdefault(job_id, {})[key] = 0.0
        self._publish_state(job_id)
        payload = {
            **common,
            "track_key": key,
            "video_id": track.video_id,
            "url": _download_url(track),
            "info_path": _info_path_for(p, track),
        }
        self._log(job_id, tr("{title}: pobieranie {url}", title=track.title, url=payload["url"]))
        result = await self._pool().run(
            "download_track",
            payload,
            job_id=job_id,
            on_event=lambda ev: self._on_worker_event(job_id, ev),
        )
        error = result.get("error") if isinstance(result, dict) else None
        if error is None and not (isinstance(result, dict) and result.get("path")):
            error = {"code": "worker_crashed", "message_pl": None, "detail": "no path"}
        if error is not None:
            code = error.get("code") or "unknown"
            if self._interrupts.get(job_id) or code == "cancelled":
                self._set_track(job_id, key, state=TrackState.QUEUED.value)
            elif code in BRAKE_CODES:
                self._set_track(job_id, key, state=TrackState.QUEUED.value)
                self._log(
                    job_id,
                    tr("{title}: {code}, utwór wraca do kolejki.", title=track.title, code=code),
                )
                self._trigger_brake(code)
            else:
                message = error.get("message_pl") or error_message(code)
                self._set_track(
                    job_id,
                    key,
                    state=TrackState.ERROR.value,
                    error_code=code,
                    error_message=message,
                )
                detail = error.get("detail")
                self._log(
                    job_id,
                    tr(
                        "{title}: błąd [{code}] {message}",
                        title=track.title,
                        code=code,
                        message=message,
                    )
                    + (f" ({detail})" if detail else ""),
                )
            self._percent.get(job_id, {}).pop(key, None)
            self._publish_state(job_id)
            return
        path = str(result["path"])
        try:
            resolved = paths.ensure_allowed(path)
            if not resolved.is_relative_to(tmp) or not resolved.is_file():
                raise paths.PathError(tr("Plik spoza folderu tymczasowego."), detail=path)
        except paths.PathError as exc:
            self._set_track(
                job_id,
                key,
                state=TrackState.ERROR.value,
                error_code="unknown",
                error_message=error_message("unknown"),
            )
            self._log(
                job_id,
                tr(
                    "{title}: nieprawidłowy plik wynikowy ({detail}).",
                    title=track.title,
                    detail=exc.detail,
                ),
            )
        else:
            self._set_track(job_id, key, state=TrackState.DOWNLOADED.value, tmp_path=str(resolved))
            note = f" ({tr('zakodowano ponownie')})" if result.get("reencoded") else ""
            self._log(job_id, tr("{title}: pobrano{note}.", title=track.title, note=note))
        self._percent.get(job_id, {}).pop(key, None)
        self._publish_state(job_id)

    # -------------------------------------------------------- finalization

    async def _naming(
        self, p: Preview, spec: JobSpec, tracks: list[TrackMeta], existing: list[str]
    ) -> dict[str, PathResult]:
        payload = {
            "layout": p.layout.value,
            "release": to_dict(p.release) if p.release is not None else None,
            "tracks": [to_dict(t) for t in tracks],
            "template": spec.template,
            "ext": spec.format.value,
            "playlist_name": p.playlist_name,
            "folder_override": p.folder_override,
            "existing": existing,
            "collision_policy": spec.collision_policy,
            "existing_folder": await asyncio.to_thread(
                preview.existing_folder, p, spec.target_root, spec.template
            ),
            "playlists_folder": playlists.folder(spec.target_root),
            "playlist_total": len(p.tracks),
        }
        result = await self._pool().helper("naming.build_paths", payload)
        if "error" in result:
            err = result["error"] or {}
            raise _Failed("unknown", tr("Nie udało się wyliczyć nazw plików."), err.get("detail"))
        return {k: from_dict(PathResult, v) for k, v in result["paths"].items()}

    async def _cover_jpeg(self, job_id: str, p: Preview, tmp: Path) -> tuple[bytes | None, bool]:
        """(square JPEG of the chosen cover or None, failed)."""
        if not p.chosen_cover:
            return None, False
        try:
            src = await covers.full_image(p.chosen_cover)
            dst = tmp / "cover-embed.jpg"
            await asyncio.to_thread(covers.square_jpeg, src, dst)
            return await asyncio.to_thread(dst.read_bytes), False
        except Exception as exc:
            self._log(
                job_id,
                tr(
                    "Nie udało się przygotować okładki: {kind}: {exc}",
                    kind=type(exc).__name__,
                    exc=exc,
                ),
            )
            return None, True

    async def _finalize(self, job_id: str, spec: JobSpec, tmp: Path, single: bool) -> None:
        if not any(TrackState(r["state"]) in _HAS_TMP_FILE for r in self._track_rows(job_id)):
            self._complete(job_id, spec, [])  # nothing new to place (archive, errors)
            return
        self._set_job(job_id, state=JobState.PROCESSING.value)
        self._publish_state(job_id)
        self._progress(job_id, None, "postprocess", None, tr("Czekam na metadane"))
        p = await _settled_preview(spec.preview_id)
        if p is None:
            raise _Failed("unknown", tr("Podgląd tego zadania już nie istnieje."))
        if single:
            p = preview.as_single(p)
        by_key = {t.key: t for t in p.tracks}
        rows = [r for r in self._track_rows(job_id) if TrackState(r["state"]) in _HAS_TMP_FILE]
        rows = [r for r in rows if r["track_key"] in by_key]
        reasons = [i.message for i in p.issues if i.resolved is None]
        if rows:
            reasons += await self._place_tracks(job_id, spec, p, tmp, rows, reasons)
        self._complete(job_id, spec, reasons)

    async def _place_tracks(
        self,
        job_id: str,
        spec: JobSpec,
        p: Preview,
        tmp: Path,
        rows: list[Any],
        issue_reasons: list[str],
    ) -> list[str]:
        """Naming, tags, ReplayGain, move, cover.jpg, archive, library, older files' album gain.

        Returns new review reasons (problems found here).
        """
        reasons: list[str] = []
        by_key = {t.key: t for t in p.tracks}
        tracks = [by_key[r["track_key"]] for r in rows]
        tmp_paths = {r["track_key"]: r["tmp_path"] for r in rows}

        first = await self._naming(p, spec, tracks, [])
        dirs = {_parent(res.rel_path) for res in first.values()}
        existing = await asyncio.to_thread(_existing_files, spec.target_root, dirs)
        planned = await self._naming(p, spec, tracks, existing) if existing else first

        folder = _parent(next(iter(planned.values())).rel_path) if planned else None
        self._set_meta(job_id, folder=folder or None)
        titles = {t.key: t.name_override or t.title for t in tracks}
        self._set_meta(job_id, track_titles=db.dumps(self._merged_titles(job_id, titles)))

        to_place: list[TrackMeta] = []
        folders_logged: set[str] = set()
        for track in tracks:
            res = planned.get(track.key)
            if res is None:
                self._track_error(job_id, track, "unknown", tr("Brak nazwy pliku dla utworu."))
                continue
            for problem in res.problems:
                if not begins_like(problem, FOLDER_CHARS_PROBLEM):
                    self._log(job_id, f"{track.title}: {problem}")
                elif (parent := _parent(res.rel_path)) not in folders_logged:
                    folders_logged.add(parent)
                    self._log(job_id, f"{parent}: {problem}")
            if res.collision and not _may_overwrite(spec, p, track.key, res.rel_path):
                self._set_track(
                    job_id,
                    track.key,
                    state=TrackState.SKIPPED.value,
                    error_message=tr(
                        "Plik już istnieje: {rel_path}. Pominięto.", rel_path=res.rel_path
                    ),
                )
                self._log(
                    job_id,
                    tr(
                        "{title}: plik {rel_path} już istnieje, pomijam.",
                        title=track.title,
                        rel_path=res.rel_path,
                    ),
                )
                continue
            to_place.append(track)

        if self._interrupts.get(job_id) == _CANCEL:
            raise _Cancelled
        self._set_job(job_id, state=JobState.TAGGING.value)
        self._publish_state(job_id)

        cover, cover_failed = await self._cover_jpeg(job_id, p, tmp)
        if cover_failed:
            reasons.append(tr("Nie udało się dołączyć okładki."))

        full = preview.full_release(p)
        tagged: list[TrackMeta] = []
        for track in to_place:
            self._progress(job_id, track.key, "tag")
            tags = tagging.basic_tags_for(track, p.release, p.layout, full=full)
            try:
                await asyncio.to_thread(tagging.write_tags, tmp_paths[track.key], tags, cover)
                if p.layout is not LayoutMode.ALBUM:
                    await asyncio.to_thread(tagging.drop_album_gain, tmp_paths[track.key])
            except Exception as exc:
                self._track_error(job_id, track, "unknown", tr("Nie udało się zapisać tagów."))
                self._log(job_id, f"{track.title}: tags: {type(exc).__name__}: {exc}")
                continue
            self._set_track(job_id, track.key, state=TrackState.TAGGED.value)
            tagged.append(track)
        self._publish_state(job_id)

        measured: dict[str, replaygain.Measurement] = {}
        if spec.replaygain and tagged:
            self._progress(job_id, None, "replaygain")
            try:
                measured = await asyncio.to_thread(
                    self._replaygain, [tmp_paths[t.key] for t in tagged], spec, p.layout
                )
            except Exception as exc:
                reasons.append(tr(REPLAYGAIN_FAILED))
                self._log(job_id, f"ReplayGain: {type(exc).__name__}: {exc}")

        if self._interrupts.get(job_id) == _CANCEL:
            raise _Cancelled

        # The playlists folder may be renamed by a language change, but not in between
        # moving the files and storing their paths.
        in_playlists = p.layout is LayoutMode.PLAYLIST and not p.folder_override
        async with playlists.LOCK if in_playlists else contextlib.nullcontext():
            placed: list[tuple[TrackMeta, Path]] = []
            for track in tagged:
                rel = planned[track.key].rel_path
                if in_playlists:
                    rel = playlists.current_path(spec.target_root, rel)
                self._progress(job_id, track.key, "move")
                try:
                    dst = await asyncio.to_thread(
                        paths.spelled_on_disk, paths.safe_join(spec.target_root, rel)
                    )
                    final = await asyncio.to_thread(
                        paths.atomic_move,
                        tmp_paths[track.key],
                        dst,
                        overwrite=_may_overwrite(spec, p, track.key, rel),
                    )
                except paths.PathError as exc:
                    self._track_error(job_id, track, "folder_denied", exc.message_pl)
                    self._log(job_id, f"{track.title}: {exc.message_pl} ({exc.detail})")
                    continue
                except OSError as exc:
                    code = "no_space" if getattr(exc, "errno", None) == 28 else "unknown"
                    message = error_message(code)
                    if isinstance(exc, FileExistsError):
                        message = tr("Plik już istnieje: {rel}.", rel=rel)
                    elif not await asyncio.to_thread(_reachable, Path(spec.target_root)):
                        code = "folder_denied"
                        message = _disconnected(spec.target_root).message_pl
                    self._track_error(job_id, track, code, message)
                    self._log(
                        job_id, tr("{title}: przeniesienie: {exc}", title=track.title, exc=exc)
                    )
                    continue
                self._set_track(
                    job_id, track.key, state=TrackState.DONE.value, final_path=str(final)
                )
                self._log(job_id, tr("{title}: zapisano {final}", title=track.title, final=final))
                placed.append((track, final))
            self._publish_state(job_id)

            cover_files: dict[Path, Path] = {}
            if cover is not None and p.layout is LayoutMode.ALBUM:
                for folder_path in dict.fromkeys(final.parent for _t, final in placed):
                    try:
                        written = await asyncio.to_thread(
                            tagging.write_cover_file, folder_path, cover, p.layout
                        )
                    except (OSError, paths.PathError) as exc:
                        self._log(job_id, f"cover.jpg: {exc}")
                        continue
                    if written is not None:
                        cover_files[folder_path] = written

            if placed:
                errors = self._error_reasons(job_id)
                self._record_library(
                    job_id, spec, p, placed, cover_files, [*errors, *issue_reasons, *reasons]
                )

        # After the library, so that closing the app during a long measurement loses nothing.
        if placed and measured and p.layout is LayoutMode.ALBUM:
            new = {final: measured[tmp_paths[track.key]] for track, final in placed}
            tags = tagging.basic_tags_for(placed[0][0], p.release, p.layout)
            if not await self._level_album(job_id, spec, new, tags):
                reasons.append(tr(REPLAYGAIN_FAILED))
                self._add_library_reason({final.parent for final in new}, reasons[-1])
        return reasons

    @staticmethod
    def _replaygain(
        files: list[str], spec: JobSpec, layout: LayoutMode
    ) -> dict[str, replaygain.Measurement]:
        measured = replaygain.measure_files(list(files))
        results = {path: m.loudness for path, m in measured.items()}
        album = replaygain.album_loudness(measured.values()) if layout is LayoutMode.ALBUM else None
        replaygain.apply(list(files), results, spec.format, layout, album=album)
        return measured

    async def _level_album(
        self,
        job_id: str,
        spec: JobSpec,
        new: dict[Path, replaygain.Measurement],
        tags: BasicTags,
    ) -> bool:
        """Give the new files and the older ones of the same album one album gain."""

        def work() -> list[str]:
            older, unreadable = _older_album_files(set(new), tags, spec.format.value)
            return unreadable + (replaygain.level_album(new, older, spec.format) if older else [])

        try:
            # One at a time: the later of two jobs saving to one album must see all its files.
            async with self._level_lock:
                errors = await asyncio.to_thread(work)
        except Exception as exc:
            errors = [f"{type(exc).__name__}: {exc}"]
        for error in errors:
            self._log(job_id, f"ReplayGain: {error}")
        return not errors

    @staticmethod
    def _add_library_reason(folders: set[Path], reason: str) -> None:
        with db.tx() as conn:
            for folder in folders:
                row = conn.execute(
                    "SELECT id, review_reasons FROM library_albums WHERE folder_path = ?",
                    (str(folder),),
                ).fetchone()
                if row is None:  # the album was moved meanwhile
                    continue
                merged = list(dict.fromkeys([*db.loads(row["review_reasons"], []), reason]))
                conn.execute(
                    "UPDATE library_albums SET needs_review = 1, review_reasons = ? WHERE id = ?",
                    (db.dumps(merged), row["id"]),
                )

    def _merged_titles(self, job_id: str, titles: dict[str, str]) -> dict[str, str]:
        row = db.query_one("SELECT track_titles FROM job_meta WHERE job_id = ?", (job_id,))
        merged = db.loads(row["track_titles"], {}) if row else {}
        merged.update(titles)
        return merged

    def _track_error(self, job_id: str, track: TrackMeta, code: str, message: str) -> None:
        self._set_track(
            job_id, track.key, state=TrackState.ERROR.value, error_code=code, error_message=message
        )

    def _error_reasons(self, job_id: str) -> list[str]:
        row = db.query_one("SELECT track_titles FROM job_meta WHERE job_id = ?", (job_id,))
        titles = db.loads(row["track_titles"], {}) if row else {}
        return [
            tr(
                "Nie udało się: {titles} – {error_message}",
                titles=titles.get(r["track_key"], r["track_key"]),
                error_message=r["error_message"],
            )
            for r in self._track_rows(job_id)
            if r["state"] == TrackState.ERROR.value
        ]

    def _record_library(
        self,
        job_id: str,
        spec: JobSpec,
        p: Preview,
        placed: list[tuple[TrackMeta, Path]],
        cover_files: dict[Path, Path],
        reasons: list[str],
    ) -> None:
        """Archive + library_albums (one row per folder, merged formats) + library_tracks."""
        now = _now()
        fmt = spec.format.value
        groups: dict[Path, list[tuple[TrackMeta, Path]]] = {}
        for track, final in placed:
            groups.setdefault(final.parent, []).append((track, final))
        with db.tx() as conn:
            for folder, items in groups.items():
                first_track = items[0][0]
                album, album_artist, year = self._album_fields(p, first_track)
                row = conn.execute(
                    "SELECT id, formats, review_reasons FROM library_albums WHERE folder_path = ?",
                    (str(folder),),
                ).fetchone()
                needs = bool(reasons)
                if row is None:
                    cur = conn.execute(
                        "INSERT INTO library_albums (folder_path, layout, album_artist, album, "
                        "release_year, mb_release_id, mb_release_group_id, formats, cover_path, "
                        "origin, needs_review, review_reasons, downloaded_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'dlad', ?, ?, ?)",
                        (
                            str(folder),
                            p.layout.value,
                            album_artist,
                            album,
                            year,
                            p.release.mb_release_id
                            if p.release and p.layout is LayoutMode.ALBUM
                            else None,
                            p.release.mb_release_group_id
                            if p.release and p.layout is LayoutMode.ALBUM
                            else None,
                            db.dumps([fmt]),
                            str(cover_files[folder]) if folder in cover_files else None,
                            int(needs),
                            db.dumps(reasons),
                            now,
                        ),
                    )
                    album_id = cur.lastrowid
                else:
                    album_id = row["id"]
                    formats = list(dict.fromkeys([*db.loads(row["formats"], []), fmt]))
                    old_reasons = db.loads(row["review_reasons"], []) or []
                    # Same format again (e.g. a retry) replaces the review state; another
                    # format adds to it, the other files are still what they were.
                    if set(db.loads(row["formats"], [])) <= {fmt}:
                        merged = list(reasons)
                    else:
                        merged = list(dict.fromkeys([*old_reasons, *reasons]))
                    conn.execute(
                        "UPDATE library_albums SET formats = ?, needs_review = ?, "
                        "review_reasons = ?, downloaded_at = ?, "
                        "cover_path = COALESCE(?, cover_path), "
                        "mb_release_id = COALESCE(mb_release_id, ?) WHERE id = ?",
                        (
                            db.dumps(formats),
                            int(bool(merged)),
                            db.dumps(merged),
                            now,
                            str(cover_files[folder]) if folder in cover_files else None,
                            p.release.mb_release_id if p.release else None,
                            album_id,
                        ),
                    )
                for track, final in items:
                    tags = tagging.basic_tags_for(track, p.release, p.layout)
                    chapter = track.chapter_index if track.chapter_index is not None else -1
                    conn.execute(
                        "INSERT INTO library_tracks (album_id, path, format, disc, track, title, "
                        "artist, duration_s, video_id, chapter_index, mb_recording_id) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT(path) DO UPDATE SET "
                        "album_id = excluded.album_id, format = excluded.format, "
                        "disc = excluded.disc, track = excluded.track, title = excluded.title, "
                        "artist = excluded.artist, duration_s = excluded.duration_s, "
                        "video_id = excluded.video_id, chapter_index = excluded.chapter_index, "
                        "mb_recording_id = excluded.mb_recording_id",
                        (
                            album_id,
                            str(final),
                            fmt,
                            tags.disc_number,
                            tags.track_number,
                            tags.title,
                            tags.artist,
                            track.duration_s,
                            track.video_id,
                            track.chapter_index,
                            track.mb_recording_id,
                        ),
                    )
                    conn.execute(
                        "INSERT OR REPLACE INTO archive (video_id, chapter_index, format, path, "
                        "album_id, downloaded_at) VALUES (?, ?, ?, ?, ?, ?)",
                        (track.video_id, chapter, fmt, str(final), album_id, now),
                    )

    @staticmethod
    def _album_fields(p: Preview, track: TrackMeta) -> tuple[str | None, str | None, int | None]:
        if p.layout is LayoutMode.PLAYLIST:
            return p.playlist_name or tr("Playlista"), None, None
        tags = tagging.basic_tags_for(track, p.release, p.layout)
        if p.layout is LayoutMode.SINGLE:
            return SINGLES_FOLDER, tags.album_artist, None
        return tags.album, tags.album_artist, tags.release_year

    def _complete(self, job_id: str, spec: JobSpec, extra: list[str]) -> None:
        rows = self._track_rows(job_id)
        ok = [r for r in rows if r["state"] in (TrackState.DONE.value, TrackState.SKIPPED.value)]
        failed = [r for r in rows if r["state"] == TrackState.ERROR.value]
        reasons = list(dict.fromkeys([*self._error_reasons(job_id), *extra]))
        self._set_meta(job_id, needs_review=int(bool(reasons)), review_reasons=db.dumps(reasons))
        self._remove_tmp(job_id, spec.target_root)
        if failed and not ok:
            first = failed[0]
            code = first["error_code"] or "unknown"
            message = (
                first["error_message"]
                if len(failed) == 1
                else tr(
                    "Żaden utwór się nie udał. Pierwszy błąd: {error_message}",
                    error_message=first["error_message"],
                )
            )
            self._fail(job_id, code, message, None)
            return
        self._set_job(job_id, state=JobState.DONE.value, error=None, finished_at=_now())
        self._log(
            job_id,
            tr("Gotowe: {n} z {n2} utworów", n=len(ok), n2=len(rows))
            + (tr(", do sprawdzenia: {items}", items="; ".join(reasons)) if reasons else "."),
        )
        self._publish_state(job_id)


_manager: JobManager | None = None


def get_manager() -> JobManager:
    global _manager
    if _manager is None:
        _manager = JobManager()
    return _manager


def set_manager(manager: JobManager | None) -> None:
    global _manager
    _manager = manager


# == T19: chapters ==
# Called from the T19 hooks in JobManager:
# - _t19_sponsorblock_choice (_prepare_tracks): the SponsorBlock switch of the preview
#   ("Szczegóły") wins over the preset; the worker itself never cuts official audio
#   (music.youtube.com).
# - _t19_download_chapters (_download_all, after the free space check, under the
#   parallel_tracks limit): one call per video downloads all queued chapters of that video
#   at once ("download_chapters": one download, then cut_pieces).

_T19_OPEN_STATES = (TrackState.QUEUED.value, TrackState.DOWNLOADING.value)
_T19_CUT_AWAY = N_("Rozdział w całości wycięty przez SponsorBlock albo nie powstał.")


def _t19_sponsorblock_choice(spec: JobSpec, p: Preview) -> None:
    youtube = p.sources.get("youtube")  # type: ignore[call-overload]
    sb = youtube.get("sponsorblock") if isinstance(youtube, dict) else None
    if not isinstance(sb, dict) or not isinstance(sb.get("enabled"), bool):
        return
    if not sb["enabled"]:
        spec.sponsorblock = None
    elif not spec.sponsorblock:
        categories = [c for c in sb.get("categories") or [] if isinstance(c, str)]
        spec.sponsorblock = categories or list(settings.SPONSORBLOCK_CUT_CATEGORIES)


def _t19_pending_chapters(job_id: str, spec: JobSpec, p: Preview, video_id: str) -> list:
    """Chapters of one video that still need downloading in this job (not in the archive)."""
    rows = {r["track_key"]: r for r in JobManager._track_rows(job_id)}
    out: list[TrackMeta] = []
    for t in p.tracks:
        r = rows.get(t.key)
        if r is None or t.origin is not AudioOrigin.CHAPTER or t.video_id != video_id:
            continue
        stale = r["state"] in {s.value for s in _HAS_TMP_FILE} and not (
            r["tmp_path"] and _file_exists(r["tmp_path"])
        )
        if r["state"] not in _T19_OPEN_STATES and not stale:
            continue
        archived = db.query_one(
            "SELECT path FROM archive WHERE video_id = ? AND chapter_index = ? AND format = ?",
            (t.video_id, t.chapter_index if t.chapter_index is not None else -1, spec.format.value),
        )
        if archived is not None and _file_exists(archived["path"]):
            continue  # the loop in _prepare_tracks reuses it
        out.append(t)
    return out


async def _t19_download_chapters(
    mgr: JobManager, job_id: str, spec: JobSpec, p: Preview, tmp: Path, track: TrackMeta
) -> None:
    row = db.query_one(
        "SELECT state FROM job_tracks WHERE job_id = ? AND track_key = ?", (job_id, track.key)
    )
    if row is None or row["state"] not in _T19_OPEN_STATES:
        return  # already handled together with an earlier chapter of this video
    if mgr._interrupts.get(job_id) or mgr._brake_active():
        return
    batch = _t19_pending_chapters(job_id, spec, p, track.video_id)
    if track.key not in {t.key for t in batch}:
        batch.append(track)
    keys = [t.key for t in batch]
    for key in keys:
        db.execute(
            "UPDATE job_tracks SET state = ?, attempts = attempts + 1, error_code = NULL, "
            "error_message = NULL WHERE job_id = ? AND track_key = ?",
            (TrackState.DOWNLOADING.value, job_id, key),
        )
        mgr._percent.setdefault(job_id, {})[key] = 0.0
    mgr._publish_state(job_id)
    current = settings.get_settings()
    cookie = settings.cookie_file()
    payload = {
        "format": spec.format.value,
        "tmp_dir": str(tmp),
        "cookiefile": str(cookie) if cookie else None,
        "rate_limit_bps": current.get("rate_limit_bps"),
        "retries": int(current.get("retries") or 0),
        "sponsorblock": spec.sponsorblock,
        "ydl_extra": spec.ydl_extra,
        "track_key": batch[0].key,
        "video_id": track.video_id,
        "url": _download_url(track),
        "info_path": _info_path_for(p, track),
        "chapters": [
            {
                "track_key": t.key,
                "index": t.chapter_index,
                "title": t.title,
                "start_s": t.chapter_start_s,
                "end_s": t.chapter_end_s,
            }
            for t in batch
        ],
    }
    mgr._log(job_id, tr("Rozdziały ({n}): pobieranie {url}", n=len(batch), url=payload["url"]))
    result = await mgr._pool().run(
        "download_chapters",
        payload,
        job_id=job_id,
        on_event=lambda ev: mgr._on_worker_event(job_id, ev),
    )
    error = result.get("error") if isinstance(result, dict) else None
    if error is None and not (isinstance(result, dict) and isinstance(result.get("paths"), dict)):
        error = {"code": "worker_crashed", "message_pl": None, "detail": "no paths"}
    if error is not None:
        code = error.get("code") or "unknown"
        if mgr._interrupts.get(job_id) or code == "cancelled":
            fields: dict[str, Any] = {"state": TrackState.QUEUED.value}
        elif code in BRAKE_CODES:
            fields = {"state": TrackState.QUEUED.value}
            mgr._log(job_id, tr("Rozdziały: {code}, wracają do kolejki.", code=code))
            mgr._trigger_brake(code)
        else:
            message = error.get("message_pl") or error_message(code)
            fields = {
                "state": TrackState.ERROR.value,
                "error_code": code,
                "error_message": message,
            }
            detail = error.get("detail")
            mgr._log(
                job_id,
                tr("Rozdziały: błąd [{code}] {message}", code=code, message=message)
                + (f" ({detail})" if detail else ""),
            )
        for key in keys:
            mgr._set_track(job_id, key, **fields)
            mgr._percent.get(job_id, {}).pop(key, None)
        mgr._publish_state(job_id)
        return
    done: dict = result["paths"]
    for t in batch:
        raw = done.get(t.key)
        try:
            if not raw:
                raise paths.PathError(tr(_T19_CUT_AWAY))
            resolved = paths.ensure_allowed(str(raw))
            if not resolved.is_relative_to(tmp) or not resolved.is_file():
                raise paths.PathError(tr("Plik spoza folderu tymczasowego."), detail=str(raw))
        except paths.PathError as exc:
            mgr._set_track(
                job_id,
                t.key,
                state=TrackState.ERROR.value,
                error_code="unknown",
                error_message=tr(_T19_CUT_AWAY) if not raw else error_message("unknown"),
            )
            mgr._log(job_id, f"{t.title}: {exc.message_pl}")
        else:
            mgr._set_track(job_id, t.key, state=TrackState.DOWNLOADED.value, tmp_path=str(resolved))
            mgr._log(job_id, tr("{title}: wycięto z filmu.", title=t.title))
        mgr._percent.get(job_id, {}).pop(t.key, None)
    mgr._publish_state(job_id)


# == end T19 ==

__all__ = [
    "BRAKE_SECONDS",
    "LOG_RETENTION_DAYS",
    "METADATA_WAIT_S",
    "JobError",
    "JobManager",
    "get_manager",
    "redact",
    "current_preview",
    "set_manager",
]
