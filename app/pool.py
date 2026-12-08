"""Worker process pool and the persistent helper process (T04).

Contract (ZADANIA.md 4.2). The server process never imports yt_dlp; all yt-dlp
work runs in spawned processes started via app.worker.entry.

Task kinds (`run(kind, ...)`) and their payload/result shapes:

- "extract_flat":  {"url": str, "cookiefile": str|None}
                   -> {"info": dict}                      (yt-dlp flat info, sanitized)
- "extract_full":  {"url": str, "cookiefile": str|None, "cache_dir": str}
                   -> {"info": dict, "info_path": str, "fetched_at": float}
- "download_track": {"track_key": str, "video_id": str, "url": str, "format": "opus|m4a|mp3",
                     "tmp_dir": str, "info_path": str|None, "cookiefile": str|None,
                     "rate_limit_bps": int|None, "retries": int,
                     "sponsorblock": list[str]|None, "ydl_extra": dict}
                   -> {"path": str, "reencoded": bool, "duration_s": float|None,
                       "acodec": str|None}
- "download_chapters": like download_track plus
                     {"chapters": [{"track_key", "index", "title", "start_s", "end_s"}]}
                   -> {"paths": {track_key: str}, "reencoded": bool}
- "channel_list":  {"url": str} -> {"items": [dict]}

Worker events passed to `on_event` (dicts):
    {"type": "progress", "track_key", "stage", "percent", "speed_bps", "eta_s", "message"}
    {"type": "log", "message": str}

Errors come back as a result dict {"error": {"code", "message_pl", "detail"}}
(models.error_dict); `run` never raises for worker-side errors.

Helper functions (`helper(fn, payload)`), payload/result are JSON-compatible
(dataclasses via models.to_dict / from_dict):
- "naming.build_paths":   keyword args of naming.build_paths (layout, release, tracks,
                          template, ext, playlist_name, folder_override,
                          existing: list[str], collision_policy)
                          -> {"paths": {key: PathResult dict}}
- "naming.preview_template": {"template": str} -> {"examples": [str]}
- "naming.sanitize_component": {"text": str} -> {"text": str}
"""

from __future__ import annotations

from collections.abc import Callable


class WorkerPool:
    def __init__(self, *, max_workers: int = 4) -> None:
        self.max_workers = max_workers

    async def start(self) -> None:
        """Start the helper process."""
        raise NotImplementedError

    async def stop(self) -> None:
        """Cancel running tasks and stop all processes."""
        raise NotImplementedError

    async def run(
        self,
        kind: str,
        payload: dict,
        *,
        job_id: str,
        on_event: Callable[[dict], None],
    ) -> dict:
        """Run a worker task in its own process group and return its result dict."""
        raise NotImplementedError

    async def cancel(self, job_id: str) -> None:
        """Kill every process group of the job (SIGTERM, then SIGKILL after 3 s)."""
        raise NotImplementedError

    async def helper(self, fn: str, payload: dict) -> dict:
        """Call a function in the persistent helper process."""
        raise NotImplementedError

    async def recycle(self) -> None:
        """After a yt-dlp update: new tasks and the helper use the new version."""
        raise NotImplementedError

    async def versions(self) -> dict:
        """{"yt_dlp": str, "yt_dlp_ejs": str|None, "source": "pylib"|"base"}"""
        raise NotImplementedError


_pool: WorkerPool | None = None


def get_pool() -> WorkerPool:
    global _pool
    if _pool is None:
        _pool = WorkerPool()
    return _pool


def set_pool(pool: WorkerPool | None) -> None:
    """For tests: replace the process-wide pool (e.g. with a fake)."""
    global _pool
    _pool = pool


async def startup() -> None:
    """Called by main.py at app start. Must not fail the app (logs errors)."""
    # == T04: start pool ==


async def shutdown() -> None:
    """Called by main.py at app stop."""
    # == T04: stop pool ==
