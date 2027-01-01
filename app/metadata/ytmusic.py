"""YouTube Music via ytmusicapi (T10). Synchronous calls run in threads.

ytmusicapi has its own HTTP client (exception from CLAUDE.md rule 4); results are
cached in the app cache (`http_cache` table, same keys/TTL scheme as app/fetch.py).

API checked against the installed ytmusicapi 1.12.4 (docstrings in
ytmusicapi/mixins/{browsing,search,watch}.py) and
https://ytmusicapi.readthedocs.io/en/stable/reference/index.html on 2026-12-09:
`get_album(browseId)`, `get_album_browse_id(audioPlaylistId)`,
`search(query, filter="songs", limit=...)`, `get_watch_playlist(videoId=..., limit=...)`.
"""

from __future__ import annotations

import asyncio
import difflib
import json
import logging
import re
import threading
import unicodedata
from dataclasses import dataclass, field
from typing import Any, Literal

from app import cover_hosts, fetch
from app.i18n import tr
from app.links import ALBUM_PLAYLIST_PREFIX, ParsedLink
from app.models import AudioOrigin, MatchResult, ReleaseMeta, Source, TrackMeta

log = logging.getLogger(__name__)

# Video vs official audio length: 3 s or 2% of the length, whichever is larger (user
# decision 2026-12-11, same rule as app/metadata/musicbrainz.py).
DURATION_TOLERANCE_S = 3.0
DURATION_TOLERANCE_RATIO = 0.02
# get_album "type" of a studio album; a single or EP is preferred less (user decision
# 2026-12-11: a music video belongs to the studio album when the song is on one).
STUDIO_ALBUM_TYPE = "Album"
MAX_ALBUM_LOOKUPS = 3
SEARCH_LIMIT = 20
TITLE_CLOSE_RATIO = 0.85
_PART_WORDS = frozenset({"part", "pt", "no", "vol", "volume", "act", "book", "chapter"})
_ROMAN = {
    word: number
    for number, word in enumerate(
        "i ii iii iv v vi vii viii ix x xi xii xiii xiv xv xvi xvii xviii xix xx".split(), 1
    )
}
VARIOUS_ARTISTS = "Various Artists"
# get_album track videoType of the album audio ("Art Track"); OMV/UGC are videos.
ALBUM_AUDIO_VIDEO_TYPE = "MUSIC_VIDEO_TYPE_ATV"
# About one answer in 200 (checked 2027-01-01) is reduced: up to 10 tracks come as user videos
# of the channel "<artist> - Topic", without the album in watch data and sometimes with another
# title. YouTube makes these channels itself and keeps only album audio there.
USER_VIDEO_TYPE = "MUSIC_VIDEO_TYPE_UGC"
TOPIC_CHANNEL_SUFFIX = " - Topic"
_VARIOUS_NAMES = frozenset({"various artists", "various", "va", "rozni wykonawcy"})

# Thumbnail size suffix of lh3.googleusercontent.com / yt3.ggpht.com, e.g.
# "...=w544-h544-l90-rj" (checked 2026-12-09 on real get_album results). Asking for
# w3000-h3000 returns the original image (1400x1400 for typical albums), never upscaled.
_THUMB_HOSTS = re.compile(r"^https://(?:[a-z0-9]+\.googleusercontent\.com|yt\d+\.ggpht\.com)/")
_THUMB_SIZE = re.compile(r"=(?:w\d+-h\d+|s\d+)(?=-|$)")
MAX_THUMB = 3000

