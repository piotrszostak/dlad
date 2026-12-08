"""Worker process entry point (T04). Runs only in spawned processes.

Chooses the yt-dlp version (pylib/<version> or base, newer wins; on import
error falls back to base and logs a warning), disables plugin dirs, then
dispatches the task to app.worker.extract / app.worker.download, or a helper
function to app.naming.

Worker task functions have the signature:
    def task(payload: dict, emit: Callable[[dict], None]) -> dict
"""

from __future__ import annotations

from collections.abc import Callable

# kind -> "module:function"
TASKS: dict[str, str] = {
    "extract_flat": "app.worker.extract:extract_flat",
    "extract_full": "app.worker.extract:extract_full",
    "download_track": "app.worker.download:download_track",
    "download_chapters": "app.worker.download:download_chapters",
    "channel_list": "app.worker.extract:channel_list",
}


def select_ytdlp(pylib_dir: str | None) -> dict:
    """Put the chosen yt-dlp pair on sys.path. Returns {"yt_dlp", "yt_dlp_ejs", "source", "warning"}."""
    raise NotImplementedError


def run_task(kind: str, payload: dict, emit: Callable[[dict], None]) -> dict:
    """Dispatch a task kind to its function; exceptions become models.error_dict."""
    raise NotImplementedError


def run_helper(fn: str, payload: dict) -> dict:
    """Dispatch a helper function (naming.*), converting dicts to dataclasses and back."""
    raise NotImplementedError
