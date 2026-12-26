"""Albums and singles of an artist channel (T19, priority P).

An artist channel ("UC..." id) is read with ytmusicapi `get_artist` (sections "albums" and
"singles"; the full list via `get_artist_albums` when the section has "params"). Checked on
2026-12-10 in ytmusicapi 1.12.4 (mixins/browsing.py docstrings of get_artist and
get_artist_albums: results with title, year, browseId MPREb_..., thumbnails).
Handles (@name, c/, user/) and channels that YouTube Music does not know as an artist go
through the worker ("channel_list": the channel's "Releases" tab via yt-dlp).

Every item becomes a tile: {"id", "kind": "album"|"single"|"release", "title", "year",
"url" (pasted as its own preview), "cover": thumbnail URL of the app server or None}.
Thumbnails reach the browser only through covers.register_remote (CLAUDE.md, ReleaseMeta).
"""

from __future__ import annotations

import asyncio
import json
import logging
import re
import threading
import uuid
from typing import Any

from app import covers, fetch, links, pool, settings
from app.i18n import N_, tr
from app.models import LinkKind, Source

log = logging.getLogger("dlad.channels")

MAX_ITEMS = 120
COVER_PARALLEL = 6
THUMB_MIN_PX = 200
_THUMB_HOST_RE = re.compile(
    r"^(?:lh\d\.googleusercontent\.com|yt\d\.googleusercontent\.com|yt\d\.ggpht\.com|"
    r"i\d?\.ytimg\.com)$"
)


ERR_NOT_FOUND = N_("Nie znaleziono kanału. Sprawdź link.")


class ChannelError(Exception):
    """The channel could not be listed; `message_pl` goes to the UI."""

    def __init__(self, message_pl: str, *, status: int = 502, code: str | None = None) -> None:
        super().__init__(message_pl)
        self.message_pl = message_pl
        self.status = status
        self.code = code


# ------------------------------------------------------------------ ytmusicapi client

_client: Any = None
_client_lock = threading.Lock()


def set_client(client: Any) -> None:
    """Replace the ytmusicapi client (tests use a fake reading fixtures); None = default."""
    global _client
    with _client_lock:
        _client = client


def _get_client() -> Any:
    global _client
    with _client_lock:
        if _client is None:
            from ytmusicapi import YTMusic

            _client = YTMusic(language="en")
        return _client


def _call_sync(method: str, *args: Any) -> Any:
    key = fetch.cache_key("YTMUSIC", f"ytmusicapi:{method}", {"args": json.dumps(args)})
    cached = fetch.cache_get_json(key)
    if cached is not None:
        return cached
    value = getattr(_get_client(), method)(*args)
    fetch.cache_put_json(key, "search", f"ytmusicapi:{method}", value)
    return value


async def _call(method: str, *args: Any) -> Any:
    return await asyncio.to_thread(_call_sync, method, *args)


# ------------------------------------------------------------------ parsing


def _year(value: Any) -> int | None:
    text = str(value or "").strip()
    return int(text) if re.fullmatch(r"\d{4}", text) else None


def thumb_url(thumbnails: Any) -> str | None:
    """Smallest thumbnail of at least THUMB_MIN_PX (else the largest), trusted hosts only."""
    thumbs = [
        t
        for t in thumbnails or []
        if isinstance(t, dict)
        and isinstance(t.get("url"), str)
        and t["url"].startswith("https://")
        and _THUMB_HOST_RE.match(t["url"].split("/", 3)[2].split(":")[0])
    ]
    if not thumbs:
        return None
    size = lambda t: int(t.get("width") or 0)  # noqa: E731
    big = [t for t in thumbs if size(t) >= THUMB_MIN_PX]
    best = min(big, key=size) if big else max(thumbs, key=size)
    return str(best["url"])


def items_from_artist(data: dict, full: dict[str, list] | None = None) -> list[dict]:
    """Tiles from get_artist (and get_artist_albums lists per section, when fetched)."""
    out: list[dict] = []
    seen: set[str] = set()
    for section, kind in (("albums", "album"), ("singles", "single")):
        sec = data.get(section) if isinstance(data.get(section), dict) else {}
        results = (full or {}).get(section) or sec.get("results") or []
        for r in results:
            browse_id = r.get("browseId") if isinstance(r, dict) else None
            if not isinstance(browse_id, str) or browse_id in seen:
                continue
            try:
                link = links.classify(f"https://music.youtube.com/browse/{browse_id}")
            except links.LinkError:
                continue
            if link.kind is not LinkKind.YTM_ALBUM:
                continue
            seen.add(browse_id)
            out.append(
                {
                    "id": browse_id,
                    "kind": kind,
                    "title": str(r.get("title") or ""),
                    "year": _year(r.get("year")),
                    "url": link.url,
                    "thumb": thumb_url(r.get("thumbnails")),
                }
            )
    return out


