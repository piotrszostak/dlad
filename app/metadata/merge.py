"""Merging basic fields from several sources (T14). Priority: MusicBrainz -> Deezer -> YT Music.

Only basic fields are merged (album, album artist, year, track/disc numbers and counts,
compilation, track titles and artists); durations always stay those of the YouTube audio.

Track keys of the result are those of the YT Music release (video ids). Tracks of other
sources ("deezer:<id>", "mb:<id>") are joined to them by position and duration (±3 s),
then by title; a YouTube track without a counterpart keeps its own data.

Per field the sources are used as follows:
- release fields: MusicBrainz (only when `match.chosen` is MUSICBRAINZ, i.e. confident or
  chosen by the user) -> Deezer -> YT Music; YT Music never knows the disc split,
- track title and artist: MusicBrainz -> YT Music (Deezer titles are not used),
- track and disc numbers: MusicBrainz -> Deezer -> YT Music,
- mb_recording_id: MusicBrainz only.
"""

from __future__ import annotations

import copy
import re
import unicodedata
from typing import Any

from app.metadata.musicbrainz import lengths_match
from app.models import MatchResult, ReleaseMeta, Source, TrackMeta

RELEASE_FIELDS = ("album", "album_artist", "release_year", "total_tracks", "total_discs")
IMPORTANT_FIELDS = ("album", "album_artist", "release_year", "total_tracks")


def normalize(value: Any) -> str:
    """Comparison form: case, accents, punctuation and spacing do not count."""
    text = unicodedata.normalize("NFKD", str(value if value is not None else "")).casefold()
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(re.sub(r"[\W_]+", " ", text).split())


def _priority(sources: dict[Source, ReleaseMeta | None], match: MatchResult) -> list[Source]:
    order: list[Source] = []
    if match.chosen is Source.MUSICBRAINZ:
        order.append(Source.MUSICBRAINZ)
    order += [Source.DEEZER, Source.YTMUSIC]
    return [s for s in order if sources.get(s) is not None]


def _flat_index(release: ReleaseMeta, track: TrackMeta, fallback: int) -> int:
    """0-based position of a YouTube track in the album (its number when known)."""
    number = track.track_number
    if isinstance(number, int) and number > 0 and release.total_discs <= 1:
        return number - 1
    return fallback


def _close(a: float | None, b: float | None) -> bool:
    return lengths_match(a, b)


def _audio_len(track: TrackMeta) -> float | None:
    if track.duration_s is None:
        return None
    return track.duration_s - (track.sponsorblock_cut_s or 0.0)


def align(base: ReleaseMeta, other: ReleaseMeta) -> dict[str, TrackMeta]:
    """Base track key -> matching track of `other` (by position and duration, then title)."""
    result: dict[str, TrackMeta] = {}
    used: set[int] = set()
    pending: list[TrackMeta] = []
    for i, track in enumerate(base.tracks):
        pos = _flat_index(base, track, i)
        if 0 <= pos < len(other.tracks) and pos not in used:
            if _close(other.tracks[pos].duration_s, _audio_len(track)):
                result[track.key] = other.tracks[pos]
                used.add(pos)
                continue
        pending.append(track)
    for track in pending:
        best: int | None = None
        for j, cand in enumerate(other.tracks):
            if j in used or normalize(cand.title) != normalize(track.title):
                continue
            if _close(cand.duration_s, _audio_len(track)):
                best = j
                break
        if best is not None:
            result[track.key] = other.tracks[best]
            used.add(best)
    return result


def _value_differs(field: str, a: Any, b: Any) -> bool:
    if a is None or b is None:
        return False
    if field in ("album", "album_artist", "title"):
        return normalize(a) != normalize(b)
    return a != b


