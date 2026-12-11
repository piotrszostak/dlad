"""yt-dlp extraction (T09; chapters/channels hooks for T19). Worker processes only.

Options checked on 2026-12-09 in the yt-dlp 2026.12.06 source (.venv),
YoutubeDL.py class docstring: `extract_flat` ("in_playlist": entries of a
playlist are not resolved), `skip_download`, `noplaylist`; `sanitize_info`
(static method, the same JSON that --dump-json / --load-info-json use).
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import time
from collections.abc import Callable

from app import paths
from app.worker.download import YtdlpLogger, base_opts, ytdlp_errors

INFO_SUBDIR = "ytdlp-info"


def _extract(payload: dict, emit: Callable[[dict], None], extra: dict) -> dict:
    import yt_dlp  # worker process only

    logger = YtdlpLogger(emit)
    with ytdlp_errors(logger):
        opts = {**base_opts(payload), "skip_download": True, "logger": logger, **extra}
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(str(payload["url"]), download=False)
            if not isinstance(info, dict):
                raise ValueError("yt-dlp returned no info")
            return ydl.sanitize_info(info)


def extract_flat(payload: dict, emit: Callable[[dict], None]) -> dict:
    info = _extract(payload, emit, {"extract_flat": "in_playlist"})
    return {"info": info}


def _info_filename(info: dict) -> str:
    key = f"{info.get('extractor_key') or 'info'}-{info.get('id') or 'unknown'}"
    return re.sub(r"[^A-Za-z0-9_-]+", "_", key)[:120] + ".info.json"


def extract_full(payload: dict, emit: Callable[[dict], None]) -> dict:
    """Full extraction of one video; the sanitized info JSON is cached for download_track."""
    fetched_at = time.time()
    info = _extract(payload, emit, {"noplaylist": True})
    with ytdlp_errors():
        cache_dir = paths.ensure_allowed(payload["cache_dir"]) / INFO_SUBDIR
        cache_dir.mkdir(parents=True, exist_ok=True)
        target = cache_dir / _info_filename(info)
        fd, tmp_name = tempfile.mkstemp(dir=cache_dir, prefix=".info-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(info, fh, ensure_ascii=False)
            os.replace(tmp_name, target)
        except BaseException:
            paths.safe_unlink(tmp_name)
            raise
    return {"info": info, "info_path": str(target), "fetched_at": fetched_at}


# == T19: channels ==
# The "Releases" tab of a channel (albums, EPs and singles as OLAK5uy_ playlists), flat.
# Checked on 2026-12-10 in yt-dlp 2026.12.06: extractor/youtube/_tab.py lists
# https://www.youtube.com/@<handle>/releases as a supported tab; YoutubeDL.py `playlistend`
# limits the entries; flat entries carry id, title, url (playlist) and thumbnails.
CHANNEL_MAX_ITEMS = 200
_CHANNEL_URL_RE = re.compile(
    r"^https://www\.youtube\.com/(?:channel/UC[A-Za-z0-9_-]{22}|@[\w.·-]{1,100}|(?:c|user)/[\w.-]{1,100})/releases$"
)


def channel_list(payload: dict, emit: Callable[[dict], None]) -> dict:
    url = str(payload.get("url") or "")
    if not _CHANNEL_URL_RE.match(url):
        raise ValueError("not a channel releases URL")
    info = _extract(
        payload, emit, {"extract_flat": "in_playlist", "playlistend": CHANNEL_MAX_ITEMS}
    )
    items: list[dict] = []
    for entry in info.get("entries") or []:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        thumbs = [t for t in entry.get("thumbnails") or [] if isinstance(t, dict) and t.get("url")]
        items.append(
            {
                "id": str(entry["id"]),
                "title": str(entry.get("title") or ""),
                "thumbnail": str(thumbs[-1]["url"]) if thumbs else None,
            }
        )
    return {
        "items": items,
        "channel_id": info.get("channel_id") or info.get("uploader_id"),
        "channel": info.get("channel") or info.get("uploader") or info.get("title"),
    }