def items_from_releases(entries: list) -> list[dict]:
    """Tiles from the worker's "Releases" tab (no album/single split, no year)."""
    out: list[dict] = []
    for e in entries:
        list_id = e.get("id") if isinstance(e, dict) else None
        if not isinstance(list_id, str):
            continue
        try:
            link = links.classify(f"https://music.youtube.com/playlist?list={list_id}")
        except links.LinkError:
            continue
        if link.kind is not LinkKind.YTM_ALBUM:
            continue
        thumb = e.get("thumbnail")
        out.append(
            {
                "id": list_id,
                "kind": "release",
                "title": str(e.get("title") or ""),
                "year": None,
                "url": link.url,
                "thumb": thumb_url([{"url": thumb, "width": THUMB_MIN_PX}]) if thumb else None,
            }
        )
    return out


def releases_url(link: links.ParsedLink) -> str:
    """The channel's "Releases" tab on www.youtube.com (the worker accepts only this shape)."""
    cid = link.channel_id or ""
    path = f"channel/{cid}" if cid.startswith("UC") else cid
    return f"https://www.youtube.com/{path}/releases"


# ------------------------------------------------------------------ sources


async def _from_ytmusic(channel_id: str) -> tuple[str | None, list[dict]]:
    try:
        data = await _call("get_artist", channel_id)
    except Exception as exc:  # not an artist, or YouTube Music failed
        log.info("get_artist %s failed: %s", channel_id, exc)
        return None, []
    if not isinstance(data, dict):
        return None, []
    full: dict[str, list] = {}
    for section in ("albums", "singles"):
        sec = data.get(section)
        if isinstance(sec, dict) and sec.get("params") and sec.get("browseId"):
            try:
                more = await _call("get_artist_albums", sec["browseId"], sec["params"])
            except Exception as exc:
                log.info("get_artist_albums %s failed: %s", section, exc)
                continue
            if isinstance(more, list) and more:
                full[section] = more
    name = data.get("name")
    return (str(name) if name else None), items_from_artist(data, full)


async def _from_worker(link: links.ParsedLink) -> dict:
    cookie = settings.cookie_file()
    result = await pool.get_pool().run(
        "channel_list",
        {"url": releases_url(link), "cookiefile": str(cookie) if cookie else None},
        job_id=f"channel-{uuid.uuid4().hex}",
        on_event=lambda _event: None,
    )
    if "error" in result:
        error = result.get("error") or {}
        if error.get("code") == "unavailable":  # the worker's message speaks of a video
            raise ChannelError(tr(ERR_NOT_FOUND), status=404, code="not_found")
        raise ChannelError(str(error.get("message_pl") or tr("Nie udało się odczytać kanału.")))
    return result


async def _with_covers(items: list[dict]) -> list[dict]:
    sem = asyncio.Semaphore(COVER_PARALLEL)

    async def one(item: dict) -> dict:
        url = item.pop("thumb", None)
        item["cover"] = None
        if url:
            async with sem:
                try:
                    item["cover"] = (await covers.register_remote(url, Source.YTMUSIC)).thumb_url
                except Exception as exc:  # a tile without a cover is fine
                    log.info("Channel cover failed: %s", exc)
        return item

    return list(await asyncio.gather(*(one(i) for i in items)))


async def channel_overview(url: str) -> dict:
    """{"name": str|None, "items": [tile]} for a channel link. Raises ChannelError."""
    try:
        link = links.classify(url)
    except links.LinkError as exc:
        raise ChannelError(exc.message_pl, status=400) from None
    if link.kind is not LinkKind.CHANNEL:
        raise ChannelError(tr("To nie jest link do kanału."), status=400)
    channel_id = link.channel_id if (link.channel_id or "").startswith("UC") else None
    worker: dict | None = None
    if channel_id is None:
        worker = await _from_worker(link)
        found = worker.get("channel_id")
        channel_id = found if isinstance(found, str) and found.startswith("UC") else None
    name: str | None = None
    items: list[dict] = []
    if channel_id is not None:
        name, items = await _from_ytmusic(channel_id)
    if not items:
        if worker is None:
            worker = await _from_worker(link)
        items = items_from_releases(worker.get("items") or [])
        name = name or (str(worker["channel"]) if worker.get("channel") else None)
    if not items:
        raise ChannelError(tr("Na tym kanale nie znaleziono albumów ani singli."), status=404)
    return {"name": name, "items": await _with_covers(items[:MAX_ITEMS])}


async def channel_items(url: str) -> list[dict]:
    return (await channel_overview(url))["items"]
