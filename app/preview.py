"""Incremental preview, metadata merge, "Do sprawdzenia" issues (T14).

Storage helpers (store/load) are part of the contract: JobManager (T13) reads
previews through `load_preview`.

API shapes (contract, coordinator):
- GET /preview/{id} and SSE "preview.updated" data: models.to_dict(Preview).
- POST /preview {"url"} -> 202 {"id"}; channel link -> 409 {"code": "is_channel"};
  bad link -> 400 {"code": "bad_link", "message_pl"}.
- PATCH /preview/{id} body, every key optional -> 200 to_dict(Preview):
    {"release": {"album": str, "album_artist": str, "release_year": int|None},
     "selected": {track_key: bool},
     "names": {track_key: str|None},        # file name without extension; None = automatic
     "folder": str|None,                    # album folder relative to target; None = automatic
     "issue": {"id": str, "action": str, "value": Any},   # resolve an Issue with an action id
     "cover": str,                          # CoverCandidate.id
     "track_version": {track_key: "official"|"original"}, # chosen audio vs pasted video
     "format": "opus"|"m4a"|"mp3", "template": str, "target_root": str,  # recompute paths
     "save_as": "album"|"single"}           # albums only; counts while one track is selected

How a preview is built (T14):
- YT Music album: ytmusic.album -> first preview (layout ALBUM), then in the background
  covers (YT Music, Deezer cover_xl), Deezer (find_best) and MusicBrainz (match_release),
  each followed by a merge (app/metadata/merge.py) and a new "preview.updated".
  Between Deezer and MusicBrainz, album tracks that YT Music lists as a music video
  (origin VIDEO) get ytmusic.find_official (length from Deezer when known): a confident
  match replaces the track's audio (`video_id`, length, origin OFFICIAL, `original_video_id`
  the listed video; the key stays), otherwise the video stays with an "audio_match:<key>"
  issue. MusicBrainz then compares the lengths of the audio that will be downloaded.
- Playlist: one flat extraction -> layout PLAYLIST; then ytmusic.track_release for every
  track (at most TRACK_RELEASE_PARALLEL at once) sets track.release. No Deezer/MusicBrainz.
- Single video: one full extraction -> first preview (layout SINGLE, audio from the video),
  then ytmusic.pasted_official (the video already is album audio: kept as it is), else
  ytmusic.find_official. A confident match with a known album switches to layout ALBUM
  with that one track (Deezer and MusicBrainz then run like for an album); a confident match
  without an album stays SINGLE with the official audio; an uncertain match keeps the video
  and opens an "audio_match" issue; nothing found keeps the video (SINGLE).
  The track key always stays the pasted video id, `video_id` is the audio to download and
  `original_video_id` the pasted video when another audio was chosen.

Preview.sources holds per source the basic fields with the track list (album, album_artist,
release_year, total_tracks, total_discs, compilation, mb ids, "ref", "tracks"), or
{"error": message_pl}. Source.YOUTUBE describes the pasted video/playlist and Source.USER
the user's own corrections ({"release": {...}, "cover": id, "allow_duplicate": true,
"missing": {format: [track_key]}, "collision": action, "overwrite_files": {track_key: rel_path}
(files the answer "overwrite" is about; kept, or empty, when the answer is dropped or changed,
because a job may already run with it), "target_root": str (only when it is not the library),
"save_as": "single" (only when chosen, also while it does not count, see saves_as_single)}).
The data needed to continue after a restart is rebuilt from these summaries and from resolved
issues.
A preview that failed as a whole (album not found, extraction error) has no tracks, its
source marked "error" and the Polish reason in match.reasons.
"""

from __future__ import annotations

import asyncio
import contextlib
import copy
import logging
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit

from app import covers, db, events, fetch, links, paths, playlists, pool
from app import settings as settings_mod
from app.config import get_config
from app.i18n import N_, begins_like, tr
from app.metadata import deezer, merge, musicbrainz, ytmusic
from app.models import (
    AudioOrigin,
    CoverCandidate,
    Format,
    Issue,
    IssueAction,
    LayoutMode,
    LinkKind,
    MatchResult,
    PathResult,
    Preview,
    ReleaseCandidate,
    ReleaseMeta,
    Source,
    TrackMeta,
    from_dict,
    to_dict,
)

log = logging.getLogger("dlad.preview")

AUTO_READY_TIMEOUT_S = 30.0
TRACK_RELEASE_PARALLEL = 4
EMPTY_PLAYLIST_PL = N_(
    "Playlista jest pusta albo niedostępna (prywatna lub usunięta). "
    "Sprawdź, czy otwiera się na YouTube po wylogowaniu."
)
COVER_MIN_PX = 600
MAX_IN_MEMORY = 200
MAX_EXISTING_FILES = 5000
MAX_NAME_LEN = 200
MAX_FOLDER_LEN = 400
MAX_ALBUM_FIELD_LEN = 300
# naming.build_paths marks a clash renamed under the "number" policy with this problem text
# (naming.py cannot be imported here: it imports yt_dlp).
NUMBERED_CLASH = N_("plik już istnieje, dodano numer ({number})")

_MBID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_DEEZER_ID_RE = re.compile(r"^\d{1,20}$")
_DASH_TITLE_RE = re.compile(r"^\s*(.+?)\s+[-–—]\s+(.+?)\s*$")
_CHANNEL_SUFFIX_RE = re.compile(r"(?:\s*-\s*topic|vevo)$", re.IGNORECASE)
_THUMB_HOST_RE = re.compile(r"^(?:i\d?\.ytimg\.com|img\.youtube\.com)$")

SOURCE_LABELS_FROM = {
    Source.YTMUSIC: N_("Zostaw z YouTube Music"),
    Source.DEEZER: N_("Zostaw z Deezera"),
    Source.MUSICBRAINZ: N_("Użyj MusicBrainz"),
}
FIELD_LABELS = {
    "album": N_("album"),
    "album_artist": N_("wykonawca albumu"),
    "release_year": N_("rok wydania"),
    "total_tracks": N_("liczba utworów"),
}
SOURCE_NAMES = {
    Source.YTMUSIC: "YouTube Music",
    Source.DEEZER: "Deezer",
    Source.MUSICBRAINZ: "MusicBrainz",
    Source.YOUTUBE: "YouTube",
}


class PreviewError(Exception):
    """Invalid PATCH data or a failed user action; `message_pl` goes to the UI (400)."""

    def __init__(self, message_pl: str) -> None:
        super().__init__(message_pl)
        self.message_pl = message_pl


class PreviewNotFound(LookupError):
    pass


class ChannelLink(Exception):
    """The link points to a channel: the UI goes to POST /channels instead."""


def store_preview(p: Preview) -> None:
    now = time.time()
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO previews (id, url, data, created_at, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at",
            (p.id, p.url, db.dumps(to_dict(p)), p.created_at, now),
        )


def load_preview(preview_id: str) -> Preview | None:
    row = db.query_one("SELECT data FROM previews WHERE id = ?", (preview_id,))
    if row is None:
        return None
    return from_dict(Preview, db.loads(row["data"]))


# --------------------------------------------------------------------------- state


@dataclass
class _AlbumAudio:
    """Official audio lookup for an album track that YT Music lists as a video."""

    status: Literal["confident", "uncertain", "not_found"]
    reasons: list[str]
    video: TrackMeta  # the track as YT Music lists it
    official: TrackMeta | None


@dataclass
class _Ctx:
    preview: Preview
    link: links.ParsedLink
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    settled: asyncio.Event = field(default_factory=asyncio.Event)
    tasks: set[asyncio.Task] = field(default_factory=set)
    # sources
    yt: ReleaseMeta | None = None  # whole YT Music album
    deezer: ReleaseMeta | None = None
    deezer_ref: str | None = None
    # "deezer_artist": Deezer has the album only under another artist; used on the user's word
    deezer_other: Issue | None = None
    mb: ReleaseMeta | None = None  # confident match, best or chosen candidate
    mismatches: list[dict] = field(default_factory=list)
    enrich_started: bool = False
    covers_pending: int = 0
    duplicate: dict | None = None
    allow_duplicate: bool = False  # "Dobierz brakujące": the album is in the library by design
    # "Dobierz brakujące": format -> keys of the tracks missing in it; the selection follows
    # the chosen format (a format not listed: every track is missing). None: plain preview.
    missing: dict[str, list[str]] | None = None
    # single video
    video_track: TrackMeta | None = None
    official_track: TrackMeta | None = None
    official_release: ReleaseMeta | None = None
    audio_reasons: list[str] | None = None  # uncertain official audio
    # album tracks listed as videos: key -> official audio lookup
    album_audio: dict[str, _AlbumAudio] = field(default_factory=dict)
    version: Literal["official", "original"] = "original"
    # playlist
    playlist_tracks: list[TrackMeta] = field(default_factory=list)
    # user choices
    options: dict = field(default_factory=dict)  # format, template, target_root
    collision_policy: str = "skip"
    collision_resolved: str | None = None  # kept while the collision issue is hidden
    # Track key -> path agreed to be overwritten; None = "overwrite" was never the answer.
    overwrite_files: dict[str, str] | None = None
    field_choices: dict[str, Source] = field(default_factory=dict)
    release_patch: dict = field(default_factory=dict)
    selected: dict[str, bool] = field(default_factory=dict)
    names: dict[str, str] = field(default_factory=dict)
    user_cover: bool = False
    save_as: Literal["album", "single"] = "album"


_ctxs: dict[str, _Ctx] = {}


def _default_options() -> dict:
    try:
        # The same preset and format as in a job started from the UI (download.js).
        opts = settings_mod.resolve_job_options(
            settings_mod.FALLBACK_PRESET,
            {"format": settings_mod.get_settings()["default_format"]},
        )
    except Exception:  # broken settings must not break the preview
        log.exception("Resolving default job options failed")
        s = settings_mod.DEFAULT_SETTINGS
        opts = {
            "format": s["default_format"],
            "template": s["template"],
            "target_root": str(get_config().library),
            "collision_policy": s["collision_policy"],
        }
    return {
        "format": opts["format"],
        "template": opts["template"],
        "target_root": opts["target_root"],
        "collision_policy": opts["collision_policy"],
    }


def _remember(ctx: _Ctx) -> None:
    _ctxs[ctx.preview.id] = ctx
    if len(_ctxs) > MAX_IN_MEMORY:
        for pid, old in sorted(_ctxs.items(), key=lambda kv: kv[1].preview.created_at):
            if len(_ctxs) <= MAX_IN_MEMORY:
                break
            if old.settled.is_set() and pid != ctx.preview.id:
                del _ctxs[pid]
    _restore_chapter_album(ctx)


