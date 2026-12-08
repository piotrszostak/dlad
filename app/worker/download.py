"""yt-dlp download options and running (T09; SponsorBlock/chapters for T19). Worker only."""

from __future__ import annotations

from collections.abc import Callable

# Format selectors (PROMPT.md -> Format)
FORMAT_SELECTORS: dict[str, str] = {
    "opus": "bestaudio[acodec=opus]/bestaudio",
    "m4a": "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio",
    "mp3": "bestaudio",
}


def build_ydl_opts(payload: dict) -> dict:
    """yt-dlp options dict for download_track (no network)."""
    raise NotImplementedError


def classify_error(message: str) -> str:
    """Map a yt-dlp error message to an error code from models.ERROR_CODES."""
    raise NotImplementedError


def download_track(payload: dict, emit: Callable[[dict], None]) -> dict:
    raise NotImplementedError


# == T19: chapters ==
def download_chapters(payload: dict, emit: Callable[[dict], None]) -> dict:
    raise NotImplementedError