# Versions skipped unless the original title has the same marker (symmetric: an
# original "(Live)" also requires a live result).
_VARIANTS: dict[str, re.Pattern[str]] = {
    "live": re.compile(r"\b(?:live|unplugged)\b"),
    "remix": re.compile(r"\b(?:remix(?:ed)?|rmx)\b"),
    "sped up": re.compile(r"\b(?:sped up|speed up|slowed|reverb|nightcore|8d audio)\b"),
    "cover": re.compile(r"\b(?:cover|tribute|originally performed by)\b"),
    "karaoke": re.compile(r"\bkaraoke\b"),
    "instrumental": re.compile(r"\binstrumental\b"),
    "acoustic": re.compile(r"\bacoustic\b"),
    "demo": re.compile(r"\bdemo\b"),
}
# Skipped results only; an original "(Lyrics)" video still wants the plain song.
_REJECT_ONLY: dict[str, re.Pattern[str]] = {
    "lyric video": re.compile(r"\blyrics?(?: video)?\b"),
}
_ALBUM_LIVE = re.compile(r"\b(?:live (?:at|in|from|on)|unplugged)\b")

_BRACKETS = re.compile(r"\([^)]*\)|\[[^\]]*\]|\{[^}]*\}")
_FEAT = re.compile(r"\s(?:feat\.?|ft\.?|featuring)\s.*$", re.IGNORECASE)
_NOISE_SUFFIX = re.compile(
    r"\s+-\s+[^-]*\b(?:remaster(?:ed)?|version|edit|mono|stereo|single)\b.*$", re.IGNORECASE
)
_ARTIST_SPLIT = re.compile(
    r"\s*(?:,|&|\+|/|\bfeat\.?|\bft\.?|\bfeaturing\b|\bvs\.?|\bwith\b|\sx\s)\s*",
    re.IGNORECASE,
)
_CHANNEL_SUFFIX = re.compile(r"(?:\s*-\s*topic|vevo|\s+official)$")
_EXTRA_LETTERS = str.maketrans({"ł": "l", "Ł": "L", "ø": "o", "Ø": "O", "ß": "ss", "đ": "d"})


class YTMusicError(Exception):
    """YouTube Music failed or returned something unusable; `message_pl` goes to the UI."""

    def __init__(self, message_pl: str, detail: str | None = None) -> None:
        super().__init__(message_pl)
        self.message_pl = message_pl
        self.detail = detail


# ------------------------------------------------------------------ client and cache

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


def _call_sync(method: str, kind: fetch.CacheKind, *args: Any, **kwargs: Any) -> Any:
    key = fetch.cache_key(
        "YTMUSIC",
        f"ytmusicapi:{method}",
        {"args": json.dumps(args, ensure_ascii=False), **kwargs},
    )
    cached = fetch.cache_get_json(key)
    if cached is not None:
        return cached
    ask = getattr(_get_client(), method)
    try:
        try:
            value = ask(*args, **kwargs)
        except LookupError:
            # About one album answer in 75-200 (checked 2027-01-01) has no "contents"; the next
            # one is fine. A wrong album id gives the same answer, so ask only once more.
            log.info("ytmusicapi %s gave an empty answer, asking again", method)
            value = ask(*args, **kwargs)
    except Exception as exc:  # ytmusicapi raises requests, parsing and its own errors
        log.warning("ytmusicapi %s failed: %s", method, exc)
        raise YTMusicError(
            tr("YouTube Music nie odpowiedział poprawnie."), detail=str(exc)
        ) from exc
    if _is_reduced(value):
        log.info("ytmusicapi %s gave a reduced answer, asking again", method)
        try:
            value = ask(*args, **kwargs)
        except Exception as exc:  # the first answer is still usable
            log.warning("ytmusicapi %s failed when asked again: %s", method, exc)
    fetch.cache_put_json(key, kind, f"ytmusicapi:{method}", value)
    return value


def _is_topic_video(raw: dict[str, Any]) -> bool:
    """Official audio described as a user video of a "<artist> - Topic" channel."""
    return raw.get("videoType") == USER_VIDEO_TYPE and any(
        str(a.get("name")).endswith(TOPIC_CHANNEL_SUFFIX) for a in raw.get("artists") or []
    )


def _is_reduced(value: Any) -> bool:
    tracks = value.get("tracks") if isinstance(value, dict) else None
    return any(_is_topic_video(t) for t in tracks or [])


async def _call(method: str, kind: fetch.CacheKind, *args: Any, **kwargs: Any) -> Any:
    return await asyncio.to_thread(_call_sync, method, kind, *args, **kwargs)


