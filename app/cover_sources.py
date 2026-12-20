"""Cover search in several sources (T18, priority P).

Sources (all without an API key, every request through fetch.py):
- Cover Art Archive, only by the MusicBrainz release id of the match (no MusicBrainz request).
  API checked 2026-12-10 at https://musicbrainz.org/doc/Cover_Art_Archive/API:
  GET https://coverartarchive.org/release/{mbid} -> 307 to archive.org index.json
  {"images": [{front, types, image, thumbnails {"250", "500", "1200", small, large}}]},
  404 when the release has no cover art. We take the front image: the original first, the
  1200 px thumbnail when the original cannot be used (too big, broken).
- iTunes: app/metadata/itunes.py (exactly 1 request per album, largest size).
- Deezer: the same album search request as app/metadata/deezer.py (shared HTTP cache, so no
  extra request in a preview), "cover_xl" (1000×1000). Deezer's CDN also serves larger sizes
  by changing the path (checked 2026-12-10: 1900x1900 works, 3000x3000 gives 403), but it
  rescales to any requested size, so the resolution would not say anything about the original.
- YouTube / YouTube Music covers come from the preview (app/preview.py), not from a search.

Every image is registered by covers.register_remote (cache, WebP thumbnail, app URLs only).
"""

from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit, urlunsplit

from app import covers, fetch
from app import settings as settings_mod
from app.metadata import deezer, itunes
from app.models import CoverCandidate, Source

log = logging.getLogger("dlad.cover_sources")

MIN_PX = 600
CAA_URL = "https://coverartarchive.org/release/{mbid}"
CAA_HOSTS = ("coverartarchive.org", "archive.org")
DEEZER_HOSTS = ("dzcdn.net", "deezer.com")
SEARCHABLE = ("coverartarchive", "itunes", "deezer")  # "youtube" comes from the preview
# Setting value (settings.COVER_SOURCES) -> candidate sources it covers.
SOURCE_KEYS: dict[Source, str] = {
    Source.COVERARTARCHIVE: "coverartarchive",
    Source.MUSICBRAINZ: "coverartarchive",
    Source.ITUNES: "itunes",
    Source.DEEZER: "deezer",
    Source.YTMUSIC: "youtube",
    Source.YOUTUBE: "youtube",
}
_MBID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\Z")

# One found cover: alternative URLs of the same image, the first that registers wins.
Alternatives = list[str]


def source_order() -> list[str]:
    """Cover source order from the settings (default: CAA, iTunes, Deezer, YouTube)."""
    try:
        order = settings_mod.get_settings().get("cover_sources_order")
    except Exception:  # broken settings must not break the covers
        log.exception("Reading cover_sources_order failed")
        order = None
    if not isinstance(order, list) or not order:
        order = list(settings_mod.DEFAULT_SETTINGS["cover_sources_order"])
    return [str(x) for x in order]


def _https_on(url: Any, hosts: Iterable[str]) -> str | None:
    """https URL on one of the hosts (http upgraded); None for anything else."""
    if not isinstance(url, str):
        return None
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme not in ("http", "https") or not any(
        host == h or host.endswith("." + h) for h in hosts
    ):
        return None
    return urlunsplit(("https", parts.netloc, parts.path, parts.query, ""))


# --------------------------------------------------------------------------- sources


def parse_caa(data: Any) -> list[Alternatives]:
    images = data.get("images") if isinstance(data, dict) else None
    out: list[Alternatives] = []
    for image in images or []:
        if not isinstance(image, dict) or not image.get("front"):
            continue
        thumbs = image.get("thumbnails") if isinstance(image.get("thumbnails"), dict) else {}
        urls = [_https_on(image.get("image"), CAA_HOSTS), _https_on(thumbs.get("1200"), CAA_HOSTS)]
        alternatives = [u for u in urls if u]
        if alternatives:
            out.append(alternatives)
        break  # one front cover per release
    return out


async def _caa(mb_release_id: str) -> list[Alternatives]:
    if not _MBID_RE.match(mb_release_id):
        return []
    try:
        data = await fetch.get_json(CAA_URL.format(mbid=mb_release_id), kind="metadata")
    except fetch.FetchError as exc:
        if exc.status == 404:  # no cover art for this release
            return []
        raise
    return parse_caa(data)


