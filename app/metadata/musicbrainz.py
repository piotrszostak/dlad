"""MusicBrainz search and match scoring (T12). Budget: usually 2, at most 4 requests.

API reference (checked 2026-12-09): https://musicbrainz.org/doc/MusicBrainz_API and
https://musicbrainz.org/doc/MusicBrainz_API/Search
- search: GET /ws/2/release?query=<Lucene>&limit=<1..100>&fmt=json, Lucene fields `release`
  and `artist`; results in "releases" with id, score, title, date, track-count, media,
  artist-credit, release-group,
- lookup: GET /ws/2/release/<mbid>?inc=recordings+artist-credits+release-groups+media&fmt=json,
- browse: GET /ws/2/release?release-group=<mbid>&inc=media&limit=<..100>&fmt=json,
- at most 1 request per second and a proper User-Agent (both enforced by app/fetch.py,
  which sets the MusicBrainz User-Agent itself for musicbrainz.org).

Matching rules (PROMPT.md "Oficjalne audio i metadane z kilku źródeł"):
- confident = same album artist, same album title, same track count and every track length
  within ±3 s (reference length minus sponsorblock_cut_s),
- titles are compared without edition suffixes such as "(Deluxe Edition)" or
  "[2011 Remaster]"; a deluxe edition is still told apart by its track count,
- tracks are compared in release order (discs flattened); MusicBrainz tracks get the key
  "mb:<recording id>" with an empty video_id, joining them to YouTube tracks is up to T14.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field, replace
from typing import Any

from app import fetch
from app.i18n import tr
from app.metadata import deezer
from app.models import (
    VARIOUS_ARTISTS,
    MatchResult,
    ReleaseCandidate,
    ReleaseMeta,
    Source,
    TrackMeta,
)

API_ROOT = "https://musicbrainz.org/ws/2"
# Track lengths match within max(3 s, 2 % of the expected length): YouTube audio is often
# a few seconds longer than the CD (OK Computer: Airbag 288 s vs 284 s). User decision
# 2026-12-10 (docs/decyzje.md).
DURATION_TOLERANCE_S = 3.0
DURATION_TOLERANCE_RATIO = 0.02
MAX_REQUESTS_PER_ALBUM = 4

VARIOUS_ARTISTS_MBID = "89ad4ac3-39f7-470e-963a-56509c546377"
LOOKUP_INC = "recordings artist-credits release-groups media"  # sent as "+"-joined
SEARCH_LIMIT = 25
BROWSE_LIMIT = 100
MAX_FETCHED = 3
MAX_FETCHED_AFTER_BROWSE = 2
MAX_CANDIDATES = 5

_MBID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_EDITION_WORDS = (
    "deluxe",
    "edition",
    "expanded",
    "remaster",
    "remastered",
    "anniversary",
    "bonus",
    "special",
    "reissue",
    "version",
    "wydanie",
    "edycja",
)
_SUFFIX_RE = re.compile(r"\s*[\(\[]([^\)\]]*)[\)\]]\s*$")
_DASH_SUFFIX_RE = re.compile(r"\s+-\s+([^-]+)$")


class BudgetExceeded(RuntimeError):
    """Raised when match_release would exceed MAX_REQUESTS_PER_ALBUM (a bug guard)."""


@dataclass
class RequestBudget:
    limit: int = MAX_REQUESTS_PER_ALBUM
    used: int = 0

    async def get(self, url: str, params: dict[str, Any], kind: fetch.CacheKind) -> Any:
        if self.used >= self.limit:
            raise BudgetExceeded(f"MusicBrainz budget of {self.limit} requests exceeded")
        self.used += 1
        return await fetch.get_json(url, params={**params, "fmt": "json"}, kind=kind)


# ------------------------------------------------------------------ normalization


def lengths_match(expected: float | None, actual: float | None) -> bool:
    """True when the lengths differ by at most max(3 s, 2 % of `expected`); unknown matches."""
    if expected is None or actual is None:
        return True
    tolerance = max(DURATION_TOLERANCE_S, DURATION_TOLERANCE_RATIO * expected)
    return abs(expected - actual) <= tolerance + 1e-9


def normalize(text: str) -> str:
    """Case-, accent- and punctuation-insensitive form used for comparisons."""
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = text.casefold().replace("&", " and ")
    text = re.sub(r"[^\w\s]", " ", text)
    return " ".join(text.split())


def base_title(title: str) -> str:
    """Album title without trailing edition suffixes, e.g. "X (Deluxe Edition)" -> "X"."""
    current = title.strip()
    while True:
        m = _SUFFIX_RE.search(current) or _DASH_SUFFIX_RE.search(current)
        if not m or not any(w in normalize(m.group(1)).split() for w in _EDITION_WORDS):
            return current
        current = current[: m.start()].strip()


def _same_title(a: str, b: str) -> bool:
    return normalize(base_title(a)) == normalize(base_title(b))


def _credit_names(credit: list[dict]) -> tuple[str, str, str | None]:
    """(full credit string, first artist name, first artist MBID)."""
    full = "".join(f"{c.get('name', '')}{c.get('joinphrase', '')}" for c in credit)
    first = credit[0] if credit else {}
    first_name = first.get("name") or (first.get("artist") or {}).get("name") or ""
    first_id = (first.get("artist") or {}).get("id")
    return full.strip(), first_name, first_id


def _is_various(credit: list[dict]) -> bool:
    return any((c.get("artist") or {}).get("id") == VARIOUS_ARTISTS_MBID for c in credit)


def _same_artist(reference_artist: str, credit: list[dict]) -> bool:
    ref = normalize(reference_artist)
    if not ref:
        return False
    if _is_various(credit):
        return ref == normalize(VARIOUS_ARTISTS)
    full, first, _ = _credit_names(credit)
    names = {normalize(full), normalize(first)}
    names |= {normalize((c.get("artist") or {}).get("name", "")) for c in credit[:1]}
    return ref in names


def _year(date: str | None) -> int | None:
    if date and len(date) >= 4 and date[:4].isdigit():
        return int(date[:4])
    return None


def _count_difference(candidate: int, reference: int) -> str | None:
    diff = candidate - reference
    if diff == 0:
        return None
    return deezer.count_difference(diff)


def _escape_phrase(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


# ------------------------------------------------------------------ parsing


@dataclass
class _Summary:
    """One release as seen in search or browse results (no track lengths)."""

    id: str
    title: str
    credit: list[dict]
    group_id: str | None
    date: str | None
    track_count: int
    disc_tracks: tuple[int, ...]  # number of tracks on each disc
    disc_count: int
    score: int
    differences: list[str] = field(default_factory=list)


def _summary(
    raw: dict, *, group_id: str | None = None, credit: list[dict] | None = None
) -> _Summary:
    media = raw.get("media") or []
    count = raw.get("track-count")
    if count is None:
        count = sum(int(m.get("track-count") or 0) for m in media)
    try:
        score = int(raw.get("score", 0))
    except (TypeError, ValueError):
        score = 0
    return _Summary(
        id=raw["id"],
        title=raw.get("title") or "",
        credit=raw.get("artist-credit") or credit or [],
        group_id=(raw.get("release-group") or {}).get("id") or group_id,
        date=raw.get("date"),
        track_count=int(count),
        disc_tracks=tuple(int(m.get("track-count") or 0) for m in media),
        disc_count=max(len(media), 1),
        score=score,
    )


def release_from_json(data: dict) -> ReleaseMeta:
    """Map a lookup response (with recordings, artist credits, groups, media) to ReleaseMeta."""
    credit = data.get("artist-credit") or []
    various = _is_various(credit)
    _, first_name, _ = _credit_names(credit)
    media = data.get("media") or []
    total_discs = max(len(media), 1)
    tracks: list[TrackMeta] = []
    for disc_index, medium in enumerate(media, start=1):
        disc_number = int(medium.get("position") or disc_index) if total_discs > 1 else None
        for track_index, track in enumerate(medium.get("tracks") or [], start=1):
            recording = track.get("recording") or {}
            length = track.get("length") or recording.get("length")
            track_credit = track.get("artist-credit") or recording.get("artist-credit") or credit
            recording_id = recording.get("id") or track.get("id") or ""
            tracks.append(
                TrackMeta(
                    key=f"mb:{recording_id}",
                    video_id="",
                    chapter_index=None,
                    title=track.get("title") or recording.get("title") or "",
                    artist=_credit_names(track_credit)[0],
                    duration_s=length / 1000 if length else None,
                    track_number=int(track.get("position") or track_index),
                    disc_number=disc_number,
                    mb_recording_id=recording.get("id"),
                )
            )
    group = data.get("release-group") or {}
    return ReleaseMeta(
        album=data.get("title") or "",
        album_artist=VARIOUS_ARTISTS if various else first_name,
        # The year the album first came out, not that of the matched edition (reissues).
        release_year=_year(group.get("first-release-date")) or _year(data.get("date")),
        total_tracks=len(tracks),
        total_discs=total_discs,
        compilation=various,
        mb_release_id=data.get("id"),
        mb_release_group_id=group.get("id"),
        tracks=tracks,
    )


# ------------------------------------------------------------------ scoring


def _summary_differences(
    s: _Summary, reference: ReleaseMeta, *, with_year: bool = True
) -> list[str]:
    """Polish differences; the year is informational and never blocks a confident match."""
    diffs: list[str] = []
    if not _same_artist(reference.album_artist, s.credit):
        diffs.append(tr("inny wykonawca"))
    if not _same_title(s.title, reference.album):
        diffs.append(tr("inny tytuł"))
    count = _count_difference(s.track_count, reference.total_tracks)
    if count:
        diffs.append(count)
    year = _year(s.date)
    if with_year and year and reference.release_year and year != reference.release_year:
        diffs.append(tr("inny rok ({year})", year=year))
    return diffs


def _same_positions(
    release: ReleaseMeta, reference: ReleaseMeta
) -> list[tuple[TrackMeta, TrackMeta]] | None:
    """(release track, reference track) by disc and number; None when one has no counterpart."""
    by_pos = {(t.disc_number or 1, t.track_number): t for t in release.tracks}
    pairs = [(by_pos.get((t.disc_number or 1, t.track_number)), t) for t in reference.tracks]
    found = [(mb_track, t) for mb_track, t in pairs if mb_track is not None]
    return found if found and len(found) == len(pairs) else None


def _duration_differences(
    release: ReleaseMeta, reference: ReleaseMeta, *, incomplete: bool = False
) -> list[str]:
    if len(release.tracks) == len(reference.tracks):
        pairs = list(zip(release.tracks, reference.tracks, strict=True))
    elif len(release.tracks) != reference.total_tracks:
        return []  # already reported as a track count difference
    else:
        by_position = _same_positions(release, reference) if incomplete else None
        if by_position is None:
            return [tr("nie można porównać długości utworów")]
        pairs = by_position
    off = 0
    unknown = 0
    for mb_track, ref_track in pairs:
        if mb_track.duration_s is None or ref_track.duration_s is None:
            unknown += 1
            continue
        ref_len = ref_track.duration_s - (ref_track.sponsorblock_cut_s or 0.0)
        if not lengths_match(mb_track.duration_s, ref_len):
            off += 1
    diffs = []
    if off:
        diffs.append(
            tr(
                "inna długość: {n} {tracks} (ponad 3 s lub 2%)",
                n=off,
                tracks=deezer.plural_tracks(off),
            )
        )
    if unknown:
        diffs.append(
            tr("brak długości: {n} {tracks}", n=unknown, tracks=deezer.plural_tracks(unknown))
        )
    return diffs


def _release_differences(
    release: ReleaseMeta, raw: dict, reference: ReleaseMeta, *, incomplete: bool = False
) -> tuple[list[str], list[str]]:
    """(differences blocking a confident match, all differences for the UI)."""
    s = _summary(raw)
    s.track_count = release.total_tracks
    s.disc_count = release.total_discs
    durations = _duration_differences(release, reference, incomplete=incomplete)
    blocking = _summary_differences(s, reference, with_year=False) + durations
    return blocking, _summary_differences(s, reference) + durations


def _candidate(s: _Summary, diffs: list[str]) -> ReleaseCandidate:
    _, first_name, _ = _credit_names(s.credit)
    return ReleaseCandidate(
        source=Source.MUSICBRAINZ,
        ref=s.id,
        album=s.title,
        album_artist=VARIOUS_ARTISTS if _is_various(s.credit) else first_name,
        release_year=_year(s.date),
        total_tracks=s.track_count,
        total_discs=s.disc_count,
        differences=diffs,
    )


# ------------------------------------------------------------------ public API


async def match_release(
    reference: ReleaseMeta,
    *,
    fallback_source: Source = Source.YTMUSIC,
    budget: RequestBudget | None = None,
    prefer_multi_disc: bool = False,
    incomplete: bool = False,
) -> tuple[MatchResult, ReleaseMeta | None]:
    """Find the release matching `reference` (from YT Music / Deezer).

    Durations of reference tracks are compared after subtracting sponsorblock_cut_s.
    Returns (match, release as ReleaseMeta when confident or best candidate, else None).
    MatchResult.chosen is MUSICBRAINZ only when status == "confident"; otherwise it is
    `fallback_source` (the source `reference` came from). FetchError propagates.
    Editions with the same track count: one disc wins, or several with prefer_multi_disc
    (a double vinyl of a one-disc album would give names like "1-01 - ...").
    incomplete: `reference.tracks` may hold only some of `total_tracks` (a library album with
    gaps); these are compared with the release tracks at the same disc and number.
    """
    budget = budget or RequestBudget()
    if not reference.album.strip() or not reference.album_artist.strip():
        return _not_found(
            fallback_source, tr("Brak tytułu albumu lub wykonawcy do wyszukania.")
        ), None

    results = await _search(reference, budget)
    for s in results:
        s.differences = _summary_differences(s, reference)

    same_title = [s for s in results if _same_title(s.title, reference.album)]
    preselected = [s for s in same_title if _same_artist(reference.album_artist, s.credit)]
    if not preselected:
        if not same_title:
            return _not_found(fallback_source, tr("MusicBrainz nie zna tego albumu.")), None
        candidates = [_candidate(s, s.differences) for s in same_title[:MAX_CANDIDATES]]
        return (
            MatchResult(
                status="uncertain",
                chosen=fallback_source,
                candidates=candidates,
                reasons=[tr("MusicBrainz zna album o tym tytule, ale innego wykonawcy.")],
            ),
            None,
        )

    # Exact track count first, then the disc split, then by search score (stable sort keeps API order on ties).
    def rank(s: _Summary) -> tuple[int, bool, int, int]:
        return (
            abs(s.track_count - reference.total_tracks),
            (s.disc_count > 1) != prefer_multi_disc,
            len(s.differences),
            -s.score,
        )

    pool = sorted(preselected, key=rank)
    max_fetched = MAX_FETCHED
    if not any(s.track_count == reference.total_tracks for s in pool) and pool[0].group_id:
        # Other editions of the same release group are not in the search results.
        others = await _other_editions(pool[0].group_id, pool, budget)
        for s in others:
            s.differences = _summary_differences(s, reference)
        pool = sorted(pool + others, key=rank)
        max_fetched = MAX_FETCHED_AFTER_BROWSE

    exact = [s for s in pool if s.track_count == reference.total_tracks]
    to_fetch = exact[:max_fetched] if exact else pool[:1]

    best: tuple[ReleaseMeta, int] | None = None
    fetched: dict[str, list[str]] = {}
    for s in to_fetch:
        raw = await _lookup(s.id, budget)
        release = release_from_json(raw)
        blocking, diffs = _release_differences(release, raw, reference, incomplete=incomplete)
        fetched[s.id] = diffs
        if not blocking:
            return MatchResult("confident", Source.MUSICBRAINZ, [], []), release
        if best is None or len(blocking) < best[1]:
            best = (release, len(blocking))

    candidates = [_candidate(s, fetched.get(s.id, s.differences)) for s in pool]
    candidates.sort(key=lambda c: (c.ref not in fetched, len(c.differences)))
    reasons = [tr("Żadne wydanie w MusicBrainz nie zgadza się w pełni z albumem.")]
    if not exact:
        reasons.append(tr("MusicBrainz nie ma wydania z tą samą liczbą utworów."))
    return (
        MatchResult("uncertain", fallback_source, candidates[:MAX_CANDIDATES], reasons),
        best[0] if best else None,
    )


@dataclass
class DiscHints:
    """What the files of an album say about its discs when the whole size is not known."""

    discs: int
    discs_known: bool  # False: the tags do not tell the number of discs
    totals: dict[int, int]  # disc -> number of tracks, when the tags tell it
    at_least: dict[int, int]  # disc -> highest track number or number of files

    def fit(self, disc_tracks: tuple[int, ...], *, more_discs: bool = False) -> bool:
        if len(disc_tracks) < self.discs or (len(disc_tracks) > self.discs and not more_discs):
            return False
        whole = sum(disc_tracks)
        for disc, least in self.at_least.items():
            count = disc_tracks[disc - 1]
            # Some files have the total of the whole album instead of the disc.
            if count < least or self.totals.get(disc, count) not in (count, whole):
                return False
        return True


@dataclass
class IncompleteMatch:
    """`release` when certain, else `choices` (one edition for each size that fits), else
    `reasons` why nothing was found."""

    release: ReleaseMeta | None = None
    choices: list[ReleaseCandidate] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)


async def match_unknown_size(reference: ReleaseMeta, hints: DiscHints) -> IncompleteMatch:
    """Find the release of an album whose files do not tell how many tracks it has.

    Certain when every edition the files fit into has the same size, or when the files are
    a whole edition, and the track lengths agree. Otherwise the user has to choose, because
    a guessed size would give a made-up list of missing tracks.
    """
    budget = RequestBudget()
    pool, album_group, reason = await _editions_by_title(reference, budget)
    if reason:
        return IncompleteMatch(reasons=[reason])

    fitting = [s for s in pool if hints.fit(s.disc_tracks)]
    if not fitting and not hints.discs_known:
        fitting = [s for s in pool if hints.fit(s.disc_tracks, more_discs=True)]
    if not fitting:
        return IncompleteMatch(reasons=[_nothing_fits()])
    fitting.sort(
        key=lambda s: (
            reference.release_year is not None and _year(s.date) != reference.release_year,
            s.date or "9999",
            -s.score,
        )
    )
    by_size = _first_of_each_size(fitting)

    # A few files may be just as long as the single, so only the album itself counts as whole.
    whole = [
        s for s in fitting if s.track_count == len(reference.tracks) and s.group_id == album_group
    ]
    for s in (fitting if len(by_size) == 1 else whole)[:MAX_FETCHED_AFTER_BROWSE]:
        raw = await _lookup(s.id, budget)
        release = release_from_json(raw)
        sized = replace(reference, total_tracks=s.track_count)
        blocking, _ = _release_differences(release, raw, sized, incomplete=True)
        if not blocking:
            return IncompleteMatch(release=release)
    if len(by_size) == 1:
        return IncompleteMatch(
            reasons=[tr("Żadne wydanie w MusicBrainz nie zgadza się w pełni z albumem.")]
        )
    return IncompleteMatch(choices=_size_choices(by_size))


async def editions(
    reference: ReleaseMeta,
    hints: DiscHints,
    *,
    group_id: str | None = None,
    current_id: str | None = None,
) -> IncompleteMatch:
    """Editions the user may switch the album to: `choices`, else `reasons` why there are none.

    One edition (the oldest) for each size that the numbers of the files fit into. The sizes in
    the tags do not count, because they come from the edition stored before. `current_id`, the
    stored edition, is always on the list and stands for its size. `group_id` saves the search.
    """
    budget = RequestBudget()
    reason = None
    if group_id:
        pool = await _other_editions(group_id, [], budget)
    else:
        pool, _, reason = await _editions_by_title(reference, budget)

    numbers = replace(hints, discs=max(hints.at_least, default=1), totals={})
    fitting = [s for s in pool if numbers.fit(s.disc_tracks, more_discs=True)]
    by_size = _first_of_each_size(sorted(fitting, key=lambda s: s.date or "9999"))
    if current_id:
        current = next((s for s in pool if s.id == current_id), None)
        current = current or await _stored_edition(current_id, budget)
        if current:
            by_size[(current.track_count, current.disc_count)] = current
    if not by_size:
        return IncompleteMatch(reasons=[reason or _nothing_fits()])
    return IncompleteMatch(choices=_size_choices(by_size))


async def _stored_edition(mbid: str, budget: RequestBudget) -> _Summary | None:
    try:
        raw = await _lookup(mbid, budget)
    except fetch.FetchError as exc:
        if exc.status == 404:  # deleted from MusicBrainz: the user can still pick another one
            return None
        raise
    # A merged release answers with its new id, but the album still has the old one.
    return replace(_summary(raw), id=mbid)


def _nothing_fits() -> str:
    return tr("MusicBrainz nie ma wydania, do którego pasują numery tych utworów.")


def _first_of_each_size(pool: list[_Summary]) -> dict[tuple[int, int], _Summary]:
    by_size: dict[tuple[int, int], _Summary] = {}
    for s in pool:
        by_size.setdefault((s.track_count, s.disc_count), s)
    return by_size


def _size_choices(by_size: dict[tuple[int, int], _Summary]) -> list[ReleaseCandidate]:
    return [_candidate(by_size[size], []) for size in sorted(by_size)]


async def _editions_by_title(
    reference: ReleaseMeta, budget: RequestBudget
) -> tuple[list[_Summary], str | None, str | None]:
    """(editions with this title and artist, group of the album, reason when there are none)."""
    if not reference.album.strip() or not reference.album_artist.strip():
        return [], None, tr("Brak tytułu albumu lub wykonawcy do wyszukania.")
    same_title = [
        s for s in await _search(reference, budget) if _same_title(s.title, reference.album)
    ]
    pool = [s for s in same_title if _same_artist(reference.album_artist, s.credit)]
    if not pool:
        reason = (
            tr("MusicBrainz zna album o tym tytule, ale innego wykonawcy.")
            if same_title
            else tr("MusicBrainz nie zna tego albumu.")
        )
        return [], None, reason
    # The search gives only some editions; a single of the same title is another group.
    groups = Counter(s.group_id for s in pool if s.group_id)
    album_group = groups.most_common(1)[0][0] if groups else None
    if album_group:
        pool += await _other_editions(album_group, pool, budget)
    return pool, album_group, None


async def _search(reference: ReleaseMeta, budget: RequestBudget) -> list[_Summary]:
    query = (
        f'release:"{_escape_phrase(base_title(reference.album))}" '
        f'AND artist:"{_escape_phrase(reference.album_artist)}"'
    )
    data = await budget.get(
        f"{API_ROOT}/release", {"query": query, "limit": SEARCH_LIMIT}, kind="search"
    )
    return [_summary(r) for r in (data.get("releases") or []) if r.get("id")]


async def _other_editions(
    group_id: str, pool: list[_Summary], budget: RequestBudget
) -> list[_Summary]:
    """Releases of the group that are not in `pool` yet."""
    browse = await budget.get(
        f"{API_ROOT}/release",
        {"release-group": group_id, "inc": "media", "limit": BROWSE_LIMIT},
        kind="metadata",
    )
    known = {s.id for s in pool}
    credit = next((s.credit for s in pool if s.group_id == group_id), None)
    return [
        _summary(raw, group_id=group_id, credit=credit)
        for raw in browse.get("releases") or []
        if raw.get("id") and raw["id"] not in known
    ]


def is_mbid(text: str) -> bool:
    return _MBID_RE.fullmatch(text) is not None


async def fetch_release(mbid: str) -> ReleaseMeta:
    """One release with recordings (for refresh / completeness / chosen candidate)."""
    return release_from_json(await _lookup(mbid, RequestBudget(limit=1)))


async def _lookup(mbid: str, budget: RequestBudget) -> dict:
    if not is_mbid(mbid):
        raise ValueError(f"not a MusicBrainz id: {mbid!r}")
    return await budget.get(f"{API_ROOT}/release/{mbid}", {"inc": LOOKUP_INC}, kind="metadata")


def _not_found(fallback_source: Source, reason: str) -> MatchResult:
    return MatchResult(status="not_found", chosen=fallback_source, candidates=[], reasons=[reason])
