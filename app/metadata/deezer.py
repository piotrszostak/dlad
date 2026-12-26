"""Deezer public API (T11): year, discs, cover_xl. 2–3 requests per album.

API checked 2026-12-09 against live responses and https://developers.deezer.com/api
(no key needed):
- GET https://api.deezer.com/search/album?q=artist:"…" album:"…"&limit=N
  (the artist filter misses some artists: artist:"Eminem" gives 0 results, checked
  2026-12-10; then one plain search q=<artist> <album> follows),
  -> {"data": [{id, title, nb_tracks, record_type, cover_xl, artist{id, name}}], "total"}
  (no release_date in search results),
- GET https://api.deezer.com/album/{id}
  -> {id, title, release_date "YYYY-MM-DD", nb_tracks, cover_xl, artist{id, name},
  contributors[{name, role}], tracks{data}}; the embedded track list has no disk_number
  nor track_position and is cut at 25 entries, so it is not used,
- GET https://api.deezer.com/album/{id}/tracks?limit=500
  -> {"data": [{id, title, duration (s), track_position, disk_number, artist{name}}], "total"}.
Errors come as HTTP 200 with {"error": {"type", "message", "code"}}; code 800 = no data.
"Various Artists" is artist id 5080 and its name is localised (e.g. "Różni wykonawcy").
Never query single tracks: search (+ plain search) + album + track list = 4 requests at most.
"""

from __future__ import annotations

import asyncio
import re
import sqlite3
import unicodedata
from typing import Any

from app import cover_hosts, db, fetch
from app.i18n import N_, plural, tr
from app.models import ReleaseCandidate, ReleaseMeta, Source, TrackMeta

API = "https://api.deezer.com"
SEARCH_URL = f"{API}/search/album"
SEARCH_LIMIT = 10
TRACKS_PARAMS = {"limit": 500}
VARIOUS_ARTISTS_ID = 5080
VARIOUS_ARTISTS = "Various Artists"
_VARIOUS_NAMES = frozenset(
    {
        "various artists",
        "various",
        "różni wykonawcy",
        "verschiedene interpreten",
        "artistes divers",
        "varios artistas",
        "artisti vari",
        "vários artistas",
    }
)
_NO_DATA_CODE = 800
_PAREN_RE = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]")
# Separators between credited artists; the text before the first one is the main artist.
_CREDIT_SPLIT_RE = re.compile(
    r"\s+(?:feat\.?|ft\.?|featuring|with|x|and|i|&)\s+|\s*[,;/&]\s*", re.IGNORECASE
)


class DeezerError(fetch.FetchError):
    """Deezer answered with an error object (`code` from Deezer, 800 = not found)."""

    def __init__(self, message_pl: str, *, code: int | None, detail: str | None = None) -> None:
        super().__init__(message_pl, status=404 if code == _NO_DATA_CODE else None, detail=detail)
        self.code = code


# --------------------------------------------------------------------------- requests


def search_params(artist: str, album: str) -> dict[str, Any]:
    def quoted(value: str) -> str:
        return '"' + value.replace('"', " ").strip() + '"'

    return {"q": f"artist:{quoted(artist)} album:{quoted(album)}", "limit": SEARCH_LIMIT}


def plain_search_params(artist: str, album: str) -> dict[str, Any]:
    """Fallback query without field filters (see the module docstring)."""
    return {"q": f"{artist} {album}".replace('"', " ").strip(), "limit": SEARCH_LIMIT}


def album_url(album_id: str) -> str:
    return f"{API}/album/{_check_id(album_id)}"


def tracks_url(album_id: str) -> str:
    return f"{API}/album/{_check_id(album_id)}/tracks"


def _check_id(album_id: str) -> str:
    album_id = str(album_id).strip()
    if not album_id.isdigit():
        raise DeezerError(tr("Nieprawidłowy identyfikator albumu w Deezerze."), code=None)
    return album_id


def _forget_cached(url: str, params: dict[str, Any] | None) -> None:
    """An error answer must not stay in the HTTP cache (e.g. a quota error for 30 days)."""
    try:
        db.execute("DELETE FROM http_cache WHERE key = ?", (fetch.cache_key("GET", url, params),))
    except sqlite3.Error:
        pass


async def _get(url: str, params: dict[str, Any] | None, kind: fetch.CacheKind) -> dict:
    data = await fetch.get_json(url, params=params, kind=kind)
    if not isinstance(data, dict):
        raise DeezerError(tr("Deezer zwrócił nieczytelną odpowiedź."), code=None)
    error = data.get("error")
    if error:
        await asyncio.to_thread(_forget_cached, url, params)
        code = error.get("code") if isinstance(error, dict) else None
        message = str(error.get("message", "")) if isinstance(error, dict) else str(error)
        if code == _NO_DATA_CODE:
            raise DeezerError(tr("Deezer nie ma tego albumu."), code=code, detail=message)
        raise DeezerError(tr("Deezer odpowiedział błędem."), code=code, detail=message)
    return data