def _restore_chapter_album(ctx: _Ctx) -> None:
    """A restored chapter preview (T19) gets its album state back."""
    p = ctx.preview
    youtube = p.sources.get(Source.YOUTUBE)
    chapters = youtube.get("chapters") if isinstance(youtube, dict) else None
    if ctx.yt is not None or not isinstance(chapters, dict):
        return
    if not any(t.origin is AudioOrigin.CHAPTER for t in p.tracks):
        return
    release = _release_from_summary(chapters)
    if release is None:
        return
    ctx.yt = ctx.official_release = release
    ctx.official_track = None
    ctx.audio_reasons = None
    ctx.version = "official"
    ctx.deezer = _release_from_summary(p.sources.get(Source.DEEZER))
    ctx.mb = _release_from_summary(p.sources.get(Source.MUSICBRAINZ))
    ctx.deezer_ref = (p.sources.get(Source.DEEZER) or {}).get("ref")
    apply_sponsorblock(ctx)


def _spawn(ctx: _Ctx, coro: Any) -> None:
    task = asyncio.create_task(coro)
    ctx.tasks.add(task)
    task.add_done_callback(ctx.tasks.discard)


# --------------------------------------------------------------------------- summaries


def _track_summary(t: TrackMeta) -> dict:
    out = {
        "key": t.key,
        "video_id": t.video_id,
        "title": t.title,
        "artist": t.artist,
        "track_number": t.track_number,
        "disc_number": t.disc_number,
        "duration_s": t.duration_s,
        "mb_recording_id": t.mb_recording_id,
    }
    if t.origin is not AudioOrigin.OFFICIAL:
        out["origin"] = t.origin.value
    if t.original_video_id:
        out["original_video_id"] = t.original_video_id
    # T19: chapter and SponsorBlock fields survive a restart
    if t.chapter_index is not None:
        out["chapter_index"] = t.chapter_index
        out["chapter_start_s"] = t.chapter_start_s
        out["chapter_end_s"] = t.chapter_end_s
    if t.sponsorblock_cut_s:
        out["sponsorblock_cut_s"] = t.sponsorblock_cut_s
    return out


def _summary(rel: ReleaseMeta, ref: str | None = None) -> dict:
    return {
        "ref": ref,
        "album": rel.album,
        "album_artist": rel.album_artist,
        "release_year": rel.release_year,
        "total_tracks": rel.total_tracks,
        "total_discs": rel.total_discs,
        "compilation": rel.compilation,
        "mb_release_id": rel.mb_release_id,
        "mb_release_group_id": rel.mb_release_group_id,
        "tracks": [_track_summary(t) for t in rel.tracks],
    }


def _track_from_summary(d: dict) -> TrackMeta:
    t = TrackMeta(
        key=d.get("key") or "",
        video_id=d.get("video_id") or "",
        chapter_index=None,
        title=d.get("title") or "",
        artist=d.get("artist") or "",
        duration_s=d.get("duration_s"),
        track_number=d.get("track_number"),
        disc_number=d.get("disc_number"),
        mb_recording_id=d.get("mb_recording_id"),
        origin=AudioOrigin(d.get("origin") or AudioOrigin.OFFICIAL),
        original_video_id=d.get("original_video_id"),
    )
    # T19: chapter and SponsorBlock fields
    if isinstance(d.get("chapter_index"), int):
        t.chapter_index = d["chapter_index"]
        t.chapter_start_s = d.get("chapter_start_s")
        t.chapter_end_s = d.get("chapter_end_s")
    cut = d.get("sponsorblock_cut_s")
    t.sponsorblock_cut_s = float(cut) if isinstance(cut, int | float) else 0.0
    return t


def _release_from_summary(d: dict | None) -> ReleaseMeta | None:
    if not d or "album" not in d:
        return None
    return ReleaseMeta(
        album=d.get("album") or "",
        album_artist=d.get("album_artist") or "",
        release_year=d.get("release_year"),
        total_tracks=d.get("total_tracks") or 0,
        total_discs=d.get("total_discs") or 1,
        compilation=bool(d.get("compilation")),
        mb_release_id=d.get("mb_release_id"),
        mb_release_group_id=d.get("mb_release_group_id"),
        tracks=[_track_from_summary(t) for t in d.get("tracks") or []],
    )


def full_release(p: Preview) -> ReleaseMeta | None:
    """Source release that numbered a multi-disc album, with all its tracks.

    p.release may hold fewer: one pasted track, or tracks missing from YouTube Music.
    """
    if p.release is None or p.release.total_discs <= 1:
        return None
    order = [Source.DEEZER]
    if p.match.chosen is Source.MUSICBRAINZ:
        order.insert(0, Source.MUSICBRAINZ)
    for source in order:
        rel = _release_from_summary(p.sources.get(source))
        if rel is not None and rel.total_discs == p.release.total_discs:
            return rel
    return None


def saves_as_single(p: Preview) -> bool:
    """Whether the preview saves its one selected album track as a single ("Zapisz jako").

    The only place with this rule. The choice stays in the preview when more tracks are
    selected, but they are saved as an album.
    """
    return (
        p.layout is LayoutMode.ALBUM
        and p.release is not None
        and (p.sources.get(Source.USER) or {}).get("save_as") == "single"
        and sum(t.selected for t in p.tracks) == 1
    )


def as_single(p: Preview) -> Preview:
    """The album preview seen as a plain single, which is all that naming, tags and the library
    need. `p` itself stays an album: the screen shows its fields and all its tracks."""
    if p.layout is not LayoutMode.ALBUM:
        return p
    issues = [i for i in p.issues if i.kind != "duplicate"]
    return replace(p, layout=LayoutMode.SINGLE, release=None, issues=issues)


def saved_view(p: Preview) -> Preview:
    """The preview as it would be saved now."""
    return as_single(p) if saves_as_single(p) else p


def _user_summary(ctx: _Ctx) -> dict:
    out: dict[str, Any] = {}
    if ctx.release_patch:
        out["release"] = dict(ctx.release_patch)
    if ctx.user_cover and ctx.preview.chosen_cover:
        out["cover"] = ctx.preview.chosen_cover
    if ctx.allow_duplicate:
        out["allow_duplicate"] = True
    if ctx.missing is not None:
        out["missing"] = {fmt: list(keys) for fmt, keys in ctx.missing.items()}
    if ctx.collision_resolved is not None:
        out["collision"] = ctx.collision_resolved
    if ctx.overwrite_files is not None:
        out["overwrite_files"] = dict(ctx.overwrite_files)
    # Only a folder other than the library, so that other previews follow a moved library.
    if ctx.options["target_root"] != str(get_config().library):
        out["target_root"] = ctx.options["target_root"]
    if ctx.save_as == "single":
        out["save_as"] = ctx.save_as
    return out


# --------------------------------------------------------------------------- public API


async def create_preview(url: str, *, allow_duplicate: bool = False) -> str:
    """Create a preview, return its id at once; data arrives via SSE (preview:<id>).

    allow_duplicate: no "already in the library" issue (library "Dobierz brakujące").

    Raises links.LinkError (bad link) and ChannelLink.
    """
    link = links.classify(url)
    if link.kind is LinkKind.CHANNEL:
        raise ChannelLink(link.url)
    status: dict[Source, Literal["pending", "ok", "empty", "error"]]
    if link.kind is LinkKind.YTM_ALBUM:
        layout = LayoutMode.ALBUM
        status = {
            Source.YTMUSIC: "pending",
            Source.DEEZER: "pending",
            Source.MUSICBRAINZ: "pending",
        }
    elif link.kind is LinkKind.PLAYLIST:
        layout = LayoutMode.PLAYLIST
        status = {Source.YOUTUBE: "pending", Source.YTMUSIC: "pending"}
    else:
        layout = LayoutMode.SINGLE
        status = {Source.YOUTUBE: "pending", Source.YTMUSIC: "pending"}
    preview = Preview(
        id=uuid.uuid4().hex,
        url=link.url,
        kind=link.kind,
        layout=layout,
        release=None,
        playlist_name=None,
        tracks=[],
        match=MatchResult(status="pending", chosen=Source.YTMUSIC, candidates=[], reasons=[]),
        sources={},
        source_status=status,
        covers=[],
        chosen_cover=None,
        issues=[],
        auto_ready=False,
        paths={},
        folder_override=None,
        full_info_path=None,
        full_info_fetched_at=None,
        created_at=time.time(),
    )
    options = _default_options()
    ctx = _Ctx(preview=preview, link=link, options=options, allow_duplicate=allow_duplicate)
    ctx.collision_policy = options["collision_policy"]
    _remember(ctx)
    await asyncio.to_thread(store_preview, preview)
    _spawn(ctx, _run(ctx))
    return preview.id


def library_changed(old: str) -> None:
    """The library moved from the folder `old`: open previews aim at the new one, and what they
    say about files and albums already there is checked again in the background."""
    for ctx in list(_ctxs.values()):
        if ctx.options.get("target_root") == old:
            _set_target_root(ctx, str(get_config().library))
        _spawn(ctx, _refresh_locked(ctx))


def _set_target_root(ctx: _Ctx, root: str) -> None:
    """Another folder has other files, so the answer about existing ones is asked again."""
    if root == ctx.options["target_root"]:
        return
    ctx.options["target_root"] = root
    _forget_collision(ctx)
    if ctx.overwrite_files is not None:
        ctx.overwrite_files = {}


def _forget_collision(ctx: _Ctx) -> None:
    ctx.collision_policy = ctx.options["collision_policy"]
    ctx.collision_resolved = None
    for issue in ctx.preview.issues:
        if issue.kind == "collision":
            issue.resolved = None


def _files_in_the_way(p: Preview) -> dict[str, str]:
    """Track key -> path, for the selected tracks whose file name is taken."""
    return {
        t.key: p.paths[t.key].rel_path
        for t in p.tracks
        if t.selected and t.key in p.paths and p.paths[t.key].collision
    }


async def _files_to_overwrite(ctx: _Ctx) -> dict[str, str]:
    """What "overwrite" would replace in the preview as the user sees it now."""
    if ctx.collision_policy == "number":  # the paths have numbers, so they hide the taken names
        ctx.collision_policy = "overwrite"
        await _compute_paths(ctx)
    return _files_in_the_way(ctx.preview)


async def _refresh_locked(ctx: _Ctx) -> None:
    async with ctx.lock:
        await _refresh(ctx)


async def select_missing(preview_id: str, missing: dict[str, list[str]]) -> Preview:
    """Library "Dobierz brakujące": select only the tracks missing in the preview's format,
    now and after every format change. missing: format -> track keys (a format not listed:
    every track is missing). Raises PreviewNotFound.
    """
    ctx = await _ctx_for(preview_id)
    async with ctx.lock:
        ctx.missing = {fmt: list(keys) for fmt, keys in missing.items()}
        _select_missing(ctx)
        await _refresh(ctx)
        return ctx.preview


def _select_missing(ctx: _Ctx) -> None:
    assert ctx.missing is not None
    keys = ctx.missing.get(ctx.options["format"])
    for t in ctx.preview.tracks:
        ctx.selected[t.key] = keys is None or t.key in keys


def get_preview(preview_id: str) -> Preview | None:
    """Current preview (memory first, then database)."""
    ctx = _ctxs.get(preview_id)
    if ctx is not None:
        return ctx.preview
    return load_preview(preview_id)