def merge(
    sources: dict[Source, ReleaseMeta | None], match: MatchResult
) -> tuple[ReleaseMeta | None, list[dict]]:
    """Merged release and a list of mismatches.

    Mismatch: {"field": str, "track_key": str|None, "values": {source: value}, "chosen": source}
    (`values` keys are Source values; only sources that took part in the merge are listed).
    """
    order = _priority(sources, match)
    if not order:
        return None, []
    releases: dict[Source, ReleaseMeta] = {s: sources[s] for s in order}  # type: ignore[misc]
    base_source = Source.YTMUSIC if Source.YTMUSIC in releases else order[0]
    base = releases[base_source]
    first = releases[order[0]]

    merged = ReleaseMeta(
        album=first.album,
        album_artist=first.album_artist,
        release_year=next(
            (releases[s].release_year for s in order if releases[s].release_year is not None),
            None,
        ),
        total_tracks=first.total_tracks or base.total_tracks,
        total_discs=first.total_discs or 1,
        compilation=first.compilation,
        mb_release_id=first.mb_release_id if order[0] is Source.MUSICBRAINZ else None,
        mb_release_group_id=first.mb_release_group_id if order[0] is Source.MUSICBRAINZ else None,
        tracks=[],
        cover_url=next(
            (r.cover_url for r in (releases.get(Source.DEEZER), base) if r and r.cover_url), None
        ),
    )

    mismatches: list[dict] = []
    for name in RELEASE_FIELDS:
        values = {
            s.value: getattr(r, name)
            for s, r in releases.items()
            if not (name == "total_discs" and s is Source.YTMUSIC)
        }
        chosen_value = getattr(merged, name)
        if any(_value_differs(name, v, chosen_value) for v in values.values()):
            chosen = next(
                (s for s in order if getattr(releases[s], name) == chosen_value), order[0]
            )
            mismatches.append(
                {"field": name, "track_key": None, "values": values, "chosen": chosen.value}
            )

    joined = {s: align(base, r) for s, r in releases.items() if s is not base_source}
    for track in base.tracks:
        out = copy.deepcopy(track)
        out.release = None
        mb = joined.get(Source.MUSICBRAINZ, {}).get(track.key)
        if base_source is Source.MUSICBRAINZ:
            mb = track
        title_sources: list[tuple[Source, TrackMeta]] = []
        if mb is not None:
            title_sources.append((Source.MUSICBRAINZ, mb))
        if base_source is Source.YTMUSIC:
            title_sources.append((Source.YTMUSIC, track))
        elif base_source is Source.DEEZER:
            title_sources.append((Source.DEEZER, track))
        if title_sources:
            out.title = title_sources[0][1].title or out.title
            out.artist = title_sources[0][1].artist or out.artist
        if mb is not None:
            out.mb_recording_id = mb.mb_recording_id
        values = {s.value: t.title for s, t in title_sources}
        dz = joined.get(Source.DEEZER, {}).get(track.key)
        if dz is not None:
            values.setdefault(Source.DEEZER.value, dz.title)
        if len({normalize(v) for v in values.values()}) > 1:
            mismatches.append(
                {
                    "field": "title",
                    "track_key": track.key,
                    "values": values,
                    "chosen": title_sources[0][0].value,
                }
            )
        # Numbers: the first source (priority order) that has this track.
        numbered: TrackMeta | None = None
        for s in order:
            if s is base_source:
                numbered = track
                break
            numbered = joined.get(s, {}).get(track.key)
            if numbered is not None:
                break
        if numbered is not None and numbered is not track:
            out.track_number = numbered.track_number
            out.disc_number = numbered.disc_number
        out.disc_number = out.disc_number if merged.total_discs > 1 else None
        merged.tracks.append(out)
    return merged, mismatches


def _is_reissue_year(mismatch: dict) -> bool:
    """MusicBrainz gives the year of the first release, the others that of a reissue."""
    if mismatch["field"] != "release_year" or mismatch["chosen"] != Source.MUSICBRAINZ.value:
        return False
    years = [y for y in mismatch["values"].values() if y is not None]
    return mismatch["values"][Source.MUSICBRAINZ.value] == min(years)


def important(mismatches: list[dict]) -> list[dict]:
    """Release-level mismatches worth an issue (album, album artist, year, track count)."""
    return [
        m
        for m in mismatches
        if m["track_key"] is None and m["field"] in IMPORTANT_FIELDS and not _is_reissue_year(m)
    ]