# --------------------------------------------------------------------------- parsing


def _norm(text: str) -> str:
    text = unicodedata.normalize("NFKC", text).casefold()
    return "".join(ch for ch in text if ch.isalnum())


def _norm_base(text: str) -> str:
    """Normalised title without bracketed parts like "(Remastered)" or "[Deluxe]"."""
    return _norm(_PAREN_RE.sub("", text)) or _norm(text)


def _is_various(name: str, artist_id: Any = None) -> bool:
    return artist_id == VARIOUS_ARTISTS_ID or name.strip().casefold() in _VARIOUS_NAMES


def _album_artist(data: dict) -> tuple[str, bool]:
    """(album artist, compilation). First main artist; Various Artists -> compilation."""
    artist = data.get("artist") or {}
    name = str(artist.get("name") or "").strip()
    if _is_various(name, artist.get("id")):
        return VARIOUS_ARTISTS, True
    if not name:
        for contributor in data.get("contributors") or []:
            if contributor.get("role", "Main") == "Main" and contributor.get("name"):
                name = str(contributor["name"]).strip()
                break
    return name, False


def _year(release_date: Any) -> int | None:
    match = re.match(r"^(\d{4})", str(release_date or ""))
    if not match:
        return None
    year = int(match.group(1))
    return year if year > 0 else None


def plural_tracks(n: int) -> str:
    return plural(n, "utwór", "utwory", "utworów")


def count_difference(delta: int) -> str:
    """ "2 utwory więcej" / "1 utwór mniej" (delta != 0)."""
    text = N_("{n} {tracks} więcej") if delta > 0 else N_("{n} {tracks} mniej")
    return tr(text, n=abs(delta), tracks=plural_tracks(abs(delta)))


def _differences(
    *,
    album: str,
    album_artist: str,
    total_tracks: int,
    want_artist: str | None,
    want_album: str | None,
    want_tracks: int | None,
) -> list[str]:
    diffs: list[str] = []
    if want_album and _norm(album) != _norm(want_album):
        diffs.append(tr("inny tytuł albumu: „{album}”", album=album))
    if want_artist and not _same_artist(album_artist, want_artist):
        diffs.append(tr("inny wykonawca albumu: „{artist}”", artist=album_artist))
    if want_tracks is not None and total_tracks != want_tracks:
        delta = total_tracks - want_tracks
        diffs.append(count_difference(delta))
    return diffs


def _same_artist(a: str, b: str) -> bool:
    """Same album artist, or the same first credited artist ("X feat. Y", "X & Y", "X, Y")."""
    if _is_various(a) and _is_various(b):
        return True
    if _norm(a) == _norm(b):
        return True
    first_a, first_b = _first_artist(a), _first_artist(b)
    return bool(first_a) and first_a == first_b


def _first_artist(name: str) -> str:
    return _norm(_CREDIT_SPLIT_RE.split(name, maxsplit=1)[0])


def parse_search(
    data: dict, artist: str | None = None, album: str | None = None
) -> list[ReleaseCandidate]:
    """Search results as candidates (year and disc count are unknown there: None / 1)."""
    out: list[ReleaseCandidate] = []
    for item in data.get("data") or []:
        if not isinstance(item, dict) or item.get("id") is None:
            continue
        album_artist, _compilation = _album_artist(item)
        title = str(item.get("title") or "")
        total = int(item.get("nb_tracks") or 0)
        out.append(
            ReleaseCandidate(
                source=Source.DEEZER,
                ref=str(item["id"]),
                album=title,
                album_artist=album_artist,
                release_year=_year(item.get("release_date")),
                total_tracks=total,
                total_discs=1,
                differences=_differences(
                    album=title,
                    album_artist=album_artist,
                    total_tracks=total,
                    want_artist=artist,
                    want_album=album,
                    want_tracks=None,
                ),
            )
        )
    return out


def parse_album(album: dict, tracks: dict) -> ReleaseMeta:
    """`/album/{id}` + `/album/{id}/tracks` -> ReleaseMeta.

    Deezer tracks have no YouTube video: key is "deezer:<track id>" and video_id is "".
    """
    album_artist, compilation = _album_artist(album)
    raw_tracks = [t for t in tracks.get("data") or [] if isinstance(t, dict)]
    discs = max((int(t.get("disk_number") or 1) for t in raw_tracks), default=1)
    items: list[TrackMeta] = []
    for index, t in enumerate(raw_tracks, start=1):
        disc = int(t.get("disk_number") or 1)
        position = int(t.get("track_position") or 0) or index
        duration = t.get("duration")
        items.append(
            TrackMeta(
                key=f"deezer:{t.get('id')}",
                video_id="",
                chapter_index=None,
                title=str(t.get("title") or ""),
                artist=str((t.get("artist") or {}).get("name") or album_artist),
                duration_s=float(duration) if isinstance(duration, (int, float)) else None,
                track_number=position,
                disc_number=disc if discs > 1 else None,
            )
        )
    items.sort(key=lambda t: (t.disc_number or 1, t.track_number or 0))
    return ReleaseMeta(
        album=str(album.get("title") or ""),
        album_artist=album_artist,
        release_year=_year(album.get("release_date")),
        total_tracks=int(album.get("nb_tracks") or 0) or len(items),
        total_discs=discs,
        compilation=compilation,
        mb_release_id=None,
        mb_release_group_id=None,
        tracks=items,
        cover_url=cover_hosts.https_on(album.get("cover_xl"), cover_hosts.DEEZER_HOSTS),
    )


