"""Shared data structures (contract, see ZADANIA.md section 4.1).

Changing anything here requires the coordinator's approval.
"""

from __future__ import annotations

import dataclasses
import types
import typing
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Literal

from app.i18n import N_, tr

# ---------------------------------------------------------------- enums


class Format(StrEnum):
    OPUS = "opus"
    M4A = "m4a"
    MP3 = "mp3"  # always V0


class LinkKind(StrEnum):
    YTM_ALBUM = "ytm_album"
    PLAYLIST = "playlist"
    VIDEO = "video"
    CHANNEL = "channel"


class AudioOrigin(StrEnum):
    OFFICIAL = "official"
    VIDEO = "video"
    CHAPTER = "chapter"


class LayoutMode(StrEnum):
    ALBUM = "album"
    SINGLE = "single"
    PLAYLIST = "playlist"


class Source(StrEnum):
    YTMUSIC = "ytmusic"
    DEEZER = "deezer"
    MUSICBRAINZ = "musicbrainz"
    ITUNES = "itunes"
    YOUTUBE = "youtube"
    USER = "user"
    COVERARTARCHIVE = "coverartarchive"  # cover source only


class JobState(StrEnum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    PROCESSING = "processing"
    TAGGING = "tagging"
    DONE = "done"
    ERROR = "error"
    CANCELLED = "cancelled"


class TrackState(StrEnum):
    QUEUED = "queued"
    DOWNLOADING = "downloading"
    DOWNLOADED = "downloaded"
    TAGGED = "tagged"
    DONE = "done"
    SKIPPED = "skipped"
    ERROR = "error"


# ---------------------------------------------------------------- error codes

# Error codes returned by worker processes as {"error": {"code", "message_pl", "detail"}}.
ERROR_MESSAGES_PL: dict[str, str] = {
    "bot_check": N_(
        "YouTube prosi o potwierdzenie, że nie jesteś botem. Spróbuj zaimportować cookies, "
        "zaktualizować yt-dlp albo włączyć tokeny PO (dlad pot on)."
    ),
    "http_403": N_(
        "YouTube odmówił dostępu (błąd 403). Zwykle pomaga aktualizacja yt-dlp, "
        "cookies albo tokeny PO (dlad pot on)."
    ),
    "geo": N_("Ta treść jest niedostępna w Twoim regionie."),
    "login_required": N_("Ta treść wymaga zalogowania. Zaimportuj cookies w Ustawieniach."),
    "no_js_runtime": N_(
        "Brak środowiska JavaScript (Deno) potrzebnego yt-dlp. "
        "Zobacz https://github.com/yt-dlp/yt-dlp/wiki/EJS"
    ),
    "no_ffmpeg": N_("Brak programu ffmpeg. Zainstaluj go: sudo pacman -S ffmpeg"),
    "no_space": N_("Za mało miejsca na dysku."),
    "rate_limited": N_("YouTube ogranicza liczbę zapytań (błąd 429). Kolejka wstrzymana."),
    "unavailable": N_("Film jest niedostępny lub został usunięty."),
    "folder_denied": N_("Brak dostępu do folderu. Dodaj go poleceniem: dlad folder add <ścieżka>"),
    "network": N_("Błąd sieci. Spróbuj ponownie później."),
    "cancelled": N_("Anulowano."),
    "worker_crashed": N_("Proces roboczy zakończył się nieoczekiwanie."),
    "unknown": N_("Nieznany błąd. Szczegóły w logu zadania."),
}


def error_message(code: str) -> str:
    """The message of an error code in the current language."""
    return tr(ERROR_MESSAGES_PL.get(code, ERROR_MESSAGES_PL["unknown"]))


ERROR_CODES: tuple[str, ...] = tuple(ERROR_MESSAGES_PL)

# Codes that trigger the queue brake (10 minutes).
BRAKE_CODES: frozenset[str] = frozenset({"bot_check", "rate_limited"})

# ---------------------------------------------------------------- naming templates

TEMPLATE_DEFAULT = "%(album_artist)s/%(album)s/%(disc_number&{}-|)s%(track_number)02d - %(title)s"
TEMPLATE_WITH_YEAR = (
    "%(album_artist)s/%(album)s%(release_year& ({})|)s/"
    "%(disc_number&{}-|)s%(track_number)02d - %(title)s"
)
TEMPLATE_FLAT = "%(album_artist)s - %(album)s/%(disc_number&{}-|)s%(track_number)02d %(title)s"
BUILTIN_TEMPLATES: dict[str, str] = {
    "default": TEMPLATE_DEFAULT,
    "with_year": TEMPLATE_WITH_YEAR,
    "flat": TEMPLATE_FLAT,
}
TEMPLATE_FIELDS: tuple[str, ...] = (
    "album_artist",
    "artist",
    "album",
    "release_year",
    "disc_number",
    "track_number",
    "title",
)
VARIOUS_ARTISTS = "Various Artists"
SINGLES_FOLDER = "Single"
# By interface language; which one a library has: app/playlists.py.
PLAYLISTS_FOLDERS = {"pl": "Playlisty", "en": "Playlists"}
# The one PathResult problem about the folder, not the file; download.js compares the same text.
FOLDER_CHARS_PROBLEM = N_("zamieniono niedozwolone znaki w nazwie folderu")

# ---------------------------------------------------------------- metadata


@dataclass
class TrackMeta:
    key: str  # "<video_id>" or "<video_id>#c<n>" for a chapter
    video_id: str
    chapter_index: int | None
    title: str
    artist: str
    duration_s: float | None
    track_number: int | None
    disc_number: int | None  # set only when total_discs > 1
    mb_recording_id: str | None = None  # app database only, never in tags
    origin: AudioOrigin = AudioOrigin.OFFICIAL
    original_video_id: str | None = None  # pasted video when a different audio was chosen
    chapter_start_s: float | None = None
    chapter_end_s: float | None = None
    sponsorblock_cut_s: float = 0.0
    playlist_position: int | None = None
    release: ReleaseMeta | None = None  # playlists: the real album of the track
    selected: bool = True
    name_override: str | None = None


@dataclass
class ReleaseMeta:
    album: str
    album_artist: str
    release_year: int | None
    total_tracks: int
    total_discs: int
    compilation: bool
    mb_release_id: str | None  # app database only, never in tags
    mb_release_group_id: str | None  # same
    tracks: list[TrackMeta]
    cover_url: str | None = None  # source URL; reaches the browser only via covers.py
    # Intentionally no genre, label, full date or ISRC: files carry basic tags only.


@dataclass
class BasicTags:
    """Exactly the tag fields written to audio files (plus cover and ReplayGain)."""

    title: str
    artist: str
    album: str
    album_artist: str
    track_number: int | None
    total_tracks: int | None
    disc_number: int | None  # only when total_discs > 1
    total_discs: int | None  # only when > 1
    release_year: int | None
    compilation: bool = False


@dataclass
class ReleaseCandidate:
    source: Source
    ref: str  # MusicBrainz release MBID or Deezer album id
    album: str
    album_artist: str
    release_year: int | None
    total_tracks: int
    total_discs: int
    differences: list[str]  # Polish, e.g. "2 utwory więcej"


@dataclass
class MatchResult:
    status: Literal["confident", "uncertain", "not_found", "pending"]
    chosen: Source
    candidates: list[ReleaseCandidate]
    reasons: list[str]  # Polish, for the UI


@dataclass
class IssueAction:
    id: str
    label: str


@dataclass
class Issue:
    id: str
    kind: Literal[
        "audio_match", "release_match", "mismatch", "collision", "duplicate", "cover_low_res"
    ]
    message: str
    actions: list[IssueAction]
    track_key: str | None = None
    resolved: str | None = None  # id of the chosen action


@dataclass
class CoverCandidate:
    id: str
    source: Source
    width: int
    height: int
    thumb_url: str  # always an app server URL
    full_url: str  # always an app server URL


@dataclass
class PathResult:
    rel_path: str  # relative to target root, with extension
    problems: list[str]  # Polish, e.g. "skrócono tytuł"
    collision: bool


@dataclass
class Preview:
    id: str
    url: str
    kind: LinkKind
    layout: LayoutMode
    release: ReleaseMeta | None  # None for playlists
    playlist_name: str | None
    tracks: list[TrackMeta]
    match: MatchResult
    sources: dict[Source, dict]  # raw summary of each source, for comparison
    source_status: dict[Source, Literal["pending", "ok", "empty", "error"]]
    covers: list[CoverCandidate]
    chosen_cover: str | None
    issues: list[Issue]
    auto_ready: bool  # MusicBrainz finished (also with error) and no unresolved issues
    paths: dict[str, PathResult]  # track_key -> naming result
    folder_override: str | None
    full_info_path: str | None  # full extraction of a single video
    full_info_fetched_at: float | None
    created_at: float


@dataclass
class JobSpec:
    preview_id: str
    preset_id: str
    format: Format
    target_root: str  # one of the allowed folders
    template: str  # already resolved (preset or global)
    collision_policy: Literal["skip", "overwrite", "number"]
    sponsorblock: list[str] | None  # categories or None (disabled)
    replaygain: bool
    ydl_extra: dict  # already filtered by the whitelist
    selected_keys: list[str]


@dataclass
class ProgressEvent:
    job_id: str
    track_key: str | None
    stage: str  # "download" | "postprocess" | "tag" | "replaygain" | "move"
    percent: float | None
    speed_bps: float | None
    eta_s: float | None
    message: str | None


# ---------------------------------------------------------------- serialization


def to_dict(obj: Any) -> Any:
    """Convert dataclasses/enums (recursively) into JSON-compatible values."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        return {f.name: to_dict(getattr(obj, f.name)) for f in dataclasses.fields(obj)}
    if isinstance(obj, StrEnum):
        return obj.value
    if isinstance(obj, dict):
        return {(k.value if isinstance(k, StrEnum) else k): to_dict(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_dict(v) for v in obj]
    return obj


_HINTS_CACHE: dict[type, dict[str, Any]] = {}


def _hints(cls: type) -> dict[str, Any]:
    hints = _HINTS_CACHE.get(cls)
    if hints is None:
        hints = typing.get_type_hints(cls, globalns=globals())
        _HINTS_CACHE[cls] = hints
    return hints


def _convert(tp: Any, value: Any) -> Any:
    if value is None:
        return None
    origin = typing.get_origin(tp)
    if origin in (typing.Union, types.UnionType):
        args = [a for a in typing.get_args(tp) if a is not type(None)]
        if len(args) == 1:
            return _convert(args[0], value)
        return value
    if origin is Literal or tp is Any:
        return value
    if origin is list:
        (inner,) = typing.get_args(tp) or (Any,)
        return [_convert(inner, v) for v in value]
    if origin is dict:
        kt, vt = typing.get_args(tp) or (Any, Any)
        return {_convert(kt, k): _convert(vt, v) for k, v in value.items()}
    if isinstance(tp, type):
        if dataclasses.is_dataclass(tp):
            return from_dict(tp, value)
        if issubclass(tp, StrEnum):
            return tp(value)
    return value


def from_dict[T](cls: type[T], data: dict) -> T:
    """Build a dataclass (recursively) from a dict produced by `to_dict`.

    Unknown keys are ignored; missing keys with defaults take the default.
    """
    hints = _hints(cls)
    kwargs: dict[str, Any] = {}
    for f in dataclasses.fields(cls):  # type: ignore[arg-type]
        if f.name in data:
            kwargs[f.name] = _convert(hints[f.name], data[f.name])
    return cls(**kwargs)


def error_dict(code: str, detail: str | None = None, message_pl: str | None = None) -> dict:
    """Standard error payload used by workers and the API."""
    if code not in ERROR_MESSAGES_PL:
        code = "unknown"
    return {
        "error": {
            "code": code,
            "message_pl": message_pl or error_message(code),
            "detail": detail,
        }
    }


__all__ = [name for name in globals() if not name.startswith("_")] + ["field"]