async def wait_settled(preview_id: str, timeout: float) -> Preview | None:
    """Wait until all metadata sources finished (or timeout); returns the latest preview."""
    ctx = _ctxs.get(preview_id)
    if ctx is not None:
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(ctx.settled.wait(), timeout)
        return ctx.preview
    return await asyncio.to_thread(load_preview, preview_id)


async def patch_preview(preview_id: str, patch: dict) -> Preview:
    """Apply user corrections (album fields, selection, names, folder, issue action, cover).

    Raises PreviewNotFound (unknown id) and PreviewError (invalid data, Polish message).
    """
    if not isinstance(patch, dict):
        raise PreviewError(tr("Nieprawidłowe dane poprawki."))
    unknown = sorted(set(patch) - _PATCH_KEYS)
    if unknown:
        raise PreviewError(tr("Nieznane pola poprawki: {items}.", items=", ".join(unknown)))
    ctx = await _ctx_for(preview_id)
    async with ctx.lock:
        p = ctx.preview
        keys = {t.key for t in p.tracks}
        # Validate everything first, so an invalid patch changes nothing.
        release = _check_release(ctx, patch["release"]) if "release" in patch else None
        selected = (
            _check_track_map(patch.get("selected"), keys, bool) if "selected" in patch else None
        )
        names = _check_names(patch["names"], keys) if "names" in patch else None
        folder = _check_folder(patch["folder"]) if "folder" in patch else None
        cover = _check_cover(p, patch["cover"]) if "cover" in patch else None
        versions = (
            _check_versions(ctx, patch["track_version"]) if "track_version" in patch else None
        )
        options = _check_options(patch)
        save_as = _check_save_as(p, patch["save_as"]) if "save_as" in patch else None
        issue = _check_issue(p, patch["issue"]) if "issue" in patch else None

        if issue is not None and issue[0].kind == "collision":
            # Before the other changes of this patch: the question was about the old names.
            if issue[1] == "overwrite":
                ctx.overwrite_files = await _files_to_overwrite(ctx)
            elif ctx.overwrite_files is not None:
                ctx.overwrite_files = {}
        if release is not None:
            ctx.release_patch.update(release)
        format_changed = options.get("format", ctx.options["format"]) != ctx.options["format"]
        _set_target_root(ctx, options.pop("target_root", ctx.options["target_root"]))
        ctx.options.update(options)
        if format_changed and ctx.missing is not None:
            _select_missing(ctx)
        if selected is not None:
            ctx.selected.update(selected)
        if names is not None:
            for key, name in names.items():
                if name is None:
                    ctx.names.pop(key, None)
                else:
                    ctx.names[key] = name
        if "folder" in patch:
            p.folder_override = folder
        if cover is not None:
            p.chosen_cover = cover
            ctx.user_cover = True
        if versions:
            _set_version(ctx, versions)
        if save_as is not None:
            ctx.save_as = save_as
        if issue is not None:
            await _apply_issue(ctx, *issue)
        await _refresh(ctx)
        return p


# --------------------------------------------------------------------------- pipeline


async def _run(ctx: _Ctx) -> None:
    try:
        if ctx.link.kind is LinkKind.YTM_ALBUM:
            await _stage_album(ctx)
        elif ctx.link.kind is LinkKind.PLAYLIST:
            await _stage_playlist(ctx)
        else:
            await _stage_video(ctx)
    except Exception:
        log.exception("Preview %s failed", ctx.preview.id)
        async with ctx.lock:
            _fail_pending(ctx, tr("Nie udało się przygotować podglądu."))
            await _refresh(ctx)


def _fail_pending(ctx: _Ctx, message: str) -> None:
    p = ctx.preview
    for source, state in p.source_status.items():
        if state == "pending":
            p.source_status[source] = "error"
    if message not in p.match.reasons:
        p.match.reasons.append(message)


async def _stage_album(ctx: _Ctx) -> None:
    p = ctx.preview
    try:
        release = await ytmusic.album(ctx.link)
    except ytmusic.YTMusicError as exc:
        async with ctx.lock:
            p.sources[Source.YTMUSIC] = {"error": exc.message_pl}
            _fail_pending(ctx, exc.message_pl)
            await _refresh(ctx)
        return
    async with ctx.lock:
        ctx.yt = release
        p.source_status[Source.YTMUSIC] = "ok"
        p.sources[Source.YTMUSIC] = _summary(release, ctx.link.browse_id or ctx.link.playlist_id)
        _start_enrich(ctx)
        await _refresh(ctx)


def _cookiefile() -> str | None:
    path = settings_mod.cookie_file()
    return str(path) if path is not None else None


def _ignore_event(_event: dict) -> None:
    return None


def _artist_title(info: dict) -> tuple[str, str]:
    """Artist and title of a video: track/artists fields, "A - T" title, else the channel."""
    artists = info.get("artists")
    artist = (
        ", ".join(a for a in artists if isinstance(a, str)) if isinstance(artists, list) else ""
    )
    artist = artist or str(info.get("artist") or "")
    track = str(info.get("track") or "")
    title = str(info.get("title") or "")
    if artist and track:
        return artist, track
    m = _DASH_TITLE_RE.match(title)
    if m:
        return m.group(1), m.group(2)
    uploader = artist or str(info.get("uploader") or info.get("channel") or "")
    return _CHANNEL_SUFFIX_RE.sub("", uploader).strip(), track or title


def _duration(value: Any) -> float | None:
    return float(value) if isinstance(value, int | float) and value > 0 else None


def _error_message(result: dict) -> str:
    error = result.get("error") or {}
    return str(error.get("message_pl") or tr("Nie udało się odczytać danych z YouTube."))


async def _stage_playlist(ctx: _Ctx) -> None:
    p = ctx.preview
    result = await pool.get_pool().run(
        "extract_flat",
        {"url": ctx.link.url, "cookiefile": _cookiefile()},
        job_id=f"preview-{p.id}",
        on_event=_ignore_event,
    )
    if "error" in result:
        message = _error_message(result)
        if (result["error"] or {}).get("code") == "unavailable":
            # The generic reason talks about a video; for a playlist say what it is.
            message = tr(EMPTY_PLAYLIST_PL)
        async with ctx.lock:
            p.sources[Source.YOUTUBE] = {"error": message}
            _fail_pending(ctx, message)
            await _refresh(ctx)
        return
    info = result.get("info") or {}
    tracks: list[TrackMeta] = []
    for entry in info.get("entries") or []:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        artist, title = _artist_title(entry)
        tracks.append(
            TrackMeta(
                key=str(entry["id"]),
                video_id=str(entry["id"]),
                chapter_index=None,
                title=title,
                artist=artist,
                duration_s=_duration(entry.get("duration")),
                track_number=None,
                disc_number=None,
                origin=AudioOrigin.VIDEO,
                playlist_position=len(tracks) + 1,
            )
        )
    async with ctx.lock:
        ctx.playlist_tracks = tracks
        p.playlist_name = str(info.get("title") or "") or None
        p.sources[Source.YOUTUBE] = {"playlist_name": p.playlist_name, "total_tracks": len(tracks)}
        if tracks:
            p.source_status[Source.YOUTUBE] = "ok"
        else:
            # Nothing to download: the UI and the CLI show it as a failed link.
            p.sources[Source.YOUTUBE]["error"] = tr(EMPTY_PLAYLIST_PL)
            _fail_pending(ctx, tr(EMPTY_PLAYLIST_PL))
        await _refresh(ctx)
    if not tracks:
        return

    sem = asyncio.Semaphore(TRACK_RELEASE_PARALLEL)
    found = 0

    async def one(track: TrackMeta) -> None:
        nonlocal found
        async with sem:
            try:
                release = await ytmusic.track_release(track.video_id)
            except Exception:  # one track must not stop the others
                log.exception("track_release failed for %s", track.video_id)
                return
        if release is None:
            return
        async with ctx.lock:
            found += 1
            track.release = release
            album_track = release.tracks[0] if release.tracks else None
            if album_track is not None:
                track.title = album_track.title or track.title
                track.artist = album_track.artist or track.artist
                if album_track.video_id == track.video_id:
                    track.origin = AudioOrigin.OFFICIAL
            await _refresh(ctx, with_paths=False)

    await asyncio.gather(*(one(t) for t in tracks))
    async with ctx.lock:
        p.source_status[Source.YTMUSIC] = "ok" if found else "empty"
        p.sources[Source.YTMUSIC] = {"tracks_with_album": found, "total_tracks": len(tracks)}
        await _refresh(ctx)


async def _stage_video(ctx: _Ctx) -> None:
    p = ctx.preview
    result = await pool.get_pool().run(
        "extract_full",
        {
            "url": ctx.link.url,
            "cookiefile": _cookiefile(),
            "cache_dir": str(get_config().cache_dir),
        },
        job_id=f"preview-{p.id}",
        on_event=_ignore_event,
    )
    if "error" in result:
        async with ctx.lock:
            p.sources[Source.YOUTUBE] = {"error": _error_message(result)}
            _fail_pending(ctx, _error_message(result))
            await _refresh(ctx)
        return
    info = result.get("info") or {}
    video_id = str(info.get("id") or ctx.link.video_id or "")
    artist, title = _artist_title(info)
    duration = _duration(info.get("duration"))
    video_track = TrackMeta(
        key=video_id,
        video_id=video_id,
        chapter_index=None,
        title=title,
        artist=artist,
        duration_s=duration,
        track_number=None,
        disc_number=None,
        origin=AudioOrigin.VIDEO,
    )
    chapters = album_chapters(info)
    categories, enabled = sponsorblock_defaults()
    lookup = asyncio.ensure_future(sponsor_segments(video_id, duration, categories))
    segments = await lookup if chapters else None  # cut lengths go to MusicBrainz
    async with ctx.lock:
        ctx.video_track = video_track
        p.full_info_path = result.get("info_path")
        p.full_info_fetched_at = result.get("fetched_at")
        p.source_status[Source.YOUTUBE] = "ok"
        p.sources[Source.YOUTUBE] = {
            "title": info.get("title"),
            "uploader": info.get("uploader"),
            "track": _track_summary(video_track),
            "sponsorblock": {
                "enabled": enabled,
                "categories": categories,
                "status": "pending",
                "segments": [],
                "cuts": {},
                "total_s": 0.0,
            },
        }
        thumb = info.get("thumbnail")
        if isinstance(thumb, str) and _THUMB_HOST_RE.match(urlsplit(thumb).hostname or ""):
            _add_cover(ctx, thumb, Source.YOUTUBE)
        if chapters:
            release = chapter_release(info, video_id, chapters)
            p.sources[Source.YOUTUBE]["chapters"] = _summary(release)
            _use_chapters(ctx, release)
            _store_segments(ctx, segments)
            _start_enrich(ctx)
        await _refresh(ctx)
    if chapters:
        return

    found = await ytmusic.pasted_official(video_id)
    if found is None:
        found = await ytmusic.find_official(
            artist, title, duration, original_title=str(info.get("title") or "")
        )
    track, release, match = found
    segments = await lookup
    async with ctx.lock:
        _store_segments(ctx, segments)
        p.match = match
        if track is None:
            p.source_status[Source.YTMUSIC] = "empty"
            p.sources[Source.YTMUSIC] = {"reasons": list(match.reasons)}
        else:
            if track.video_id != video_id:
                track.original_video_id = video_id
            track.key = video_id
            ctx.official_track = track
            ctx.official_release = release
            p.source_status[Source.YTMUSIC] = "ok"
            summary = _summary(release) if release is not None else {}
            summary["track"] = _track_summary(track)
            p.sources[Source.YTMUSIC] = summary
            if match.status == "confident":
                _set_version(ctx, {video_id: "official"})
            else:
                ctx.audio_reasons = list(match.reasons)
        await _refresh(ctx)