def to_candidate(
    ref: str,
    release: ReleaseMeta,
    *,
    artist: str | None = None,
    album: str | None = None,
    total_tracks: int | None = None,
) -> ReleaseCandidate:
    """Fetched album as a candidate, with Polish differences against what we looked for."""
    return ReleaseCandidate(
        source=Source.DEEZER,
        ref=ref,
        album=release.album,
        album_artist=release.album_artist,
        release_year=release.release_year,
        total_tracks=release.total_tracks,
        total_discs=release.total_discs,
        differences=_differences(
            album=release.album,
            album_artist=release.album_artist,
            total_tracks=release.total_tracks,
            want_artist=artist,
            want_album=album,
            want_tracks=total_tracks,
        ),
    )


def _score(cand: ReleaseCandidate, artist: str, album: str, total_tracks: int | None) -> float:
    """Higher is better; below 0 means "not this album"."""
    score = 0.0
    if _norm(cand.album) == _norm(album):
        score += 4
    elif _norm_base(cand.album) == _norm_base(album):
        score += 3
    elif _norm_base(album) and _norm_base(album) in _norm(cand.album):
        score += 1
    else:
        return -1
    if artist and not _same_artist(cand.album_artist, artist):
        return -1  # same title by another artist (Abradab vs Coma), see docs/decyzje.md
    if artist:
        score += 3
    if total_tracks is not None:
        score += (
            2 if cand.total_tracks == total_tracks else -0.1 * abs(cand.total_tracks - total_tracks)
        )
    return score


# --------------------------------------------------------------------------- public API


async def search_albums(artist: str, album: str, *, plain: bool = False) -> list[ReleaseCandidate]:
    """One request (`plain`: without field filters). No hits -> []."""
    params = plain_search_params(artist, album) if plain else search_params(artist, album)
    data = await _get(SEARCH_URL, params, "search")
    return parse_search(data, artist, album)


async def get_album(album_id: str) -> ReleaseMeta:
    """Two requests (album + its track list). Raises DeezerError (status 404 when unknown)."""
    album = await _get(album_url(album_id), None, "metadata")
    tracks = await _get(tracks_url(album_id), dict(TRACKS_PARAMS), "metadata")
    return parse_album(album, tracks)


async def find_best(
    artist: str, album: str, total_tracks: int | None = None
) -> tuple[ReleaseCandidate, ReleaseMeta] | None:
    """Search + fetch the best match (≤ 4 requests); also returns the candidate (with ref)."""
    scored: list[tuple[ReleaseCandidate, float]] = []
    for plain in (False, True):
        candidates = await search_albums(artist, album, plain=plain)
        scored = [(c, _score(c, artist, album, total_tracks)) for c in candidates]
        scored = [(c, s) for c, s in scored if s >= 0]
        if scored:
            break
    if not scored:
        return None
    best = max(scored, key=lambda cs: cs[1])[0]  # max keeps the first of equal scores
    release = await get_album(best.ref)
    return to_candidate(
        best.ref, release, artist=artist, album=album, total_tracks=total_tracks
    ), release


async def find_other_artist(
    artist: str, album: str, total_tracks: int | None
) -> ReleaseCandidate | None:
    """The album credited to another artist, offered to the user instead of "not found".

    Call after find_best gave None: its searches are cached, so this costs no requests.
    Only the same title (also without edition suffixes) and the same track count qualify,
    so Coma's 12-track "Czerwony album" is not offered for Abradab's 13-track one.
    """
    if not artist or total_tracks is None:
        return None
    for plain in (False, True):
        for cand in await search_albums(artist, album, plain=plain):
            same_title = _norm(cand.album) == _norm(album) or (
                _norm_base(cand.album) == _norm_base(album) and bool(_norm_base(album))
            )
            if (
                same_title
                and cand.total_tracks == total_tracks
                and not _same_artist(cand.album_artist, artist)
            ):
                return cand
    return None


async def find_album(
    artist: str, album: str, total_tracks: int | None = None
) -> ReleaseMeta | None:
    """Search + fetch the best match (≤ 4 requests). None when not found."""
    found = await find_best(artist, album, total_tracks)
    return found[1] if found else None
