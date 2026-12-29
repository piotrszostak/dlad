"""File naming with yt-dlp templates (T03). Runs ONLY in the helper process.

Imports yt_dlp, so the server process must never import this module; it is
called through `pool.helper("naming.build_paths", payload)`.

yt-dlp API checked in the installed source, yt-dlp 2026.12.06, on 2026-12-08:
- `YoutubeDL.evaluate_outtmpl(outtmpl, info_dict, sanitize=False)` (YoutubeDL.py),
- `yt_dlp.utils.sanitize_filename(s, restricted=False, is_id=NO_DEFAULT)` replaces
  `"*:<>?|/\\` with full-width look-alikes and drops control characters,
- `yt_dlp.utils.sanitize_path(s, force=True)` applies the `windowsfilenames` rules
  per path part (invalid characters, trailing dots and spaces).
yt-dlp has no check for reserved Windows names (CON, NUL, COM1, ...), so that rule
is implemented here. The key regex of output templates is `[^)]*`, so a `)` inside
`%(field&replacement|default)s` (TEMPLATE_WITH_YEAR uses ` ({})`) is not supported by
yt-dlp; `_protect_template` swaps such parentheses for private-use characters before
evaluation and restores them afterwards.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal

from yt_dlp import YoutubeDL
from yt_dlp.utils import sanitize_filename, sanitize_path

from app import i18n
from app.i18n import N_, tr
from app.models import (
    FOLDER_CHARS_PROBLEM,
    PLAYLISTS_FOLDERS,
    SINGLES_FOLDER,
    VARIOUS_ARTISTS,
    LayoutMode,
    PathResult,
    ReleaseMeta,
    TrackMeta,
)

MAX_COMPONENT_BYTES = 255
MAX_REL_PATH_CHARS = 200

_OPEN = ""
_CLOSE = ""
_PRIVATE_RE = re.compile(f"[{_OPEN}{_CLOSE}]")
_WS_RE = re.compile(r"\s+")
# Names only, tags keep the dots (user decision 2026-12-13, docs/decyzje.md):
# 3+ dots become "…" so the Windows trailing-dot strip cannot empty a title.
_DOTS_RE = re.compile(r"\.{3,}")
_ELLIPSIS = "\u2026"
_RESERVED = frozenset(
    {"CON", "PRN", "AUX", "NUL", "CONIN$", "CONOUT$"}
    | {f"{dev}{n}" for dev in ("COM", "LPT") for n in (*"0123456789", "¹", "²", "³")}
)
# "A feat. B", "A ft. B", "A (feat. B)", "A featuring B", "A, B" -> "A"
_FEAT_SPLIT_RE = re.compile(r"\s*[(\[]?\s*\b(?:feat\.?|ft\.?|featuring)\s+|\s*,\s+", re.IGNORECASE)
# First pass shortens each field down to this many characters, the second down to 1.
_SHRINK_MIN_LENGTHS = (20, 1)
_MAX_NUMBER_SUFFIX = 999
_SINGLE_FALLBACK_PROBLEM = N_("brak danych albumu, zapisano jak singiel")

_ydl: YoutubeDL | None = None


def _get_ydl() -> YoutubeDL:
    global _ydl
    if _ydl is None:
        _ydl = YoutubeDL({"quiet": True, "no_warnings": True, "outtmpl_na_placeholder": ""})
    return _ydl


# ---------------------------------------------------------------- public API


def build_paths(
    *,
    layout: LayoutMode,
    release: ReleaseMeta | None,
    tracks: list[TrackMeta],
    template: str,
    ext: str,
    playlist_name: str | None,
    folder_override: str | None,
    existing: set[str],
    collision_policy: Literal["skip", "overwrite", "number"] = "skip",
    existing_folder: str | None = None,
    playlists_folder: str | None = None,
    playlist_total: int | None = None,
) -> dict[str, PathResult]:
    """Relative target paths for `tracks` (key -> PathResult).

    "number": picks a free "… (2).ext" name within the length limits.
    SINGLE: album_artist = first artist of the track; PLAYLIST: fixed layout,
    number = playlist_position.
    existing_folder: folder of the album already in the library, relative to the root; used
    exactly as it is (it may have a name dlad would not create). folder_override wins.
    playlists_folder: PLAYLIST only, see playlists.folder(); default: in the current language.
    playlist_total: PLAYLIST only, length of the whole playlist when `tracks` is a part of it, so
    that the numbers have the same width; default: the number of `tracks`.

    Collisions are compared case-insensitively (after NFC), because the library
    may live on (or be copied to) Windows/macOS file systems. Two tracks of the
    same call that end up with the same path also count as a collision.
    """
    taken_existing = {_collision_key(p) for p in existing}
    taken_batch: set[str] = set()
    width = max(2, len(str(playlist_total or len(tracks))))
    results: dict[str, PathResult] = {}
    for index, track in enumerate(tracks):
        plan = _plan_for(
            layout=LayoutMode(layout),
            release=release,
            track=track,
            index=index,
            template=template,
            playlist_name=playlist_name,
            folder_override=folder_override,
            playlist_width=width,
            ext=ext,
            existing_folder=existing_folder,
            playlists_folder=playlists_folder,
        )
        results[track.key] = _resolve(plan, ext, taken_existing, taken_batch, collision_policy)
    return results


def preview_template(template: str) -> list[str]:
    """Examples for the settings screen: 1-disc album, 2-disc album, album without year.

    Paths are shown without an extension (the format depends on the preset).
    Raises ValueError (Polish message) for a template yt-dlp cannot evaluate.
    """
    examples: list[str] = []
    for year, discs, disc in ((2024, 1, None), (2024, 2, 2), (None, 1, None)):
        track = TrackMeta(
            key="example",
            video_id="example",
            chapter_index=None,
            title=tr("Tytuł utworu"),
            artist=tr("Wykonawca"),
            duration_s=None,
            track_number=1,
            disc_number=disc,
        )
        release = ReleaseMeta(
            album="Album",
            album_artist=tr("Wykonawca"),
            release_year=year,
            total_tracks=10,
            total_discs=discs,
            compilation=False,
            mb_release_id=None,
            mb_release_group_id=None,
            tracks=[track],
        )
        plan = _plan_for(
            layout=LayoutMode.ALBUM,
            release=release,
            track=track,
            index=0,
            template=template,
            playlist_name=None,
            folder_override=None,
            playlist_width=2,
            ext="",
        )
        examples.append(_fit(plan, "", "").rel_path)
    return examples


def sanitize_component(text: str) -> str:
    """Windows-safe single path component (yt-dlp rules, byte limit)."""
    component, _reserved = _clean_component(_clean_value(text))
    return _truncate_bytes(component, MAX_COMPONENT_BYTES) or "_"


# ---------------------------------------------------------------- planning


@dataclass
class _Plan:
    template: str  # protected (see _protect_template)
    values: dict[str, str | int | None]
    shrink_order: list[str]  # fields to shorten, in this order
    shrink_labels: dict[str, str]  # field -> Polish problem text
    problems: list[str] = field(default_factory=list)
    folder: str = ""  # existing folder put before the rendered name, never cleaned


def _plan_for(
    *,
    layout: LayoutMode,
    release: ReleaseMeta | None,
    track: TrackMeta,
    index: int,
    template: str,
    playlist_name: str | None,
    folder_override: str | None,
    playlist_width: int,
    ext: str,
    existing_folder: str | None = None,
    playlists_folder: str | None = None,
) -> _Plan:
    problems: list[str] = []
    if layout is LayoutMode.ALBUM:
        release = release or track.release
        if release is None:
            layout = LayoutMode.SINGLE
            problems.append(tr(_SINGLE_FALLBACK_PROBLEM))

    values: dict[str, str | int | None]
    if layout is LayoutMode.ALBUM:
        assert release is not None
        template_text = template
        values = {
            "album_artist": release.album_artist
            or (VARIOUS_ARTISTS if release.compilation else first_artist(track.artist)),
            "artist": track.artist,
            "album": release.album,
            "release_year": _positive(release.release_year),
            "disc_number": _positive(track.disc_number) if release.total_discs > 1 else None,
            "track_number": _album_track_number(release, track, index),
            "title": track.title,
        }
        order = ["title", "album", "album_artist", "artist"]
        labels = {"album": tr("skrócono nazwę albumu")}
    elif layout is LayoutMode.SINGLE:
        artist = first_artist(track.artist)
        template_text = f"%(album_artist)s/{_escape_literal(SINGLES_FOLDER)}/%(title)s"
        values = {
            "album_artist": artist,
            "artist": artist,
            "album": track.title,
            "release_year": None,
            "disc_number": None,
            "track_number": None,
            "title": track.title,
        }
        order = ["title", "album_artist"]
        labels = {}
    else:
        template_text = (
            f"{_escape_literal(playlists_folder or PLAYLISTS_FOLDERS[i18n.current()])}/%(playlist)s/"
            f"%(track_number)0{playlist_width}d - %(artist)s - %(title)s"
        )
        values = {
            "playlist": playlist_name or tr("Playlista"),
            "artist": track.artist,
            "track_number": _positive(track.playlist_position) or index + 1,
            "title": track.title,
        }
        order = ["title", "playlist", "artist"]
        labels = {"playlist": tr("skrócono nazwę playlisty")}

    labels = {
        "title": tr("skrócono tytuł"),
        "album_artist": tr("skrócono nazwę wykonawcy"),
        "artist": tr("skrócono nazwę wykonawcy utworu"),
        **labels,
    }
    protected, slashes = _protect_template(template_text)
    dir_part = protected[: slashes[-1]] if slashes else ""
    file_part = protected[slashes[-1] + 1 :] if slashes else protected

    override = _strip_ext(track.name_override, ext) if track.name_override else ""
    # A name that cleans down to nothing ("..", ".opus") would drop the file name
    # component and leave the file next to the album folder: treat it as no override.
    if _clean_value(override).strip(". "):
        file_part = "%(_name)s"
        values["_name"] = override
        order = ["_name", *[f for f in order if f != "title"]]
        labels["_name"] = tr("skrócono nazwę pliku")

    dirs = _override_dirs(folder_override)
    if dirs:
        dir_fields = [f"_dir{i}" for i in range(len(dirs))]
        values.update(zip(dir_fields, dirs, strict=True))
        dir_part = "/".join(f"%({f})s" for f in dir_fields)
        first, last, middle = dir_fields[0], dir_fields[-1], dir_fields[1:-1]
        name_field = order[0]
        order = [name_field, last, *([first] if first != last else []), *middle]
        labels[last] = tr("skrócono nazwę folderu albumu")
        labels[first] = labels[last] if first == last else tr("skrócono nazwę folderu wykonawcy")
        for f in middle:
            labels[f] = tr("skrócono nazwę folderu")
    folder = existing_folder if existing_folder and not dirs else ""
    if folder:
        dir_part = ""

    cleaned: dict[str, str | int | None] = {}
    file_changed = dirs_changed = False
    for name, value in values.items():
        if isinstance(value, str):
            clean = _clean_value(value)
            if clean != _normalize(value):  # a field outside the template changes nothing on disk
                file_changed |= _uses_field(file_part, name)
                dirs_changed |= _uses_field(dir_part, name)
            cleaned[name] = clean
        else:
            cleaned[name] = value
    _add_chars_problems(problems, file_changed, dirs_changed)

    full = f"{dir_part}/{file_part}" if dir_part else file_part
    return _Plan(full, cleaned, order, labels, problems, folder)


def _uses_field(template: str, name: str) -> bool:
    return re.search(rf"%\([^)]*\b{re.escape(name)}\b", template) is not None


def _add_chars_problems(problems: list[str], file_changed: bool, dirs_changed: bool) -> None:
    """The folder has its own text: it is the same for every track, so it is shown once."""
    for changed, text in (
        (file_changed, tr("zamieniono niedozwolone znaki")),
        (dirs_changed, tr(FOLDER_CHARS_PROBLEM)),
    ):
        if changed and text not in problems:
            problems.append(text)


def first_artist(artist: str) -> str:
    """First performer: "A feat. B" -> "A", "A, B" -> "A"."""
    head = _FEAT_SPLIT_RE.split(artist.strip(), maxsplit=1)[0].strip()
    return head or artist.strip()


def _album_track_number(release: ReleaseMeta, track: TrackMeta, index: int) -> int:
    number = _positive(track.track_number)
    if number is not None:
        return number
    for pos, other in enumerate(release.tracks, start=1):
        if other.key == track.key:
            return pos
    return index + 1


def _positive(value: int | None) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


def _override_dirs(folder_override: str | None) -> list[str]:
    if not folder_override:
        return []
    parts = re.split(r"[/\\]", folder_override)
    return [p for p in parts if p.strip() not in ("", ".", "..")]


def _strip_ext(name: str, ext: str) -> str:
    """User-typed file name without our extension ("Song.opus" -> "Song")."""
    if ext and name.lower().endswith(f".{ext.lower()}"):
        return name[: -len(ext) - 1]
    return name


def _escape_literal(text: str) -> str:
    return text.replace("%", "%%")


def _protect_template(template: str) -> tuple[str, list[int]]:
    """Swap parentheses inside `%(...)` keys for private-use characters.

    Returns the protected template and the offsets of top-level "/" (outside keys).
    A key without a matching ")" is left as is (yt-dlp reports it).
    """
    out: list[str] = []
    slashes: list[int] = []
    i, n = 0, len(template)
    while i < n:
        if template.startswith("%%", i):
            out.append("%%")
            i += 2
            continue
        if template.startswith("%(", i):
            depth, j = 1, i + 2
            while j < n and depth:
                depth += {"(": 1, ")": -1}.get(template[j], 0)
                j += 1
            if depth == 0:
                key = template[i + 2 : j - 1]
                out.append("%(" + key.replace("(", _OPEN).replace(")", _CLOSE) + ")")
                i = j
                continue
        if template[i] == "/":
            slashes.append(sum(map(len, out)))
        out.append(template[i])
        i += 1
    return "".join(out), slashes


# ---------------------------------------------------------------- cleaning


def _normalize(text: str) -> str:
    text = _DOTS_RE.sub(_ELLIPSIS, unicodedata.normalize("NFC", text))
    return _WS_RE.sub(" ", text).strip()


def _clean_value(text: str) -> str:
    """Field value safe to put inside one path component ("/" never splits)."""
    text = _PRIVATE_RE.sub("", _normalize(text))
    return _WS_RE.sub(" ", sanitize_filename(text)).strip()


def _clean_component(component: str) -> tuple[str, bool]:
    """Windows rules for one path component; returns (component, reserved_name_fixed)."""
    text = sanitize_filename(_DOTS_RE.sub(_ELLIPSIS, component)) if component else ""
    text = text.strip().strip(".").rstrip(" .")
    if not text:
        return "_", False
    # Safety net with yt-dlp's own `windowsfilenames` rules (no-op after the strip above).
    text = sanitize_path(text, force=True)
    base = text.split(".", 1)[0].rstrip(" ")
    if base.upper() in _RESERVED:
        return base + "_" + text[len(base) :], True
    return text, False


def _truncate_bytes(text: str, limit: int) -> str:
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text
    return data[:limit].decode("utf-8", errors="ignore").rstrip(" .")


def _collision_key(path: str) -> str:
    return unicodedata.normalize("NFC", path.replace("\\", "/")).casefold()


# ---------------------------------------------------------------- rendering and fitting


@dataclass
class _Rendered:
    parts: list[str]
    file_changed: bool
    dirs_changed: bool
    reserved: bool


@dataclass
class _Fitted:
    rel_path: str
    problems: list[str]


def _render(plan: _Plan, values: dict[str, str | int | None], suffix: str, ext: str) -> _Rendered:
    try:
        raw = _get_ydl().evaluate_outtmpl(plan.template, dict(values))
    except (ValueError, KeyError, TypeError, IndexError) as exc:
        raise ValueError(tr("Błędny szablon nazwy: {exc}", exc=exc)) from exc
    raw = raw.replace(_OPEN, "(").replace(_CLOSE, ")")
    pieces = [p for p in raw.split("/") if p.strip() not in ("", ".", "..")] or ["_"]
    parts: list[str] = []
    reserved = False
    changed: list[bool] = []
    for piece in pieces:
        clean, fixed = _clean_component(piece)
        reserved |= fixed
        changed.append(not fixed and clean != _normalize(piece))
        parts.append(clean)
    parts[-1] += suffix + (f".{ext}" if ext else "")
    if plan.folder:
        parts = [*plan.folder.split("/"), *parts]
    return _Rendered(parts, changed[-1], any(changed[:-1]), reserved)


def _excess(parts: list[str]) -> int:
    over_bytes = sum(max(0, len(p.encode("utf-8")) - MAX_COMPONENT_BYTES) for p in parts)
    over_chars = max(0, len("/".join(parts)) - MAX_REL_PATH_CHARS)
    return over_bytes + over_chars


def _cut(text: str, length: int) -> str:
    return text[:length].rstrip(" .") or text[:1]


def _fit(plan: _Plan, suffix: str, ext: str) -> _Fitted:
    """Render the plan, shortening fields in `shrink_order` until the limits hold."""
    values = dict(plan.values)

    def excess_with(name: str, length: int) -> int:
        trial = {**values, name: _cut(str(plan.values[name]), length)}
        return _excess(_render(plan, trial, suffix, ext).parts)

    shortened: list[str] = []
    current = _excess(_render(plan, values, suffix, ext).parts)
    for min_len in _SHRINK_MIN_LENGTHS:
        for name in plan.shrink_order:
            value = values.get(name)
            if current == 0:
                break
            if not isinstance(value, str) or len(value) <= min_len:
                continue
            at_min = excess_with(name, min_len)
            if at_min >= current:
                continue  # the field is not in an over-limit part
            length = min_len
            if at_min == 0:
                length = _largest(min_len, len(value) - 1, lambda n, f=name: excess_with(f, n) == 0)
            values[name] = _cut(str(plan.values[name]), length)
            current = excess_with(name, length)
            if name not in shortened:
                shortened.append(name)

    rendered = _render(plan, values, suffix, ext)
    problems = list(plan.problems)
    _add_chars_problems(problems, rendered.file_changed, rendered.dirs_changed)
    if rendered.reserved:
        problems.append(tr("zmieniono nazwę zarezerwowaną w Windows"))
    for name in shortened:
        label = plan.shrink_labels.get(name, tr("skrócono nazwę"))
        if label not in problems:
            problems.append(label)
    parts = rendered.parts
    if _excess(parts):
        parts = _force_fit(parts, len(suffix) + (len(ext) + 1 if ext else 0))
        problems.append(tr("ścieżka za długa, skrócono ją na siłę"))
    return _Fitted("/".join(parts), problems)


def _largest(lo: int, hi: int, ok: Callable[[int], bool]) -> int:
    """Largest n in [lo, hi] with ok(n), given ok(lo) and ok monotonic (true below a bound)."""
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if ok(mid):
            lo = mid
        else:
            hi = mid - 1
    return lo


def _force_fit(parts: list[str], tail_len: int) -> list[str]:
    """Last resort: hard-truncate parts, keeping the number suffix and the extension."""
    parts = list(parts)
    stem, tail = parts[-1][: len(parts[-1]) - tail_len], parts[-1][len(parts[-1]) - tail_len :]
    tail_bytes = len(tail.encode("utf-8"))
    stem = _truncate_bytes(stem, MAX_COMPONENT_BYTES - tail_bytes) or "_"
    dirs = [_truncate_bytes(d, MAX_COMPONENT_BYTES) or "_" for d in parts[:-1]]
    over = len("/".join([*dirs, stem + tail])) - MAX_REL_PATH_CHARS
    if over > 0:
        keep = max(1, len(stem) - over)
        over -= len(stem) - keep
        stem = _cut(stem, keep)
    for i, d in enumerate(dirs):
        if over <= 0:
            break
        keep = max(1, len(d) - over)
        over -= len(d) - keep
        dirs[i] = _cut(d, keep)
    return [*dirs, stem + tail]


def _resolve(
    plan: _Plan,
    ext: str,
    taken_existing: set[str],
    taken_batch: set[str],
    policy: str,
) -> PathResult:
    fitted = _fit(plan, "", ext)
    key = _collision_key(fitted.rel_path)
    clash_existing = key in taken_existing
    clash_batch = key in taken_batch
    if (clash_existing or clash_batch) and policy == "number":
        for number in range(2, _MAX_NUMBER_SUFFIX + 1):
            candidate = _fit(plan, f" ({number})", ext)
            candidate_key = _collision_key(candidate.rel_path)
            if candidate_key not in taken_existing and candidate_key not in taken_batch:
                taken_batch.add(candidate_key)
                problems = [
                    *candidate.problems,
                    tr("plik już istnieje, dodano numer ({number})", number=number),
                ]
                return PathResult(candidate.rel_path, problems, collision=False)
    taken_batch.add(key)
    problems = list(fitted.problems)
    if clash_existing:
        problems.append(tr("plik już istnieje"))
    elif clash_batch:
        problems.append(tr("ta sama nazwa co inny utwór z tej listy"))
    return PathResult(fitted.rel_path, problems, collision=clash_existing or clash_batch)