def _set_version(ctx: _Ctx, versions: dict[str, str]) -> None:
    for version in versions.values():
        ctx.version = "official" if version == "official" else "original"
    if ctx.version == "official" and ctx.official_release is not None:
        ctx.yt = ctx.official_release
        if not ctx.enrich_started:
            ctx.preview.match = MatchResult("pending", Source.YTMUSIC, [], [])
        _start_enrich(ctx)


def _start_enrich(ctx: _Ctx) -> None:
    """Covers, Deezer, then MusicBrainz for an album (once per preview)."""
    if ctx.enrich_started or ctx.yt is None:
        return
    ctx.enrich_started = True
    p = ctx.preview
    p.source_status[Source.DEEZER] = "pending"
    p.source_status[Source.MUSICBRAINZ] = "pending"
    ctx.settled.clear()
    if ctx.yt.cover_url:
        _add_cover(ctx, ctx.yt.cover_url, Source.YTMUSIC)
    _spawn(ctx, _enrich(ctx))


async def _enrich(ctx: _Ctx) -> None:
    try:
        await _enrich_deezer(ctx)
        await _resolve_album_audio(ctx)
        await _enrich_musicbrainz(ctx)
    except Exception:
        log.exception("Metadata sources failed for preview %s", ctx.preview.id)
        async with ctx.lock:
            _fail_pending(ctx, tr("Nie udało się pobrać metadanych z innych źródeł."))
            await _refresh(ctx)


async def _enrich_deezer(ctx: _Ctx) -> None:
    p = ctx.preview
    yt = ctx.yt
    assert yt is not None
    try:
        found = await deezer.find_best(yt.album_artist, yt.album, yt.total_tracks)
        other = None
        if found is None:
            other = await deezer.find_other_artist(yt.album_artist, yt.album, yt.total_tracks)
    except fetch.FetchError as exc:
        async with ctx.lock:
            p.source_status[Source.DEEZER] = "error"
            p.sources[Source.DEEZER] = {"error": exc.message_pl}
            await _refresh(ctx)
        return
    async with ctx.lock:
        if found is None:
            p.source_status[Source.DEEZER] = "empty"
            if other is not None:
                ctx.deezer_other = _deezer_other_issue(other)
        else:
            candidate, release = found
            ctx.deezer, ctx.deezer_ref = release, candidate.ref
            p.source_status[Source.DEEZER] = "ok"
            p.sources[Source.DEEZER] = _summary(release, candidate.ref)
            if release.cover_url:
                _add_cover(ctx, release.cover_url, Source.DEEZER)
        await _refresh(ctx)


def _deezer_other_issue(cand: ReleaseCandidate) -> Issue:
    """Same title and track count under another artist: Deezer data only if the user agrees
    (decision 2026-12-13 in docs/decyzje.md; Abradab vs Coma differ in track count)."""
    return Issue(
        id="deezer_artist",
        kind="release_match",
        message=(
            tr(
                "Deezer ma album „{album}” ({total_tracks} {deezer}) tylko pod innym wykonawcą: „{album_artist}”. Użyć jego metadanych i okładki?",
                album=cand.album,
                total_tracks=cand.total_tracks,
                deezer=deezer.plural_tracks(cand.total_tracks),
                album_artist=cand.album_artist,
            )
        ),
        actions=[
            IssueAction(f"use:{cand.ref}", tr("Użyj z Deezera")),
            IssueAction("skip", tr("Pomiń Deezera")),
        ],
    )


def _reference_length(ctx: _Ctx, track: TrackMeta) -> float | None:
    """Audio length of an album track: Deezer (same position or title), else YT Music."""
    dz = ctx.deezer
    if dz is not None:
        core = ytmusic.title_core(track.title)
        pos = (track.track_number or 0) - 1
        candidates = ([dz.tracks[pos]] if 0 <= pos < len(dz.tracks) else []) + dz.tracks
        for cand in candidates:
            if cand.duration_s and ytmusic.title_core(cand.title) == core:
                return cand.duration_s
    return track.duration_s


async def _find_album_audio(
    track: TrackMeta, duration_s: float | None, limit: asyncio.Semaphore
) -> _AlbumAudio:
    async with limit:
        try:
            official, _release, match = await ytmusic.find_official(
                track.artist, track.title, duration_s, original_title=track.title
            )
        except Exception:
            log.exception("Official audio lookup failed for %s", track.key)
            official = None
            match = MatchResult(
                "not_found", Source.YTMUSIC, [], [tr("Nie udało się wyszukać oficjalnego audio.")]
            )
    status: Literal["confident", "uncertain", "not_found"] = (
        "not_found" if official is None or match.status == "pending" else match.status
    )
    return _AlbumAudio(status, list(match.reasons), copy.deepcopy(track), official)


async def _resolve_album_audio(ctx: _Ctx) -> None:
    """Official audio for album tracks that YT Music lists as videos (album links only)."""
    async with ctx.lock:
        if ctx.link.kind is not LinkKind.YTM_ALBUM or ctx.yt is None:
            return
        videos = [
            (copy.deepcopy(t), _reference_length(ctx, t))
            for t in ctx.yt.tracks
            if t.origin is AudioOrigin.VIDEO and t.key not in ctx.album_audio
        ]
    if not videos:
        return
    limit = asyncio.Semaphore(TRACK_RELEASE_PARALLEL)
    found = await asyncio.gather(*(_find_album_audio(t, d, limit) for t, d in videos))
    async with ctx.lock:
        for state in found:
            ctx.album_audio[state.video.key] = state
            if state.status == "confident":
                _use_album_audio(ctx, state.video.key, official=True)
        _store_yt_summary(ctx)
        await _refresh(ctx)


def _use_album_audio(ctx: _Ctx, key: str, *, official: bool) -> None:
    """Download the official audio (or the listed video) for an album track."""
    state = ctx.album_audio.get(key)
    yt = ctx.yt
    if state is None or yt is None:
        return
    track = next((t for t in yt.tracks if t.key == key), None)
    if track is None:
        return
    if official and state.official is not None:
        track.video_id = state.official.video_id
        track.duration_s = state.official.duration_s or track.duration_s
        track.origin = AudioOrigin.OFFICIAL
        track.original_video_id = key if state.official.video_id != key else None
    else:
        track.video_id = state.video.video_id
        track.duration_s = state.video.duration_s
        track.origin = AudioOrigin.VIDEO
        track.original_video_id = None


def _store_yt_summary(ctx: _Ctx) -> None:
    """YT Music album summary with the official audio lookups (needed after a restart)."""
    p = ctx.preview
    if ctx.yt is None:
        return
    summary = _summary(ctx.yt, (p.sources.get(Source.YTMUSIC) or {}).get("ref"))
    if ctx.album_audio:
        summary["album_audio"] = {
            key: {
                "status": state.status,
                "reasons": list(state.reasons),
                "video": _track_summary(state.video),
                "official": _track_summary(state.official) if state.official else None,
            }
            for key, state in ctx.album_audio.items()
        }
    p.sources[Source.YTMUSIC] = summary


def _album_audio_from_summary(data: Any) -> dict[str, _AlbumAudio]:
    out: dict[str, _AlbumAudio] = {}
    if not isinstance(data, dict):
        return out
    for key, item in data.items():
        if not isinstance(item, dict) or not isinstance(item.get("video"), dict):
            continue
        status = item.get("status")
        official = item.get("official")
        out[key] = _AlbumAudio(
            status=status if status in ("confident", "uncertain") else "not_found",
            reasons=[str(r) for r in item.get("reasons") or []],
            video=_track_from_summary(item["video"]),
            official=_track_from_summary(official) if isinstance(official, dict) else None,
        )
    return out


def _mb_reference(ctx: _Ctx) -> tuple[ReleaseMeta, Source]:
    """YT Music (lengths of the audio we download) unless only Deezer knows all lengths."""
    yt = ctx.yt
    assert yt is not None
    dz = ctx.deezer
    yt_complete = all(t.duration_s for t in yt.tracks) and len(yt.tracks) == yt.total_tracks
    if (
        dz is not None
        and not yt_complete
        and dz.total_tracks == yt.total_tracks
        and all(t.duration_s for t in dz.tracks)
    ):
        return dz, Source.DEEZER
    return yt, Source.YTMUSIC


async def _enrich_musicbrainz(ctx: _Ctx) -> None:
    # T18: the cover search after the match counts as a pending cover from the start, so
    # the low-res issue and auto_ready wait for it
    async with ctx.lock:
        ctx.covers_pending += 1
        ctx.settled.clear()
    try:
        await _match_musicbrainz(ctx)
    finally:
        _spawn(ctx, _more_covers(ctx))


def _prefer_multi_disc(deezer_release: ReleaseMeta | None) -> bool:
    """Which of otherwise equal MusicBrainz editions to take (user decision 2026-12-21)."""
    if deezer_release is not None and deezer_release.total_discs > 1:
        return True
    return settings_mod.get_settings()["release_discs"] == "multi"


async def _match_musicbrainz(ctx: _Ctx) -> None:
    p = ctx.preview
    async with ctx.lock:
        reference, fallback = _mb_reference(ctx)
        reference = copy.deepcopy(reference)
    try:
        prefer_multi = await asyncio.to_thread(_prefer_multi_disc, ctx.deezer)
        match, release = await musicbrainz.match_release(
            reference, fallback_source=fallback, prefer_multi_disc=prefer_multi
        )
        state: Literal["ok", "empty", "error"] = "empty" if match.status == "not_found" else "ok"
    except (fetch.FetchError, musicbrainz.BudgetExceeded, ValueError) as exc:
        message = getattr(exc, "message_pl", None) or tr("MusicBrainz nie odpowiedział.")
        match = MatchResult("not_found", fallback, [], [f"MusicBrainz: {message}"])
        release, state = None, "error"
    async with ctx.lock:
        p.match = match
        ctx.mb = release
        p.source_status[Source.MUSICBRAINZ] = state
        if release is not None:
            ref = release.mb_release_id
            p.sources[Source.MUSICBRAINZ] = _summary(release, ref)
        elif state == "error":
            p.sources[Source.MUSICBRAINZ] = {"error": match.reasons[0]}
        await _refresh(ctx)


