"""iTunes Search API — covers only (T18, priority P). Exactly 1 request per album.

API checked 2026-12-10 against https://performance-partners.apple.com/search-api and a live
response (no key needed, "approximately 20 calls per minute", limit in fetch.RATE_LIMITS):
- GET https://itunes.apple.com/search?term=<artist album>&media=music&entity=album&limit=N
  -> {"resultCount", "results": [{wrapperType "collection", collectionType "Album",
  artistName, collectionName, trackCount, artworkUrl60, artworkUrl100, ...}]}.
- artworkUrl100 ends with "/100x100bb.jpg". The size in the last path segment is not
  documented; checked live 2026-12-10: the image server returns the requested size but never
  more than the original (9999x9999bb gave 4000×4000 for one album and 1448×1448 for
  another, no upscaling), so ARTWORK_SIZE asks for "the largest there is".
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable
from typing import Any
from urllib.parse import urlsplit

from app import fetch

SEARCH_URL = "https://itunes.apple.com/search"
SEARCH_LIMIT = 10
MAX_RESULTS = 2
ARTWORK_SIZE = "9999x9999bb.jpg"
ARTWORK_HOST_SUFFIX = ".mzstatic.com"
_ARTWORK_SIZE_RE = re.compile(r"/\d+x\d+bb\.(?:jpg|png|webp)$")
_PAREN_RE = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
_NON_WORD_RE = re.compile(r"[^0-9a-z]+")
_VARIOUS = frozenset({"various artists", "various", "rozni wykonawcy"})


def search_params(artist: str, album: str) -> dict[str, Any]:
    return {
        "term": f"{artist} {album}".strip(),
        "media": "music",
        "entity": "album",
        "limit": SEARCH_LIMIT,
    }


# --------------------------------------------------------------------------- matching


def norm(text: str) -> str:
    """Lowercase ASCII words: no accents, no "(Remastered)" suffixes, & = and."""
    text = unicodedata.normalize("NFKD", _PAREN_RE.sub("", str(text or "")))
    text = "".join(ch for ch in text if not unicodedata.combining(ch)).lower()
    text = text.replace("&", " and ").replace("ł", "l")
    return " ".join(_NON_WORD_RE.sub(" ", text).split())


def _artist_ok(found: str, wanted: str) -> bool:
    if wanted in _VARIOUS:
        return True
    return bool(found and wanted) and (found == wanted or wanted in found or found in wanted)


def _album_score(found: str, wanted: str) -> int:
    if not found or not wanted:
        return 0
    if found == wanted:
        return 2
    if found.startswith(wanted) or wanted.startswith(found):
        return 1
    return 0


def pick_matches[T](
    items: Iterable[T],
    artist: str,
    album: str,
    *,
    get_artist: Callable[[T], str],
    get_album: Callable[[T], str],
    limit: int = MAX_RESULTS,
) -> list[T]:
    """Items of the same artist and album: exact titles first, then "Album (Deluxe)" etc."""
    want_artist, want_album = norm(artist), norm(album)
    scored: list[tuple[int, T]] = []
    for item in items:
        if not _artist_ok(norm(get_artist(item)), want_artist):
            continue
        score = _album_score(norm(get_album(item)), want_album)
        if score:
            scored.append((score, item))
    scored.sort(key=lambda si: -si[0])  # stable: the service's order among equals
    return [item for _score, item in scored[:limit]]


# --------------------------------------------------------------------------- parsing


def artwork_url(url: Any) -> str | None:
    """artworkUrl100 rewritten to the largest size; None for anything unexpected."""
    if not isinstance(url, str):
        return None
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or not host.endswith(ARTWORK_HOST_SUFFIX):
        return None
    if not _ARTWORK_SIZE_RE.search(parts.path):
        return None
    return _ARTWORK_SIZE_RE.sub("/" + ARTWORK_SIZE, url.split("?", 1)[0])


def parse_results(data: Any, artist: str, album: str) -> list[str]:
    """Cover URLs (largest size) of the matching albums, best match first."""
    results = data.get("results") if isinstance(data, dict) else None
    albums = [
        r
        for r in results or []
        if isinstance(r, dict) and r.get("wrapperType") == "collection" and r.get("artworkUrl100")
    ]
    matches = pick_matches(
        albums,
        artist,
        album,
        get_artist=lambda r: str(r.get("artistName") or ""),
        get_album=lambda r: str(r.get("collectionName") or ""),
    )
    urls: list[str] = []
    for r in matches:
        url = artwork_url(r.get("artworkUrl100"))
        if url and url not in urls:
            urls.append(url)
    return urls


async def cover_urls(artist: str, album: str) -> list[str]:
    """One search request (cached for a day by fetch.py). Raises fetch.FetchError."""
    if not norm(artist) and not norm(album):
        return []
    data = await fetch.get_json(SEARCH_URL, params=search_params(artist, album), kind="search")
    return parse_results(data, artist, album)
