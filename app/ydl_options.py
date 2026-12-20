"""Whitelist of yt-dlp options a preset may carry (one source for settings and worker).

No yt_dlp import: the server validates with it, the worker filters with it (S-11).
Option names and types checked in the yt-dlp source: yt_dlp/YoutubeDL.py (class
docstring, incl. the downloader option list); yt-dlp 2026.12.06, 2026-12-08.
"""

from __future__ import annotations

INT_OPTIONS: dict[str, tuple[int, int]] = {
    "ratelimit": (1024, 10**10),  # bytes/s
    "throttledratelimit": (1024, 10**10),  # bytes/s
    "retries": (0, 100),
    "fragment_retries": (0, 100),
    "extractor_retries": (0, 100),
    "file_access_retries": (0, 100),
}
NUMBER_OPTIONS: dict[str, tuple[float, float]] = {
    "sleep_interval": (0, 3600),
    "max_sleep_interval": (0, 3600),
    "sleep_interval_requests": (0, 3600),
    "socket_timeout": (1, 600),
}
EXTRACTOR_ARGS = "extractor_args"

ALLOWED_KEYS: frozenset[str] = frozenset({*INT_OPTIONS, *NUMBER_OPTIONS, EXTRACTOR_ARGS})