# --------------------------------------------------------------------------- covers


def _add_cover(ctx: _Ctx, url: str, source: Source) -> None:
    """Register a cover in the background (call under ctx.lock)."""
    ctx.covers_pending += 1
    ctx.settled.clear()
    _spawn(ctx, _register_cover(ctx, url, source))


async def _register_cover(ctx: _Ctx, url: str, source: Source) -> None:
    candidate: CoverCandidate | None = None
    try:
        candidate = await covers.register_remote(url, source)
    except Exception as exc:  # a missing cover is an issue, not an error
        log.warning("Cover %s from %s failed: %s", _short_url(url), source, exc)
    async with ctx.lock:
        ctx.covers_pending -= 1
        p = ctx.preview
        if candidate is not None and all(c.id != candidate.id for c in p.covers):
            p.covers.append(candidate)
        if not ctx.user_cover:
            p.chosen_cover = _pick_cover(p.covers)
        await _refresh(ctx, with_paths=False)


def _short_url(url: str) -> str:
    return urlsplit(url).hostname or "?"


def _big(c: CoverCandidate) -> bool:
    return min(c.width, c.height) >= COVER_MIN_PX


def _pick_cover(cands: list[CoverCandidate]) -> str | None:
    """First cover ≥ 600 px in the cover source order from the settings, else the largest."""
    from app import cover_sources

    return cover_sources.default_choice(cands, cover_sources.source_order())


# == T18: cover sources ==
# After the MusicBrainz match an album also gets covers from Cover Art Archive (by the
# matched release id) and iTunes (YT Music and Deezer covers are registered above). The
# default cover follows the cover source order from the settings (`_pick_cover`). The
# search starts from `_enrich_musicbrainz` and counts as a pending cover from the start of
# the MusicBrainz stage, so the low-res issue and auto_ready wait for it.

T18_SOURCES = ("coverartarchive", "itunes")


async def _more_covers(ctx: _Ctx) -> None:
    from app import cover_sources

    found: list[CoverCandidate] = []
    try:
        async with ctx.lock:
            rel = ctx.preview.release
            query = (
                (rel.album_artist, rel.album, rel.mb_release_id)
                if rel is not None and ctx.preview.layout is LayoutMode.ALBUM
                else None
            )
        if query is not None:
            found = await cover_sources.search(
                query[0], query[1], mb_release_id=query[2], sources=T18_SOURCES
            )
    except Exception:  # a missing cover is an issue, not an error
        log.exception("Cover search failed for preview %s", ctx.preview.id)
    async with ctx.lock:
        ctx.covers_pending -= 1
        _merge_covers(ctx, found or [])
        await _refresh(ctx, with_paths=False)


def _merge_covers(ctx: _Ctx, found: list[CoverCandidate], choose: str | None = None) -> None:
    """Add new covers (call under ctx.lock); `choose` marks the user's own pick."""
    p = ctx.preview
    for cand in found:
        if all(c.id != cand.id for c in p.covers):
            p.covers.append(cand)
    if choose is not None:
        p.chosen_cover = choose
        ctx.user_cover = True
    elif not ctx.user_cover:
        p.chosen_cover = _pick_cover(p.covers)


async def add_covers(
    preview_id: str, found: list[CoverCandidate], *, choose: str | None = None
) -> Preview:
    """Add covers found or supplied through the API (POST /covers/…). Raises PreviewNotFound."""
    ctx = await _ctx_for(preview_id)
    async with ctx.lock:
        _merge_covers(ctx, found, choose)
        await _refresh(ctx, with_paths=False)
        return ctx.preview


# == T19: chapters, sponsorblock ==
# Album in one video: when the pasted video has chapters that look like songs, every chapter
# becomes a track (origin CHAPTER, key "<video_id>#c<n>", n counted from 1) of an album built
# from the video; Deezer and MusicBrainz then run as for a YT Music album.
# SponsorBlock: the segments of the pasted video are looked up through fetch.py (hash-prefix
# API, the same request yt-dlp sends) and the seconds to cut are shown per track; tracks get
# `sponsorblock_cut_s` only while SponsorBlock is on, so MusicBrainz compares cut lengths.
# The data lives in sources[YOUTUBE]: "chapters" (album summary) and "sponsorblock"
# ({"enabled", "categories", "status", "segments", "cuts", "total_s"}).
#
# Hooks in the code above: `_stage_video` (chapter albums branch off after the full
# extraction), `_track_summary` / `_track_from_summary` (chapter fields survive a restart)
# and `_remember` (a restored chapter preview gets its album state back). See
# progress/T19.md.
#
# SponsorBlock API checked on 2026-12-10: https://wiki.sponsor.ajay.app/w/API_Docs
# (GET /api/skipSegments/<sha256 prefix>?service=&categories=&actionTypes=, answer: list of
# {videoID, segments: [{segment: [start, end], category, actionType, videoDuration}]}) and
# yt-dlp 2026.12.06 postprocessor/sponsorblock.py (same request, 4 hash characters,
# segments of a video with a different length are ignored).

CHAPTERS_MIN = 3  # fewer chapters: an ordinary video (intro / song / outro)
CHAPTER_ALBUM_MIN_S = 360.0
CHAPTER_MIN_AVG_S = 60.0
SPONSORBLOCK_API = "https://sponsor.ajay.app/api/skipSegments/"
_CHAPTER_NUMBER_RE = re.compile(r"^\s*(?:track\s*)?(\d{1,3})\s*(?:[.):\-–—]\s*|\s+)(\S.*)$", re.I)
_ALBUM_NOISE_RE = re.compile(
    r"\s*[\(\[][^\)\]]*\b(?:full\s+(?:album|ep)|album\s+completo|ca[łl]y\s+album|"
    r"pe[łl]ny\s+album|official\s+audio)\b[^\)\]]*[\)\]]|\s+[-–—|]?\s*full\s+(?:album|ep)\s*$",
    re.IGNORECASE,
)


def album_chapters(info: dict) -> list[dict] | None:
    """Chapters of a video that looks like a whole album, else None."""
    raw = info.get("chapters")
    if not isinstance(raw, list) or len(raw) < CHAPTERS_MIN:
        return None
    chapters: list[dict] = []
    for ch in raw:
        if not isinstance(ch, dict):
            return None
        start, end = ch.get("start_time"), ch.get("end_time")
        if not isinstance(start, int | float) or not isinstance(end, int | float) or end <= start:
            return None
        chapters.append(
            {"start": float(start), "end": float(end), "title": str(ch.get("title") or "")}
        )
    total = chapters[-1]["end"] - chapters[0]["start"]
    if total < CHAPTER_ALBUM_MIN_S or total / len(chapters) < CHAPTER_MIN_AVG_S:
        return None
    return chapters


def chapter_titles(titles: list[str]) -> list[tuple[str, str]]:
    """(artist, title) per chapter; artist "" = the album artist.

    "01. Title" numbering is dropped when every chapter is numbered in order (so "99 Problems"
    alone keeps its number); "Artist - Title" is split when every chapter has that shape.
    """
    clean = [t.strip() for t in titles]
    numbered = [_CHAPTER_NUMBER_RE.match(t) for t in clean]
    if clean and all(numbered):
        numbers = [int(m.group(1)) for m in numbered if m]
        if numbers == list(range(numbers[0], numbers[0] + len(numbers))):
            clean = [m.group(2).strip() for m in numbered if m]
    dashed = [_DASH_TITLE_RE.match(t) for t in clean]
    if clean and all(dashed):
        return [(m.group(1), m.group(2)) for m in dashed if m]
    return [("", t or tr("Rozdział {i}", i=i)) for i, t in enumerate(clean, 1)]


def album_title(title: str) -> str:
    """Video title without "(Full Album)" style noise."""
    return _ALBUM_NOISE_RE.sub("", title).strip() or title.strip()


_BY_TITLE_RE = re.compile(r"^\s*(.+?)\s+by\s+(.+?)\s*$", re.IGNORECASE)
_MIN_BY_ARTIST_LEN = 3


def _squash(text: str) -> str:
    return re.sub(r"\W+", "", text.casefold())


def _album_by_artist(info: dict, title: str) -> tuple[str, str] | None:
    """("Album", "Artist") from a title "Album by Artist" (user decision 2026-12-11).

    Only when the artist also appears in the video tags or description, so that a title
    like "Stand by Me" is not split.
    """
    m = _BY_TITLE_RE.match(album_title(title))
    if not m:
        return None
    album, artist = m.group(1).strip(), m.group(2).strip()
    key = _squash(artist)
    if len(key) < _MIN_BY_ARTIST_LEN:
        return None
    tags = {_squash(str(t)) for t in info.get("tags") or []}
    words = {_squash(w) for w in str(info.get("description") or "").split()}
    return (album, artist) if key in tags or key in words else None


def chapter_release(info: dict, video_id: str, chapters: list[dict]) -> ReleaseMeta:
    """Album from a video with chapters: one CHAPTER track per chapter.

    Artist: video artist fields, "Artist - Album" title, "Album by Artist" title, else the
    channel.
    """
    artist, title = _artist_title(info)
    raw_title = str(info.get("title") or "")
    if title == raw_title and not (info.get("artists") or info.get("artist")):
        by = _album_by_artist(info, raw_title)
        if by is not None:
            title, artist = by
    year = info.get("release_year")
    parsed = chapter_titles([ch["title"] for ch in chapters])
    tracks = [
        TrackMeta(
            key=f"{video_id}#c{i}",
            video_id=video_id,
            chapter_index=i,
            title=t_title,
            artist=t_artist or artist,
            duration_s=round(ch["end"] - ch["start"], 3),
            track_number=i,
            disc_number=None,
            origin=AudioOrigin.CHAPTER,
            chapter_start_s=ch["start"],
            chapter_end_s=ch["end"],
        )
        for i, (ch, (t_artist, t_title)) in enumerate(zip(chapters, parsed, strict=True), 1)
    ]
    return ReleaseMeta(
        album=album_title(title),
        album_artist=artist,
        release_year=year if isinstance(year, int) and 1000 < year < 3000 else None,
        total_tracks=len(tracks),
        total_discs=1,
        compilation=False,
        mb_release_id=None,
        mb_release_group_id=None,
        tracks=tracks,
    )


def merge_ranges(ranges: list[list[float]] | list[tuple[float, float]]) -> list[list[float]]:
    """Sorted, non-overlapping [start, end] ranges."""
    out: list[list[float]] = []
    for start, end in sorted((float(s), float(e)) for s, e in ranges if e > s):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return out


def cut_within(ranges: list[list[float]], start: float, end: float) -> float:
    """Seconds of `ranges` (merged) that fall inside [start, end]."""
    return round(sum(max(0.0, min(e, end) - max(s, start)) for s, e in ranges), 3)