async def _itunes(artist: str, album: str) -> list[Alternatives]:
    return [[url] for url in await itunes.cover_urls(artist, album)]


def parse_deezer(data: Any, artist: str, album: str) -> list[Alternatives]:
    items = [
        i
        for i in (data.get("data") if isinstance(data, dict) else None) or []
        if isinstance(i, dict)
    ]
    matches = itunes.pick_matches(
        items,
        artist,
        album,
        get_artist=lambda i: str((i.get("artist") or {}).get("name") or ""),
        get_album=lambda i: str(i.get("title") or ""),
        limit=1,
    )
    urls = [_https_on(i.get("cover_xl"), DEEZER_HOSTS) for i in matches]
    return [[u] for u in urls if u]


async def _deezer(artist: str, album: str) -> list[Alternatives]:
    data = await fetch.get_json(
        deezer.SEARCH_URL, params=deezer.search_params(artist, album), kind="search"
    )
    return parse_deezer(data, artist, album)


async def _register_first(alternatives: Alternatives, source: Source) -> CoverCandidate | None:
    for url in alternatives:
        try:
            return await covers.register_remote(url, source)
        except Exception as exc:  # next alternative; a missing cover is not an error
            log.warning("Cover from %s failed: %s", urlsplit(url).hostname, exc)
    return None


# --------------------------------------------------------------------------- public API


async def search(
    artist: str,
    album: str,
    *,
    mb_release_id: str | None = None,
    order: list[str] | None = None,
    sources: Iterable[str] | None = None,
) -> list[CoverCandidate]:
    """Covers of one album from the searchable sources, registered, in source order.

    `sources` limits the searched sources (setting names); a source that fails is skipped.
    Cover Art Archive is only asked when the MusicBrainz release id is known.
    """
    order = order or source_order()
    wanted = [s for s in (sources if sources is not None else SEARCHABLE) if s in SEARCHABLE]
    jobs: dict[Source, Any] = {}
    if "coverartarchive" in wanted and mb_release_id:
        jobs[Source.COVERARTARCHIVE] = _caa(mb_release_id)
    if "itunes" in wanted and (artist or album):
        jobs[Source.ITUNES] = _itunes(artist, album)
    if "deezer" in wanted and (artist or album):
        jobs[Source.DEEZER] = _deezer(artist, album)
    results = await asyncio.gather(*jobs.values(), return_exceptions=True)
    pending: list[tuple[Source, Alternatives]] = []
    for source, result in zip(jobs, results, strict=True):
        if isinstance(result, BaseException):
            log.warning("Cover search in %s failed: %s", source, result)
            continue
        pending += [(source, alternatives) for alternatives in result]
    found = await asyncio.gather(*(_register_first(alt, src) for src, alt in pending))
    out: list[CoverCandidate] = []
    for cand in found:
        if cand is not None and all(c.id != cand.id for c in out):
            out.append(cand)
    return sort_candidates(out, order)


def _rank(cand: CoverCandidate, order: list[str]) -> int:
    key = SOURCE_KEYS.get(cand.source)
    return order.index(key) if key in order else len(order)


def _side(cand: CoverCandidate) -> int:
    """The shorter side decides: a 16:9 thumbnail is cropped to a square."""
    return min(cand.width, cand.height)


def sort_candidates(candidates: list[CoverCandidate], order: list[str]) -> list[CoverCandidate]:
    """Source order, then square, then larger (stable for equals)."""
    return sorted(
        candidates,
        key=lambda c: (_rank(c, order), c.width != c.height, -_side(c)),
    )


def default_choice(candidates: list[CoverCandidate], order: list[str]) -> str | None:
    """First cover of at least 600×600 in the source order; else the largest one."""
    if not candidates:
        return None
    big = [c for c in candidates if _side(c) >= MIN_PX]
    if big:
        return sort_candidates(big, order)[0].id
    return max(candidates, key=lambda c: (_side(c), -_rank(c, order))).id