# ------------------------------------------------------------------ text helpers


def normalize(text: str) -> str:
    """Case, diacritics and punctuation insensitive form used for comparisons."""
    text = unicodedata.normalize("NFKD", text.translate(_EXTRA_LETTERS))
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = text.replace("&", " and ")
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


def title_core(title: str) -> str:
    """Title without bracketed parts, "feat." credits and "- Remastered" style suffixes."""
    core = _NOISE_SUFFIX.sub("", _FEAT.sub("", _BRACKETS.sub(" ", title)))
    return normalize(core) or normalize(title)


def _title_numbers(core: str) -> list[int]:
    """Numbers in a normalized title, digits and Roman numerals alike ("Part II" = "Part 2")."""
    words = core.split()
    found = []
    for before, word in zip(["", *words], words, strict=False):
        if word == "i" and before not in _PART_WORDS:
            continue  # "I'm" and "Am I"
        if word.isdecimal() or word in _ROMAN:
            found.append(_ROMAN.get(word) or int(word))
    return sorted(found)


def artist_names(artist: str) -> tuple[str, list[str]]:
    """(whole normalized name, normalized parts split on feat./&/, ...)."""
    whole = _CHANNEL_SUFFIX.sub("", normalize(artist))
    parts = [_CHANNEL_SUFFIX.sub("", normalize(p)) for p in _ARTIST_SPLIT.split(artist)]
    return whole, [p for p in parts if p]


def primary_artist(artist: str) -> str:
    parts = [p.strip() for p in _ARTIST_SPLIT.split(artist) if p.strip()]
    return parts[0] if parts else artist.strip()


def _variants(text: str, patterns: dict[str, re.Pattern[str]]) -> set[str]:
    norm = normalize(text)
    return {name for name, pattern in patterns.items() if pattern.search(norm)}


def max_thumbnail_url(url: str) -> str:
    """Rewrite a googleusercontent thumbnail URL to the largest size."""
    if not _THUMB_HOSTS.match(url):
        return url
    head, sep, params = url.rpartition("=")
    if not sep:
        return url
    fixed = _THUMB_SIZE.sub(f"=w{MAX_THUMB}-h{MAX_THUMB}", "=" + params, count=1)
    if fixed == "=" + params:
        return url
    return head + fixed


# ------------------------------------------------------------------ parsing


def _names(artists: Any) -> list[str]:
    return [
        a["name"].removesuffix(TOPIC_CHANNEL_SUFFIX)
        for a in artists or []
        if isinstance(a, dict) and a.get("name")
    ]


def _year(value: Any) -> int | None:
    text = str(value or "").strip()
    return int(text) if re.fullmatch(r"\d{4}", text) else None