def sponsorblock_defaults() -> tuple[list[str], bool]:
    """Categories to cut and whether SponsorBlock is on for a new download (settings)."""
    try:
        categories = list(settings_mod.get_settings().get("sponsorblock_categories") or [])
        enabled = settings_mod.resolve_job_options(None)["sponsorblock"] is not None
    except Exception:  # broken settings must not break the preview
        log.exception("Reading SponsorBlock settings failed")
        categories, enabled = [], True
    categories = [c for c in categories if c not in settings_mod.SPONSORBLOCK_NOT_CUT]
    return categories or list(settings_mod.SPONSORBLOCK_CUT_CATEGORIES), enabled


async def sponsor_segments(
    video_id: str, duration: float | None, categories: list[str]
) -> list[list[float]] | None:
    """Merged segments to cut from a video; None when SponsorBlock could not be asked."""
    import hashlib
    import json

    prefix = hashlib.sha256(video_id.encode("ascii", "replace")).hexdigest()[:4]
    params = {
        "service": "YouTube",
        "categories": json.dumps(sorted(categories)),
        "actionTypes": json.dumps(["skip"]),
    }
    try:
        data = await fetch.get_json(SPONSORBLOCK_API + prefix, params=params, kind="search")
    except fetch.FetchError as exc:
        if exc.status == 404:  # the API answers 404 when it has no segments
            return []
        log.warning("SponsorBlock lookup for %s failed: %s", video_id, exc.message_pl)
        return None
    except Exception:
        log.exception("SponsorBlock lookup for %s failed", video_id)
        return None
    found: list[list[float]] = []
    for item in data if isinstance(data, list) else []:
        if not isinstance(item, dict) or item.get("videoID") != video_id:
            continue
        for seg in item.get("segments") or []:
            if not isinstance(seg, dict) or seg.get("category") not in categories:
                continue
            if seg.get("actionType", "skip") != "skip":
                continue
            span = seg.get("segment")
            if not (isinstance(span, list) and len(span) == 2):
                continue
            if not all(isinstance(v, int | float) for v in span):
                continue
            start, end = float(span[0]), float(span[1])
            known = seg.get("videoDuration")
            if duration and isinstance(known, int | float) and known and abs(known - duration) > 5:
                continue  # submitted for another version of the video (yt-dlp does the same)
            if start <= 1:
                start = 0.0
            if duration:
                end = duration if duration - end <= 1 else min(end, duration)
            found.append([start, end])
    return merge_ranges(found)


def _sb_state(ctx: _Ctx) -> dict | None:
    data = ctx.preview.sources.get(Source.YOUTUBE)
    sb = data.get("sponsorblock") if isinstance(data, dict) else None
    return sb if isinstance(sb, dict) else None


def _video_tracks(ctx: _Ctx) -> list[TrackMeta]:
    """Tracks whose audio is the pasted video (the video itself or its chapters)."""
    chapters = [t for t in (ctx.yt.tracks if ctx.yt else []) if t.origin is AudioOrigin.CHAPTER]
    if chapters:
        return chapters
    return [ctx.video_track] if ctx.video_track is not None else []


def apply_sponsorblock(ctx: _Ctx) -> None:
    """Seconds to cut per track (shown always, applied to tracks only when enabled)."""
    sb = _sb_state(ctx)
    if sb is None:
        return
    ranges = merge_ranges(sb.get("segments") or [])
    cuts: dict[str, float] = {}
    for t in _video_tracks(ctx):
        if t.origin is AudioOrigin.CHAPTER:
            cut = cut_within(ranges, t.chapter_start_s or 0.0, t.chapter_end_s or 0.0)
        else:
            cut = cut_within(ranges, 0.0, float("inf"))
        cuts[t.key] = cut
        t.sponsorblock_cut_s = cut if sb.get("enabled") else 0.0
    sb["cuts"] = cuts
    sb["total_s"] = cut_within(ranges, 0.0, float("inf"))
    youtube = ctx.preview.sources.get(Source.YOUTUBE)
    if isinstance(youtube, dict) and ctx.video_track is not None and "track" in youtube:
        youtube["track"] = _track_summary(ctx.video_track)


def _store_segments(ctx: _Ctx, segments: list[list[float]] | None) -> None:
    sb = _sb_state(ctx)
    if sb is None:
        return
    sb["status"] = "error" if segments is None else "ok"
    sb["segments"] = segments or []
    apply_sponsorblock(ctx)


def _use_chapters(ctx: _Ctx, release: ReleaseMeta) -> None:
    """Show the chapter album (call under ctx.lock); Deezer and MusicBrainz follow."""
    ctx.yt = ctx.official_release = release
    ctx.official_track = None
    ctx.audio_reasons = None
    ctx.version = "official"
    ctx.preview.source_status.pop(Source.YTMUSIC, None)
    ctx.preview.match = MatchResult("pending", Source.YTMUSIC, [], [])


async def set_sponsorblock(preview_id: str, enabled: bool) -> Preview:
    """Turn SponsorBlock on or off for one preview (switch in "Szczegóły").

    Raises PreviewNotFound and PreviewError (preview without audio from a video).
    """
    ctx = await _ctx_for(preview_id)
    async with ctx.lock:
        sb = _sb_state(ctx)
        if sb is None:
            raise PreviewError(tr("SponsorBlock działa tylko dla dźwięku z filmu."))
        sb["enabled"] = bool(enabled)
        apply_sponsorblock(ctx)
        await _refresh(ctx)
        return ctx.preview


# == end T19 ==


# --------------------------------------------------------------------------- recompute


def _rebuild(ctx: _Ctx) -> None:
    """Layout, release and tracks from the sources and the user's choices."""
    p = ctx.preview
    tracks: list[TrackMeta]
    if ctx.link.kind is LinkKind.PLAYLIST:
        p.layout, p.release = LayoutMode.PLAYLIST, None
        tracks = copy.deepcopy(ctx.playlist_tracks)
    elif ctx.link.kind is LinkKind.VIDEO and not (
        ctx.version == "official" and ctx.official_release is not None
    ):
        p.layout, p.release = LayoutMode.SINGLE, None
        chosen = ctx.official_track if ctx.version == "official" else ctx.video_track
        tracks = [copy.deepcopy(chosen)] if chosen is not None else []
    elif ctx.yt is None:
        p.layout, p.release = LayoutMode.ALBUM, None
        tracks = []
    else:
        p.layout = LayoutMode.ALBUM
        sources = {Source.YTMUSIC: ctx.yt, Source.DEEZER: ctx.deezer, Source.MUSICBRAINZ: ctx.mb}
        merged, ctx.mismatches = merge.merge(sources, p.match)
        assert merged is not None
        for name, source in ctx.field_choices.items():
            rel = sources.get(source)
            if rel is not None:
                setattr(merged, name, getattr(rel, name))
        for name, value in ctx.release_patch.items():
            if name == "album_artist" and value != merged.album_artist:
                # Tracks credited to the album artist follow a manual change of it (user
                # decision 2026-12-11); guests and other artists stay.
                merged.tracks = [
                    replace(t, artist=value) if t.artist == merged.album_artist else t
                    for t in merged.tracks
                ]
            setattr(merged, name, value)
        tracks = merged.tracks
        if ctx.link.kind is LinkKind.VIDEO and ctx.official_track is not None:
            tracks = _video_album_track(ctx, merged)
        merged.tracks = tracks
        p.release = merged
    for t in tracks:
        t.selected = ctx.selected.get(t.key, True)
        t.name_override = ctx.names.get(t.key)
    if p.release is not None:
        p.release.tracks = copy.deepcopy(tracks)
    p.tracks = tracks
    p.sources[Source.USER] = _user_summary(ctx)


def _video_album_track(ctx: _Ctx, merged: ReleaseMeta) -> list[TrackMeta]:
    official = ctx.official_track
    video = ctx.video_track
    assert official is not None
    found = next((t for t in merged.tracks if t.video_id == official.video_id), None)
    if found is None and official.track_number is not None and ctx.yt is not None:
        # The album page may list the music video of this track, under another id.
        listed = next((t for t in ctx.yt.tracks if t.track_number == official.track_number), None)
        found = next((t for t in merged.tracks if listed and t.key == listed.key), None)
    track = copy.deepcopy(found or official)
    track.video_id = official.video_id
    track.duration_s = official.duration_s or track.duration_s
    track.key = video.key if video is not None else official.key
    track.origin = AudioOrigin.OFFICIAL
    track.original_video_id = official.original_video_id
    return [track]


async def _compute_paths(ctx: _Ctx) -> None:
    p = ctx.preview
    if not p.tracks:
        p.paths = {}
        return
    found = await _build_paths(ctx, p, p.tracks)
    if found is not None and saves_as_single(p):
        # The other tracks keep the album names they would get when selected.
        single = await _build_paths(ctx, as_single(p), [t for t in p.tracks if t.selected])
        found = None if single is None else found | single
    if found is not None:
        p.paths = found


async def _build_paths(
    ctx: _Ctx, p: Preview, tracks: list[TrackMeta]
) -> dict[str, PathResult] | None:
    payload = {
        "layout": p.layout.value,
        "release": to_dict(p.release),
        "tracks": to_dict(tracks),
        "template": ctx.options["template"],
        "ext": ctx.options["format"],
        "playlist_name": p.playlist_name,
        "folder_override": p.folder_override,
        "existing": [],
        "collision_policy": ctx.collision_policy,
        "existing_folder": await asyncio.to_thread(
            existing_folder, p, ctx.options["target_root"], ctx.options["template"]
        ),
        "playlists_folder": playlists.folder(ctx.options["target_root"]),
    }
    helper = pool.get_pool()
    result = await helper.helper("naming.build_paths", payload)
    if "error" in result:
        log.warning("build_paths failed: %s", (result.get("error") or {}).get("detail"))
        return None
    first = result.get("paths") or {}
    folders = sorted({str(Path(v["rel_path"]).parent) for v in first.values()})
    existing = await asyncio.to_thread(_existing_files, ctx.options["target_root"], folders)
    if existing:
        payload["existing"] = existing
        result = await helper.helper("naming.build_paths", payload)
        if "error" in result:
            log.warning("build_paths failed: %s", (result.get("error") or {}).get("detail"))
            return None
    return {k: from_dict(PathResult, v) for k, v in (result.get("paths") or {}).items()}


def _existing_files(target_root: str, folders: list[str]) -> list[str]:
    """Relative paths of files already present in the target folders of the tracks."""
    found: list[str] = []
    for folder in folders:
        if folder in ("", "."):
            continue
        try:
            directory = paths.safe_join(target_root, folder)
        except paths.PathError:
            continue
        if not directory.is_dir():
            continue
        with contextlib.suppress(OSError):
            for entry in directory.iterdir():
                if entry.is_file():
                    found.append(f"{folder}/{entry.name}")
                if len(found) >= MAX_EXISTING_FILES:
                    return found
    return found


def _find_duplicate(p: Preview) -> dict | None:
    """Album already in the library; one rule for the preview and the library (T20).

    An album cut from one video is also recognised by the video: its names come only from the
    video title, so names corrected before the first download would hide it.
    """
    from app import library

    r = p.release
    assert r is not None
    found = library.find_duplicate(r.album_artist, r.album, r.mb_release_id)
    if found is None:
        chapter = next((t for t in p.tracks if t.origin is AudioOrigin.CHAPTER), None)
        if chapter is not None:
            found = library.find_chapter_album(chapter.video_id)
    return found


def existing_folder(p: Preview, target_root: str, template: str) -> str | None:
    """Folder of the previewed album in the library (one rule for the preview and the job)."""
    from app import library

    if p.layout is not LayoutMode.ALBUM or p.release is None:
        return None
    r = p.release
    return library.existing_album_folder(
        r.album_artist, r.album, r.mb_release_id, target_root, template
    )


def _mb_finished(p: Preview) -> bool:
    return p.source_status.get(Source.MUSICBRAINZ, "ok") != "pending"


def _issues(ctx: _Ctx) -> list[Issue]:
    p = ctx.preview
    previous = {i.id: i for i in p.issues}
    out: list[Issue] = []

    def add(issue: Issue) -> None:
        old = previous.get(issue.id)
        if old is not None and old.resolved in {a.id for a in issue.actions}:
            issue.resolved = old.resolved
        out.append(issue)

    if ctx.audio_reasons is not None and ctx.official_track is not None:
        t = ctx.official_track
        add(
            Issue(
                id="audio_match",
                kind="audio_match",
                message=(
                    tr(
                        "Nie ma pewności, czy „{artist} – {title}” z YouTube Music to ten sam utwór co film. ",
                        artist=t.artist,
                        title=t.title,
                    )
                    + " ".join(ctx.audio_reasons)
                ).strip(),
                actions=[
                    IssueAction("use_official", tr("Użyj oficjalnego audio")),
                    IssueAction("keep_video", tr("Zostaw film")),
                ],
                track_key=t.key,
            )
        )

    for key, state in ctx.album_audio.items():
        if state.status == "confident":
            continue
        v = state.video
        label = tr("„{artist} – {title}”", artist=v.artist, title=v.title)
        if state.official is not None:
            o = state.official
            message = tr(
                "W albumie YouTube Music utwór {label} to film, a nie oficjalne audio. Nie ma pewności, czy znalezione „{artist} – {title}” to ten sam utwór. ",
                label=label,
                artist=o.artist,
                title=o.title,
            )
            actions = [
                IssueAction("use_official", tr("Użyj oficjalnego audio")),
                IssueAction("keep_video", tr("Zostaw film")),
            ]
        else:
            message = tr(
                "W albumie YouTube Music utwór {label} to film, a nie oficjalne audio. Zostanie pobrany dźwięk z filmu. ",
                label=label,
            )
            actions = [IssueAction("keep_video", tr("Zostaw film"))]
        add(
            Issue(
                id=f"audio_match:{key}",
                kind="audio_match",
                message=(message + " ".join(state.reasons)).strip(),
                actions=actions,
                track_key=key,
            )
        )

    album = p.layout is LayoutMode.ALBUM and p.release is not None
    if album and ctx.deezer_other is not None:
        add(replace(ctx.deezer_other, resolved=None))

    if album and p.match.status == "uncertain" and p.match.candidates:
        fallback = Source.DEEZER if ctx.deezer is not None else Source.YTMUSIC
        actions = [
            IssueAction(
                f"use:{c.ref}",
                _candidate_label(
                    c.album_artist, c.album, c.release_year, c.total_tracks, c.differences
                ),
            )
            for c in p.match.candidates
        ]
        actions += [
            IssueAction("keep", tr(SOURCE_LABELS_FROM[fallback])),
            IssueAction("manual", tr("Wybierz ręcznie")),
        ]
        add(
            Issue(
                id="release_match",
                kind="release_match",
                message=tr("Niepewne dopasowanie albumu w MusicBrainz. ")
                + " ".join(p.match.reasons),
                actions=actions,
            )
        )

    if album and _mb_finished(p):
        for m in merge.important(ctx.mismatches):
            name = m["field"]
            if name in ctx.release_patch:
                continue
            values = {Source(s): v for s, v in m["values"].items()}
            ordered = sorted(values, key=lambda s: s.value != m["chosen"])
            shown = ", ".join(
                tr("{source}: „{value}”", source=SOURCE_NAMES[s], value=values[s]) for s in ordered
            )
            add(
                Issue(
                    id=f"mismatch:{name}",
                    kind="mismatch",
                    message=tr(
                        "Źródła podają różne wartości ({field_labels}): {shown}.",
                        field_labels=tr(FIELD_LABELS[name]),
                        shown=shown,
                    ),
                    actions=[
                        IssueAction(f"source:{s.value}", tr(SOURCE_LABELS_FROM[s])) for s in ordered
                    ],
                )
            )

    # Only selected tracks count (also those already renamed by "Dodaj numer"); an unselected
    # one still shows "plik już istnieje" in its row.
    selected = {t.key for t in p.tracks if t.selected}
    collisions = [
        k
        for k, r in p.paths.items()
        if k in selected
        and (r.collision or any(begins_like(x, NUMBERED_CLASH) for x in r.problems))
    ]
    if collisions:
        collision = Issue(
            id="collision",
            kind="collision",
            message=(
                tr(
                    "Pliki już istnieją albo mają tę samą nazwę ({n}). Domyślnie zostaną pominięte.",
                    n=len(collisions),
                )
            ),
            actions=[
                IssueAction("skip", tr("Pomiń")),
                IssueAction("overwrite", tr("Nadpisz")),
                IssueAction("number", tr("Dodaj numer")),
            ],
        )
        add(collision)
        if collision.resolved is None:  # the issue was hidden while its tracks were unselected
            collision.resolved = ctx.collision_resolved

    if album and ctx.duplicate is not None:
        add(
            Issue(
                id="duplicate",
                kind="duplicate",
                message=tr(
                    "Ten album jest już w bibliotece: {folder_path}.",
                    folder_path=ctx.duplicate["folder_path"],
                ),
                actions=[
                    IssueAction("download", tr("Pobierz mimo to")),
                    IssueAction("cancel", tr("Anuluj")),
                ],
            )
        )

    covers_done = ctx.covers_pending == 0 and p.source_status.get(Source.DEEZER) != "pending"
    if p.layout is not LayoutMode.PLAYLIST and p.tracks and covers_done:
        if not any(_big(c) for c in p.covers):
            if p.covers:
                largest = max(p.covers, key=lambda c: c.width * c.height)
                message = tr(
                    "Brak okładki o rozdzielczości co najmniej {cover_min_px}×{cover_min_px} (największa: {width}×{height}).",
                    cover_min_px=COVER_MIN_PX,
                    width=largest.width,
                    height=largest.height,
                )
                actions = [
                    IssueAction("keep", tr("Zostaw tę okładkę")),
                    IssueAction("choose", tr("Wybierz inną okładkę")),
                ]
            else:
                message = tr("Nie znaleziono okładki.")
                actions = [IssueAction("keep", tr("Pobierz bez okładki"))]
            add(Issue(id="cover_low_res", kind="cover_low_res", message=message, actions=actions))

    ids = {i.id for i in out}
    # A resolved issue stays listed when its cause is gone; not the collision, whose count
    # follows the selection (its choice is kept in ctx.collision_resolved).
    # Nor the question about the album already there when a single is saved instead.
    gone = {"collision", "duplicate"} if saves_as_single(p) else {"collision"}
    out += [
        i for i in p.issues if i.resolved is not None and i.id not in ids and i.kind not in gone
    ]
    return out


def _candidate_label(
    artist: str, album: str, year: int | None, total: int, differences: list[str]
) -> str:
    label = tr("Użyj: {artist} – {album}", artist=artist, album=album)
    details = [str(year)] if year else []
    details.append(f"{total} utw.")
    details += differences
    return f"{label} ({', '.join(details)})"


async def _refresh(ctx: _Ctx, *, with_paths: bool = True) -> None:
    """Recompute everything derived, store and publish (call under ctx.lock)."""
    p = ctx.preview
    _rebuild(ctx)
    if with_paths or not p.paths:
        await _compute_paths(ctx)
    if (
        ctx.collision_resolved == "overwrite"
        and not _files_in_the_way(p).items() <= (ctx.overwrite_files or {}).items()
    ):
        # Names, folder, format or selection changed: other files would be lost, so ask again.
        ctx.overwrite_files = ctx.overwrite_files or {}  # an older preview has no list
        _forget_collision(ctx)
        p.sources[Source.USER] = _user_summary(ctx)
        if ctx.collision_policy == "number":
            await _compute_paths(ctx)
    album = saved_view(p).layout is LayoutMode.ALBUM and p.release is not None
    if album and not ctx.allow_duplicate:
        ctx.duplicate = await asyncio.to_thread(_find_duplicate, p)
    else:
        ctx.duplicate = None
    p.issues = _issues(ctx)
    pending = [s for s, st in p.source_status.items() if st == "pending"]
    blocking = [s for s in pending if not (p.layout is LayoutMode.PLAYLIST and s is Source.YTMUSIC)]
    p.auto_ready = (
        bool(p.tracks)
        and not blocking
        and ctx.covers_pending == 0
        and all(i.resolved is not None for i in p.issues)
        and not any(i.resolved == "cancel" for i in p.issues)
    )
    await asyncio.to_thread(store_preview, p)
    events.publish(f"preview:{p.id}", "preview.updated", to_dict(p))
    if not pending and ctx.covers_pending == 0:
        ctx.settled.set()


# --------------------------------------------------------------------------- PATCH


_PATCH_KEYS = frozenset(
    {
        "release",
        "selected",
        "names",
        "folder",
        "issue",
        "cover",
        "track_version",
        "format",
        "template",
        "target_root",
        "save_as",
    }
)


def _check_release(ctx: _Ctx, value: Any) -> dict:
    if ctx.preview.layout is not LayoutMode.ALBUM or ctx.preview.release is None:
        raise PreviewError(
            tr("Ten podgląd nie jest albumem, więc nie ma pól albumu do poprawienia.")
        )
    if not isinstance(value, dict):
        raise PreviewError(tr("Nieprawidłowe dane albumu."))
    unknown = set(value) - {"album", "album_artist", "release_year"}
    if unknown:
        raise PreviewError(tr("Nieznane pola albumu: {items}.", items=", ".join(sorted(unknown))))
    out: dict[str, Any] = {}
    for name in ("album", "album_artist"):
        if name in value:
            text = value[name]
            if not isinstance(text, str) or not text.strip() or len(text) > MAX_ALBUM_FIELD_LEN:
                raise PreviewError(
                    tr("Tytuł albumu nie może być pusty.")
                    if name == "album"
                    else tr("Wykonawca albumu nie może być pusty.")
                )
            out[name] = text.strip()
    if "release_year" in value:
        year = value["release_year"]
        if year is not None and (
            isinstance(year, bool) or not isinstance(year, int) or not 1000 <= year <= 2999
        ):
            raise PreviewError(tr("Rok wydania musi być liczbą czterocyfrową."))
        out["release_year"] = year
    return out