def _duration(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and value > 0 else None


def _cover(thumbnails: Any) -> str | None:
    thumbs = [t for t in thumbnails or [] if isinstance(t, dict) and t.get("url")]
    if not thumbs:
        return None
    best = max(thumbs, key=lambda t: (t.get("width") or 0) * (t.get("height") or 0))
    url = cover_hosts.https_on(best["url"], cover_hosts.GOOGLE_HOSTS)
    return max_thumbnail_url(url) if url else None


def _album_track_origin(raw: dict[str, Any]) -> AudioOrigin:
    """OFFICIAL for album audio (ATV); a music video (OMV) or user video (UGC) is VIDEO.

    Albums sometimes list the official music video instead of the audio track. A track
    without `videoType` or from a "- Topic" channel is taken as official audio.
    """
    video_type = raw.get("videoType")
    if not video_type or video_type == ALBUM_AUDIO_VIDEO_TYPE or _is_topic_video(raw):
        return AudioOrigin.OFFICIAL
    return AudioOrigin.VIDEO


def parse_album(data: dict[str, Any]) -> ReleaseMeta:
    """ReleaseMeta from a `get_album` result. YT Music has no disc split (Deezer adds it)."""
    raw_tracks = data.get("tracks") or []
    album_names = _names(data.get("artists"))
    tracks: list[TrackMeta] = []
    for index, raw in enumerate(raw_tracks, start=1):
        video_id = raw.get("videoId")
        if not video_id:  # unavailable in this region; still counts in total_tracks
            continue
        number = raw.get("trackNumber")
        tracks.append(
            TrackMeta(
                key=video_id,
                video_id=video_id,
                chapter_index=None,
                title=raw.get("title") or "",
                artist=", ".join(_names(raw.get("artists")) or album_names),
                duration_s=_duration(raw.get("duration_seconds")),
                track_number=number if isinstance(number, int) and number > 0 else index,
                disc_number=None,
                origin=_album_track_origin(raw),
            )
        )
    compilation = bool(album_names) and normalize(album_names[0]) in _VARIOUS_NAMES
    if not album_names:
        distinct = {primary_artist(t.artist) for t in tracks if t.artist}
        compilation = len(distinct) > 1
        album_names = [VARIOUS_ARTISTS] if compilation else sorted(distinct)[:1]
    count = data.get("trackCount")
    return ReleaseMeta(
        album=data.get("title") or "",
        album_artist=VARIOUS_ARTISTS if compilation else (album_names[0] if album_names else ""),
        release_year=_year(data.get("year")),
        total_tracks=max(len(raw_tracks), count if isinstance(count, int) else 0),
        total_discs=1,
        compilation=compilation,
        mb_release_id=None,
        mb_release_group_id=None,
        tracks=tracks,
        cover_url=_cover(data.get("thumbnails")),
    )


# ------------------------------------------------------------------ album


async def album(link: ParsedLink) -> ReleaseMeta:
    """Album from a YT Music album link (browse id or OLAK5uy playlist id).

    Tracks have track_number, duration_s and origin OFFICIAL, or VIDEO when the album lists
    a music video instead of the audio; cover_url in the largest size.
    Raises YTMusicError.
    """
    browse_id = link.browse_id
    if not browse_id and link.playlist_id and link.playlist_id.startswith(ALBUM_PLAYLIST_PREFIX):
        browse_id = await _call("get_album_browse_id", "metadata", link.playlist_id)
    if not browse_id:
        raise YTMusicError(tr("Nie znaleziono tego albumu w YouTube Music."))
    data = await _call("get_album", "metadata", browse_id)
    if not isinstance(data, dict) or not data.get("tracks"):
        raise YTMusicError(tr("Album w YouTube Music nie ma żadnych utworów."))
    return parse_album(data)


async def _album_by_id(browse_id: str) -> ReleaseMeta | None:
    try:
        data = await _call("get_album", "metadata", browse_id)
    except YTMusicError:
        return None
    return parse_album(data) if isinstance(data, dict) else None


def _find_in_album(
    release: ReleaseMeta, video_ids: list[str], title: str, duration_s: float | None
) -> TrackMeta | None:
    for track in release.tracks:
        if track.video_id in video_ids:
            return track
    core = title_core(title)
    for track in release.tracks:
        if title_core(track.title) == core and _close(track.duration_s, duration_s):
            return track
    return None


def duration_tolerance(expected_s: float | None) -> float:
    """Allowed length difference for a track of `expected_s` seconds."""
    return max(DURATION_TOLERANCE_S, DURATION_TOLERANCE_RATIO * (expected_s or 0))


def _close(a: float | None, b: float | None) -> bool:
    return a is None or b is None or abs(a - b) <= duration_tolerance(b) + 1e-9


# ------------------------------------------------------------------ search and matching


@dataclass
class _Candidate:
    raw: dict[str, Any]
    title_exact: bool
    title_ratio: float
    duration_diff: float | None
    order: int
    tolerance: float = DURATION_TOLERANCE_S
    reasons: list[str] = field(default_factory=list)

    @property
    def length_ok(self) -> bool:
        return self.duration_diff is not None and self.duration_diff <= self.tolerance + 1e-9

    @property
    def confident(self) -> bool:
        return self.title_exact and self.length_ok

    def rank(self) -> tuple[bool, float, int]:
        diff = self.duration_diff if self.duration_diff is not None else float("inf")
        return (not self.title_exact, diff, self.order)


def _artist_matches(wanted: str, result_names: list[str]) -> bool:
    whole, parts = artist_names(wanted)
    names = [_CHANNEL_SUFFIX.sub("", normalize(n)) for n in result_names]
    if not names:
        return False
    joined = normalize(", ".join(result_names))
    return whole in names or whole == joined or (bool(parts) and parts[0] == names[0])


@dataclass
class _SearchOutcome:
    best: _Candidate | None
    skipped: dict[str, int]
    error: str | None = None
    ranked: list[_Candidate] = field(default_factory=list)


async def _search(
    artist: str, title: str, duration_s: float | None, original_title: str | None
) -> _SearchOutcome:
    query = f"{primary_artist(artist)} {_BRACKETS.sub(' ', _FEAT.sub('', title)).strip()}"
    try:
        results = await _call(
            "search", "search", " ".join(query.split()), filter="songs", limit=SEARCH_LIMIT
        )
    except YTMusicError as exc:
        return _SearchOutcome(None, {}, error=exc.message_pl)
    original = f"{title} {original_title or ''}"
    wanted_variants = _variants(original, _VARIANTS)
    wanted_core = title_core(title)
    skipped: dict[str, int] = {}
    candidates: list[_Candidate] = []
    for order, raw in enumerate(results or []):
        if not isinstance(raw, dict) or raw.get("resultType", "song") != "song":
            continue
        if not raw.get("videoId") or not _artist_matches(artist, _names(raw.get("artists"))):
            continue
        res_title = raw.get("title") or ""
        variants = _variants(res_title, _VARIANTS) | _variants(res_title, _REJECT_ONLY)
        album_name = (raw.get("album") or {}).get("name") or ""
        if _ALBUM_LIVE.search(normalize(album_name)):
            variants.add("live")
        unwanted = variants - wanted_variants
        if unwanted or (wanted_variants - variants):
            for name in unwanted or {tr("oryginał")}:
                skipped[name] = skipped.get(name, 0) + 1
            continue
        res_core = title_core(res_title)
        ratio = difflib.SequenceMatcher(None, wanted_core, res_core).ratio()
        exact = res_core == wanted_core
        # "Variatio 1" and "Variatio 19" are spelled almost the same but are other tracks.
        if not exact and (
            ratio < TITLE_CLOSE_RATIO or _title_numbers(res_core) != _title_numbers(wanted_core)
        ):
            continue
        res_duration = _duration(raw.get("duration_seconds"))
        diff = abs(res_duration - duration_s) if res_duration and duration_s else None
        tolerance = duration_tolerance(duration_s)
        candidates.append(_Candidate(raw, exact, ratio, diff, order, tolerance))
    ranked = sorted(candidates, key=_Candidate.rank)
    return _SearchOutcome(ranked[0] if ranked else None, skipped, ranked=ranked)


def _album_id(candidate: _Candidate) -> str | None:
    return (candidate.raw.get("album") or {}).get("id")


async def _album_data(browse_id: str) -> dict[str, Any] | None:
    try:
        data = await _call("get_album", "metadata", browse_id)
    except YTMusicError:
        return None
    return data if isinstance(data, dict) else None


def _same_length(a: float | None, b: float | None) -> bool:
    return a is not None and b is not None and abs(a - b) <= duration_tolerance(b) + 1e-9


async def _prefer_studio_album(
    outcome: _SearchOutcome,
) -> tuple[_Candidate, dict[str, Any] | None]:
    """The best candidate, moved to a studio album version when the best is on a single/EP.

    A version counts when it has the exact title and its length is within tolerance of the
    best candidate (not of the video: music videos carry intros and credits, e.g. Paranoid
    Android: video 393 s, single 388 s, album 384 s). At most MAX_ALBUM_LOOKUPS other albums
    are fetched (cached by _call).
    """
    best = outcome.best
    assert best is not None
    best_id = _album_id(best)
    best_data = await _album_data(best_id) if best_id else None
    if best_data is None or best_data.get("type") == STUDIO_ALBUM_TYPE or not best.confident:
        return best, best_data
    best_len = _duration(best.raw.get("duration_seconds"))
    seen = {best_id}
    for cand in outcome.ranked:
        album_id = _album_id(cand)
        if not cand.title_exact or not album_id or album_id in seen:
            continue
        if not _same_length(_duration(cand.raw.get("duration_seconds")), best_len):
            continue
        if len(seen) > MAX_ALBUM_LOOKUPS:
            break
        seen.add(album_id)
        data = await _album_data(album_id)
        if data is not None and data.get("type") == STUDIO_ALBUM_TYPE:
            return cand, data
    return best, best_data


def _skipped_reason(skipped: dict[str, int]) -> str | None:
    names = sorted(k for k in skipped if k != tr("oryginał"))
    if not names:
        return None
    return tr("Pominięto inne wersje ({items}).", items=", ".join(names))


def _track_from_result(raw: dict[str, Any]) -> TrackMeta:
    return TrackMeta(
        key=raw["videoId"],
        video_id=raw["videoId"],
        chapter_index=None,
        title=raw.get("title") or "",
        artist=", ".join(_names(raw.get("artists"))),
        duration_s=_duration(raw.get("duration_seconds")),
        track_number=None,
        disc_number=None,
        origin=AudioOrigin.OFFICIAL,
    )


def _result(
    status: Literal["confident", "uncertain", "not_found"], reasons: list[str]
) -> MatchResult:
    return MatchResult(status=status, chosen=Source.YTMUSIC, candidates=[], reasons=reasons)


async def find_official(
    artist: str, title: str, duration_s: float | None, *, original_title: str | None = None
) -> tuple[TrackMeta | None, ReleaseMeta | None, MatchResult]:
    """Search a "song" result matching artist, title and duration (3 s or 2%).

    Among equally good versions a studio album beats a single or EP.

    Skips live/remix/sped up/cover/lyric video unless present in the original title.
    Returns the matched track (origin OFFICIAL), its album (if known) and the match result.
    `original_video_id` of the track is left for the caller to set.
    """
    outcome = await _search(artist, title, duration_s, original_title)
    label = tr("„{artist} – {title}”", artist=artist, title=title)
    if outcome.error:
        return None, None, _result("not_found", [outcome.error])
    skipped = _skipped_reason(outcome.skipped)
    if outcome.best is None:
        reasons = [tr("Nie znaleziono w YouTube Music oficjalnego audio dla {label}.", label=label)]
        return None, None, _result("not_found", reasons + ([skipped] if skipped else []))
    best = outcome.best
    chosen, album_data = await _prefer_studio_album(outcome)

    track = _track_from_result(chosen.raw)
    reasons = [
        tr(
            "Wybrano oficjalne audio z YouTube Music: „{artist} – {title}”.",
            artist=track.artist,
            title=track.title,
        )
    ]
    if not best.title_exact:
        reasons.append(tr("Tytuł różni się nieco od tytułu filmu."))
    if best.duration_diff is None:
        reasons.append(tr("Brak długości do porównania."))
    elif best.length_ok:
        reasons.append(
            tr("Długość zgodna (różnica {duration_diff:.0f} s).", duration_diff=best.duration_diff)
        )
    else:
        reasons.append(
            tr("Długość różni się o {duration_diff:.0f} s.", duration_diff=best.duration_diff)
        )
    if skipped:
        reasons.append(skipped)
    if chosen is not best and album_data is not None:
        reasons.append(
            tr(
                "Wybrano wersję z albumu „{album_data}” zamiast singla.",
                album_data=album_data.get("title") or "",
            )
        )

    release = parse_album(album_data) if album_data is not None else None
    if release is not None:
        in_album = _find_in_album(release, [track.video_id], track.title, track.duration_s)
        if in_album is not None:
            track.track_number = in_album.track_number
    return track, release, _result("confident" if best.confident else "uncertain", reasons)


async def pasted_official(
    video_id: str,
) -> tuple[TrackMeta, ReleaseMeta | None, MatchResult] | None:
    """The pasted video itself when it already is album audio, None for any other video.

    Such a track is kept (user decision 2026-12-21): the search could pick another release
    of the recording, and the album would then download the track a second time.
    `videoType` and `album` of a watch playlist track checked on real data 2026-12-21.
    """
    try:
        watch = await _call("get_watch_playlist", "metadata", videoId=video_id, limit=1)
    except YTMusicError as exc:
        log.info("Watch data of %s unavailable: %s", video_id, exc)
        return None
    raw = next((t for t in (watch or {}).get("tracks") or [] if t.get("videoId") == video_id), None)
    if raw is None or raw.get("videoType") != ALBUM_AUDIO_VIDEO_TYPE:
        return None
    track = _track_from_result(raw)
    track.duration_s = _parse_length(raw.get("length"))
    album_id = (raw.get("album") or {}).get("id")
    release = await _album_by_id(album_id) if album_id else None
    if release is not None:
        in_album = _find_in_album(release, [video_id], track.title, track.duration_s)
        if in_album is not None:
            track.track_number = in_album.track_number
    reasons = [tr("Wklejony utwór to oficjalne audio z YouTube Music.")]
    return track, release, _result("confident", reasons)


# ------------------------------------------------------------------ track release


@dataclass
class _TrackAlbum:
    """Where a track belongs: the album and what identifies the track in it."""

    album_id: str
    video_ids: list[str]
    title: str
    duration_s: float | None


async def _track_album(video_id: str) -> _TrackAlbum | None:
    """Album of a track. Music videos (no album in the watch data) fall back to a song
    search that must match artist and title.
    """
    try:
        watch = await _call("get_watch_playlist", "metadata", videoId=video_id, limit=1)
    except YTMusicError:
        return None
    tracks = (watch or {}).get("tracks") or []
    raw = next((t for t in tracks if t.get("videoId") == video_id), tracks[0] if tracks else None)
    if not raw:
        return None
    counterpart = raw.get("counterpart") or {}
    video_ids = [video_id] + ([counterpart["videoId"]] if counterpart.get("videoId") else [])
    album_id = (raw.get("album") or {}).get("id") or (counterpart.get("album") or {}).get("id")
    title = raw.get("title") or ""
    duration = _parse_length(raw.get("length"))
    if not album_id:
        artist = ", ".join(_names(raw.get("artists")))
        if not artist or not title:
            return None
        outcome = await _search(artist, title, duration, None)
        if outcome.best is None or not outcome.best.title_exact:
            return None
        album_id = (outcome.best.raw.get("album") or {}).get("id")
        video_ids.append(outcome.best.raw["videoId"])
        duration = _duration(outcome.best.raw.get("duration_seconds")) or duration
    return _TrackAlbum(album_id, video_ids, title, duration) if album_id else None


async def track_album_id(video_id: str) -> str | None:
    """Browse id (MPREb_...) of the album a track belongs to, None when unknown."""
    where = await _track_album(video_id)
    return where.album_id if where else None


async def track_release(video_id: str) -> ReleaseMeta | None:
    """The real album of a track (basic fields only), None when unknown.

    `tracks` holds only this track (with its track_number), not the whole album, so
    a playlist preview stays small.
    """
    where = await _track_album(video_id)
    release = await _album_by_id(where.album_id) if where else None
    if where is None or release is None:
        return None
    found = _find_in_album(release, where.video_ids, where.title, where.duration_s)
    release.tracks = [found] if found is not None else []
    return release


def _parse_length(value: Any) -> float | None:
    parts = str(value or "").split(":")
    if not all(p.isdigit() for p in parts) or not parts[0]:
        return None
    seconds = 0
    for p in parts:
        seconds = seconds * 60 + int(p)
    return float(seconds) or None