def _check_track_map(value: Any, keys: set[str], kind: type) -> dict:
    if not isinstance(value, dict):
        raise PreviewError(tr("Nieprawidłowa lista utworów."))
    for key, item in value.items():
        if key not in keys:
            raise PreviewError(tr("Nie ma takiego utworu w podglądzie."))
        if not isinstance(item, kind):
            raise PreviewError(tr("Nieprawidłowa wartość dla utworu."))
    return dict(value)


def _check_names(value: Any, keys: set[str]) -> dict[str, str | None]:
    if not isinstance(value, dict):
        raise PreviewError(tr("Nieprawidłowe nazwy plików."))
    out: dict[str, str | None] = {}
    for key, name in value.items():
        if key not in keys:
            raise PreviewError(tr("Nie ma takiego utworu w podglądzie."))
        if name is None or (isinstance(name, str) and not name.strip()):
            out[key] = None
        elif isinstance(name, str) and len(name) <= MAX_NAME_LEN and "\x00" not in name:
            out[key] = name.strip()
        else:
            raise PreviewError(
                tr(
                    "Nazwa pliku może mieć najwyżej {max_name_len} znaków.",
                    max_name_len=MAX_NAME_LEN,
                )
            )
    return out


def _check_folder(value: Any) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    if not isinstance(value, str) or len(value) > MAX_FOLDER_LEN or "\x00" in value:
        raise PreviewError(tr("Nieprawidłowa nazwa folderu."))
    text = value.strip()
    if text.startswith(("/", "\\", "~")) or re.match(r"^[A-Za-z]:", text):
        raise PreviewError(tr("Folder albumu musi być ścieżką względną (bez / na początku)."))
    if any(part.strip() == ".." for part in re.split(r"[\\/]", text)):
        raise PreviewError(tr("Folder albumu nie może zawierać „..”."))
    return text


def _check_cover(p: Preview, value: Any) -> str:
    if not isinstance(value, str) or all(c.id != value for c in p.covers):
        raise PreviewError(tr("Nie ma takiej okładki w podglądzie."))
    return value


def _check_versions(ctx: _Ctx, value: Any) -> dict[str, str]:
    if not isinstance(value, dict):
        raise PreviewError(tr("Nieprawidłowy wybór wersji utworu."))
    video = ctx.video_track
    for key, version in value.items():
        if video is None or key != video.key:
            raise PreviewError(tr("Nie ma takiego utworu w podglądzie."))
        if version not in ("official", "original"):
            raise PreviewError(tr("Wersja utworu to „official” albo „original”."))
        if version == "official" and ctx.official_track is None:
            raise PreviewError(tr("Nie znaleziono oficjalnego audio dla tego filmu."))
    return dict(value)


def _check_options(patch: dict) -> dict:
    out: dict[str, Any] = {}
    if "format" in patch:
        try:
            out["format"] = Format(patch["format"]).value
        except ValueError:
            raise PreviewError(tr("Format to opus, m4a albo mp3.")) from None
    try:
        if "template" in patch:
            out["template"] = settings_mod.validate_template(patch["template"])
        if "target_root" in patch:
            out["target_root"] = settings_mod.check_target_root(patch["target_root"])
    except ValueError as exc:
        raise PreviewError(str(exc)) from None
    return out


def _check_save_as(p: Preview, value: Any) -> Literal["album", "single"]:
    if p.layout is not LayoutMode.ALBUM or p.release is None:
        raise PreviewError(tr("Ten podgląd nie jest albumem, więc nie ma wyboru zapisu."))
    if value not in ("album", "single"):
        raise PreviewError(tr("Zapisać można jako „album” albo „single”."))
    return value


def _check_issue(p: Preview, value: Any) -> tuple[Issue, str, Any]:
    if not isinstance(value, dict) or not isinstance(value.get("id"), str):
        raise PreviewError(tr("Nieprawidłowe rozstrzygnięcie sprawy."))
    issue = next((i for i in p.issues if i.id == value["id"]), None)
    if issue is None:
        raise PreviewError(tr("Nie ma takiej sprawy do sprawdzenia."))
    action = value.get("action")
    if action not in {a.id for a in issue.actions}:
        raise PreviewError(tr("Nieznane rozwiązanie tej sprawy."))
    return issue, action, value.get("value")


async def _apply_issue(ctx: _Ctx, issue: Issue, action: str, value: Any) -> None:
    p = ctx.preview
    if issue.kind == "audio_match" and issue.track_key in ctx.album_audio:
        _use_album_audio(ctx, issue.track_key, official=action == "use_official")
        _store_yt_summary(ctx)
    elif issue.kind == "audio_match":
        _set_version(
            ctx, {issue.track_key or "": "official" if action == "use_official" else "original"}
        )
    elif issue.kind == "release_match":
        if action.startswith("use:"):
            await _use_ref(ctx, action[4:])
        elif action == "manual" and isinstance(value, str):
            await _use_ref(ctx, value)
        elif action == "manual" and isinstance(value, dict):
            ctx.release_patch.update(_check_release(ctx, value))
        elif action == "manual" and value is not None:
            raise PreviewError(tr("Nieprawidłowy wybór wydania."))
    elif issue.kind == "mismatch":
        ctx.field_choices[issue.id.split(":", 1)[1]] = Source(action.split(":", 1)[1])
    elif issue.kind == "collision":
        ctx.collision_policy = ctx.collision_resolved = action
    elif issue.kind == "cover_low_res" and action == "choose":
        if value is not None:
            p.chosen_cover = _check_cover(p, value)
            ctx.user_cover = True
    issue.resolved = action


async def _use_ref(ctx: _Ctx, ref: str) -> None:
    """Use a release chosen by the user: a MusicBrainz MBID or a Deezer album id."""
    p = ctx.preview
    try:
        if _MBID_RE.match(ref):
            release = await musicbrainz.fetch_release(ref)
            ctx.mb = release
            p.sources[Source.MUSICBRAINZ] = _summary(release, ref)
            p.match = MatchResult(
                status=p.match.status if p.match.status != "pending" else "uncertain",
                chosen=Source.MUSICBRAINZ,
                candidates=p.match.candidates,
                reasons=[*p.match.reasons, tr("Wydanie z MusicBrainz wybrane ręcznie.")],
            )
        elif _DEEZER_ID_RE.match(ref):
            release = await deezer.get_album(ref)
            ctx.deezer, ctx.deezer_ref = release, ref
            p.sources[Source.DEEZER] = _summary(release, ref)
            p.source_status[Source.DEEZER] = "ok"
            if release.cover_url:
                _add_cover(ctx, release.cover_url, Source.DEEZER)
        else:
            raise PreviewError(tr("Nieprawidłowy identyfikator wydania."))
    except fetch.FetchError as exc:
        raise PreviewError(exc.message_pl) from None


# --------------------------------------------------------------------------- restore


async def _ctx_for(preview_id: str) -> _Ctx:
    ctx = _ctxs.get(preview_id)
    if ctx is not None:
        return ctx
    p = await asyncio.to_thread(load_preview, preview_id)
    if p is None:
        raise PreviewNotFound(preview_id)
    ctx = _restore(p)
    _remember(ctx)
    return ctx


def _restore(p: Preview) -> _Ctx:
    """Rebuild the working state of a stored preview (after a restart)."""
    link = links.classify(p.url)
    options = _default_options()
    ext = next((Path(r.rel_path).suffix.lstrip(".") for r in p.paths.values()), "")
    if ext in {f.value for f in Format}:
        options["format"] = ext
    ctx = _Ctx(preview=p, link=link, options=options, enrich_started=True)
    ctx.collision_policy = options["collision_policy"]
    for source, state in p.source_status.items():
        if state == "pending":  # the work died with the old server process
            p.source_status[source] = "error"
    ytm = p.sources.get(Source.YTMUSIC) or {}
    if link.kind is LinkKind.PLAYLIST:
        ctx.playlist_tracks = copy.deepcopy(p.tracks)
    elif link.kind is LinkKind.VIDEO:
        video = (p.sources.get(Source.YOUTUBE) or {}).get("track")
        ctx.video_track = _track_from_summary(video) if video else None
        if ctx.video_track is not None:
            ctx.video_track.origin = AudioOrigin.VIDEO
        if ytm.get("track"):
            official = _track_from_summary(ytm["track"])
            official.key = ctx.video_track.key if ctx.video_track else official.key
            if ctx.video_track and official.video_id != ctx.video_track.video_id:
                official.original_video_id = ctx.video_track.video_id
            ctx.official_track = official
            ctx.official_release = _release_from_summary(ytm)
        if p.tracks and p.tracks[0].origin is AudioOrigin.OFFICIAL:
            ctx.version = "official"
        if ctx.version == "official" and ctx.official_release is not None:
            ctx.yt = ctx.official_release
    else:
        ctx.yt = _release_from_summary(ytm)
        ctx.album_audio = _album_audio_from_summary(ytm.get("album_audio"))
    if ctx.yt is not None:
        ctx.deezer = _release_from_summary(p.sources.get(Source.DEEZER))
        ctx.mb = _release_from_summary(p.sources.get(Source.MUSICBRAINZ))
        ctx.deezer_ref = (p.sources.get(Source.DEEZER) or {}).get("ref")
    user = p.sources.get(Source.USER) or {}
    ctx.release_patch = dict(user.get("release") or {})
    ctx.user_cover = bool(user.get("cover"))
    ctx.allow_duplicate = bool(user.get("allow_duplicate"))
    missing = user.get("missing")
    if isinstance(missing, dict):
        ctx.missing = {str(f): [str(k) for k in keys] for f, keys in missing.items()}
    if user.get("save_as") == "single":
        ctx.save_as = "single"
    folder_gone = False
    if user.get("target_root") is not None:
        try:
            ctx.options["target_root"] = settings_mod.check_target_root(user["target_root"])
        except ValueError:  # removed from the config since then: back to the library
            folder_gone = True
    if user.get("collision") in {"skip", "overwrite", "number"}:
        ctx.collision_policy = ctx.collision_resolved = user["collision"]
    files = user.get("overwrite_files")
    if isinstance(files, dict):
        ctx.overwrite_files = {str(k): str(v) for k, v in files.items()}
    for t in p.tracks:
        ctx.selected[t.key] = t.selected
        if t.name_override:
            ctx.names[t.key] = t.name_override
    for issue in p.issues:
        if issue.id == "audio_match":  # single video (album tracks: ctx.album_audio)
            ctx.audio_reasons = []
        if issue.id == "deezer_artist":
            ctx.deezer_other = issue
        if issue.resolved is None:
            continue
        if issue.kind == "mismatch":
            ctx.field_choices[issue.id.split(":", 1)[1]] = Source(issue.resolved.split(":", 1)[1])
        elif issue.kind == "collision":
            ctx.collision_policy = ctx.collision_resolved = issue.resolved
    if folder_gone:
        _forget_collision(ctx)
    ctx.settled.set()
    return ctx
