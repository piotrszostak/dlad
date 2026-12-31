"""Incremental preview, issues and PATCH (T14). No network: sources and the pool are fakes."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
from pathlib import Path
from typing import Any

import pytest

from app import config, cover_sources, db, events, fetch, library, settings
from app import preview as pv
from app.metadata import deezer, musicbrainz, ytmusic
from app.models import (
    AudioOrigin,
    CoverCandidate,
    LayoutMode,
    MatchResult,
    ReleaseCandidate,
    ReleaseMeta,
    Source,
    TrackMeta,
    to_dict,
)
from tests.api_client import api_client

FIX = Path(__file__).resolve().parent / "fixtures"
ALBUM_URL = "https://music.youtube.com/browse/MPREb_yXhSI4FCUo6"
PLAYLIST_URL = "https://www.youtube.com/playlist?list=PLabcdefghijklmnop"
VIDEO_URL = "https://www.youtube.com/watch?v=AAAAAAAAAAA"
MBID = "11111111-2222-3333-4444-555555555555"
OTHER_MBID = "66666666-7777-8888-9999-000000000000"


def _load(*parts: str) -> Any:
    return json.loads(FIX.joinpath(*parts).read_text("utf-8"))


def album_audio(
    title: str, duration_s: float | None, status: str = "confident"
) -> tuple[TrackMeta, None, MatchResult]:
    """Official audio found for an album track that YT Music lists as a music video."""
    video_id = ("atv" + "".join(c for c in title if c.isalnum()))[:11].ljust(11, "x")
    track = TrackMeta(
        key=video_id,
        video_id=video_id,
        chapter_index=None,
        title=title,
        artist="Radiohead",
        duration_s=duration_s,
        track_number=None,
        disc_number=None,
    )
    reasons = [f"Wybrano oficjalne audio z YouTube Music: „Radiohead – {title}”."]
    return track, None, MatchResult(status, Source.YTMUSIC, [], reasons)  # type: ignore[arg-type]


def yt_album() -> ReleaseMeta:
    return ytmusic.parse_album(_load("ytmusic", "get_album__MPREb_yXhSI4FCUo6.json"))


def deezer_album() -> ReleaseMeta:
    return deezer.parse_album(
        _load("deezer", "album_14879699.json"), _load("deezer", "album_14879699_tracks.json")
    )


def mb_album(year: int = 1997, mbid: str = MBID) -> ReleaseMeta:
    rel = copy.deepcopy(yt_album())
    for i, t in enumerate(rel.tracks):
        t.key = f"mb:rec{i}"
        t.video_id = ""
        t.mb_recording_id = f"rec{i}"
    rel.release_year = year
    rel.mb_release_id = mbid
    rel.mb_release_group_id = "rg"
    rel.cover_url = None
    return rel


class FakePool:
    """Worker results by kind; build_paths runs the real naming code in this process."""

    def __init__(self, results: dict[str, dict] | None = None) -> None:
        self.results = results or {}
        self.calls: list[tuple[str, dict, str]] = []

    async def run(self, kind: str, payload: dict, *, job_id: str, on_event: Any) -> dict:
        self.calls.append((kind, payload, job_id))
        return copy.deepcopy(self.results[kind])

    async def helper(self, fn: str, payload: dict) -> dict:
        from app.worker import entry

        assert fn == "naming.build_paths"
        return entry._build_paths(payload)


class World:
    """Controls the fake sources of one test."""

    def __init__(self) -> None:
        self.events: list[tuple[str, str, dict]] = []
        self.cover_sizes: dict[str, int] = {}
        self.mb: tuple[MatchResult, ReleaseMeta | None] | Exception = (
            MatchResult("confident", Source.MUSICBRAINZ, [], []),
            mb_album(),
        )
        self.deezer_found = True
        self.deezer_gate: asyncio.Event | None = None
        # Deezer album credited to another artist (asked about when find_best finds nothing).
        self.deezer_other: ReleaseCandidate | None = None
        self.pool = FakePool()
        self.fetched: dict[str, ReleaseMeta] = {}
        self.official: tuple[TrackMeta | None, ReleaseMeta | None, MatchResult] | None = None
        self.track_releases: dict[str, ReleaseMeta | None] = {}
        self.pasted_official: dict[str, tuple[TrackMeta, ReleaseMeta | None, MatchResult]] = {}
        # Album tracks that are videos: title -> find_official result (default: confident).
        self.album_official: dict[str, tuple[TrackMeta | None, ReleaseMeta | None, MatchResult]]
        self.album_official = {}
        self.official_calls: list[tuple[str, str, float | None, str | None]] = []
        self.official_gate: asyncio.Event | None = None
        self.mb_references: list[ReleaseMeta] = []

    def updates(self) -> list[dict]:
        return [d for _t, kind, d in self.events if kind == "preview.updated"]


@pytest.fixture
def world(database: Any, monkeypatch: pytest.MonkeyPatch) -> World:
    w = World()
    pv._ctxs.clear()
    monkeypatch.setattr(
        events, "publish", lambda topic, kind, data: w.events.append((topic, kind, data))
    )

    async def album(link: Any) -> ReleaseMeta:
        return yt_album()

    async def find_best(artist: str, album: str, total: int | None = None) -> Any:
        if w.deezer_gate is not None:
            await w.deezer_gate.wait()
        if not w.deezer_found:
            return None
        rel = deezer_album()
        return deezer.to_candidate("14879699", rel), rel

    async def find_other_artist(artist: str, album: str, total: int | None) -> Any:
        return copy.deepcopy(w.deezer_other)

    async def get_album(album_id: str) -> ReleaseMeta:
        return deezer_album()

    async def match_release(
        reference: ReleaseMeta, *, fallback_source: Source, prefer_multi_disc: bool
    ) -> Any:
        w.mb_references.append(copy.deepcopy(reference))
        w.prefer_multi_disc = prefer_multi_disc
        if isinstance(w.mb, Exception):
            raise w.mb
        return copy.deepcopy(w.mb)

    async def fetch_release(mbid: str) -> ReleaseMeta:
        return copy.deepcopy(w.fetched[mbid])

    async def register_remote(url: str, source: Source) -> CoverCandidate:
        cid = hashlib.sha256(url.encode()).hexdigest()[:32]
        size = w.cover_sizes.get(source.value, 1000)
        return CoverCandidate(
            cid, source, size, size, f"/api/covers/{cid}/thumb", f"/api/covers/{cid}/full"
        )

    async def find_official(
        artist: str, title: str, duration_s: float | None, *, original_title: str | None = None
    ) -> Any:
        w.official_calls.append((artist, title, duration_s, original_title))
        if w.official_gate is not None:
            await w.official_gate.wait()
        if w.official is not None:
            return copy.deepcopy(w.official)
        if title in w.album_official:
            return copy.deepcopy(w.album_official[title])
        return album_audio(title, duration_s)

    async def track_release(video_id: str) -> ReleaseMeta | None:
        return copy.deepcopy(w.track_releases.get(video_id))

    async def pasted_official(video_id: str) -> Any:
        return copy.deepcopy(w.pasted_official.get(video_id))

    monkeypatch.setattr(ytmusic, "pasted_official", pasted_official)
    monkeypatch.setattr(ytmusic, "album", album)
    monkeypatch.setattr(ytmusic, "find_official", find_official)
    monkeypatch.setattr(ytmusic, "track_release", track_release)
    monkeypatch.setattr(deezer, "find_best", find_best)
    monkeypatch.setattr(deezer, "find_other_artist", find_other_artist)
    monkeypatch.setattr(deezer, "get_album", get_album)
    monkeypatch.setattr(musicbrainz, "match_release", match_release)
    monkeypatch.setattr(musicbrainz, "fetch_release", fetch_release)
    monkeypatch.setattr(pv.covers, "register_remote", register_remote)
    monkeypatch.setattr(pv.pool, "get_pool", lambda: w.pool)
    # == T18: no cover search (Cover Art Archive, iTunes) without network ==
    monkeypatch.setattr(cover_sources, "search", no_cover_search)
    return w


async def no_cover_search(*_args: object, **_kwargs: object) -> list[CoverCandidate]:
    return []


async def settled(url: str = ALBUM_URL) -> pv.Preview:
    pid = await pv.create_preview(url)
    p = await pv.wait_settled(pid, 5)
    assert p is not None
    await _drain(pid)
    return p


async def _drain(pid: str) -> None:
    ctx = pv._ctxs[pid]
    while running := [t for t in ctx.tasks if not t.done()]:
        await asyncio.gather(*running)


def issue(p: pv.Preview, issue_id: str) -> Any:
    return next((i for i in p.issues if i.id == issue_id), None)


# ------------------------------------------------------------------ album


async def test_album_first_preview_before_musicbrainz(world: World) -> None:
    world.deezer_gate = asyncio.Event()
    pid = await pv.create_preview(ALBUM_URL)
    for _ in range(500):
        await asyncio.sleep(0.01)
        if any(u["tracks"] for u in world.updates()):
            break
    first = next(u for u in world.updates() if u["tracks"])
    assert first["source_status"]["musicbrainz"] == "pending"
    assert first["source_status"]["ytmusic"] == "ok"
    assert first["layout"] == "album" and len(first["tracks"]) == 12
    assert first["paths"][first["tracks"][0]["key"]]["rel_path"] == (
        "Radiohead/OK Computer/01 - Airbag.opus"
    )
    assert first["auto_ready"] is False
    world.deezer_gate.set()
    p = await pv.wait_settled(pid, 5)
    assert p is not None
    await _drain(pid)
    statuses = [u["source_status"]["musicbrainz"] for u in world.updates()]
    assert statuses.index("ok") > statuses.index("pending")
    assert all(t == f"preview:{pid}" for t, _k, _d in world.events)
    last = world.updates()[-1]
    assert last["auto_ready"] is True and last["source_status"]["deezer"] == "ok"


async def test_album_confident_musicbrainz(world: World) -> None:
    p = await settled()
    assert p.match.status == "confident"
    assert p.release is not None and p.release.mb_release_id == MBID
    assert p.tracks[0].mb_recording_id == "rec0"
    assert p.tracks[0].key == p.tracks[0].video_id != ""
    assert p.issues == [] and p.auto_ready
    assert {c.source for c in p.covers} == {Source.YTMUSIC, Source.DEEZER}
    assert next(c for c in p.covers if c.id == p.chosen_cover).source is Source.DEEZER
    assert p.sources[Source.DEEZER]["ref"] == "14879699"
    assert p.sources[Source.MUSICBRAINZ]["mb_release_id"] == MBID
    stored = pv.load_preview(p.id)
    assert stored is not None and stored.auto_ready and stored.release is not None


async def test_musicbrainz_error_still_finishes(world: World) -> None:
    world.mb = fetch.FetchError("Serwis musicbrainz.org odpowiedział błędem 503.", status=503)
    p = await settled()
    assert p.source_status[Source.MUSICBRAINZ] == "error"
    assert p.release is not None and p.release.release_year == 1997  # Deezer
    assert p.auto_ready is True
    assert "MusicBrainz" in p.match.reasons[0]


async def test_deezer_missing_and_musicbrainz_not_found(world: World) -> None:
    world.deezer_found = False
    world.mb = (MatchResult("not_found", Source.YTMUSIC, [], ["MusicBrainz nie zna."]), None)
    p = await settled()
    assert p.source_status[Source.DEEZER] == "empty"
    assert p.source_status[Source.MUSICBRAINZ] == "empty"
    assert p.auto_ready is True
    assert [c.source for c in p.covers] == [Source.YTMUSIC]


def _deezer_other_artist(world: World) -> None:
    world.deezer_found = False
    world.deezer_other = ReleaseCandidate(
        Source.DEEZER, "14879699", "OK Computer", "Various Artists", None, 12, 1, []
    )
    world.mb = (MatchResult("not_found", Source.YTMUSIC, [], ["MusicBrainz nie zna."]), None)


async def test_deezer_album_of_another_artist_is_a_question(world: World) -> None:
    _deezer_other_artist(world)
    p = await settled()
    found = issue(p, "deezer_artist")
    assert found is not None and found.kind == "release_match" and found.resolved is None
    assert "„Various Artists”" in found.message and "„OK Computer”" in found.message
    assert [a.id for a in found.actions] == ["use:14879699", "skip"]
    assert p.source_status[Source.DEEZER] == "empty"
    assert not p.auto_ready  # nothing is taken from it until the user says so
    assert Source.DEEZER not in {c.source for c in p.covers}
    assert Source.DEEZER not in p.sources


async def test_deezer_album_of_another_artist_use(world: World) -> None:
    _deezer_other_artist(world)
    p = await settled()
    p = await pv.patch_preview(p.id, {"issue": {"id": "deezer_artist", "action": "use:14879699"}})
    await _drain(p.id)
    p = pv._ctxs[p.id].preview
    assert issue(p, "deezer_artist").resolved == "use:14879699"
    assert p.source_status[Source.DEEZER] == "ok"
    assert p.release is not None and p.release.release_year == 1997  # from Deezer
    assert Source.DEEZER in {c.source for c in p.covers}
    assert p.auto_ready


async def test_deezer_album_of_another_artist_skip_after_restart(world: World) -> None:
    _deezer_other_artist(world)
    p = await settled()
    pv._ctxs.clear()  # server restart: the question comes back from the stored preview
    p = await pv.patch_preview(p.id, {"issue": {"id": "deezer_artist", "action": "skip"}})
    assert issue(p, "deezer_artist").resolved == "skip"
    assert p.source_status[Source.DEEZER] == "empty"
    assert p.auto_ready


async def test_ytmusic_album_error(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(link: Any) -> ReleaseMeta:
        raise ytmusic.YTMusicError("Nie znaleziono tego albumu w YouTube Music.")

    monkeypatch.setattr(ytmusic, "album", broken)
    p = await settled()
    assert p.tracks == [] and p.auto_ready is False
    assert p.source_status[Source.YTMUSIC] == "error"
    assert p.match.reasons == ["Nie znaleziono tego albumu w YouTube Music."]


def _uncertain() -> tuple[MatchResult, ReleaseMeta]:
    cands = [
        ReleaseCandidate(Source.MUSICBRAINZ, MBID, "OK Computer", "Radiohead", 1997, 12, 1, []),
        ReleaseCandidate(
            Source.MUSICBRAINZ,
            OTHER_MBID,
            "OK Computer",
            "Radiohead",
            2009,
            14,
            1,
            ["2 utwory więcej"],
        ),
    ]
    return MatchResult("uncertain", Source.DEEZER, cands, ["Żadne wydanie nie pasuje."]), mb_album()


async def test_release_match_use_candidate(world: World) -> None:
    world.mb = _uncertain()
    world.fetched[OTHER_MBID] = mb_album(year=2009, mbid=OTHER_MBID)
    p = await settled()
    found = issue(p, "release_match")
    assert found is not None and not p.auto_ready
    ids = [a.id for a in found.actions]
    assert ids == [f"use:{MBID}", f"use:{OTHER_MBID}", "keep", "manual"]
    assert found.actions[2].label == "Zostaw z Deezera"
    assert p.release is not None and p.release.mb_release_id is None  # not guessed
    p = await pv.patch_preview(
        p.id, {"issue": {"id": "release_match", "action": f"use:{OTHER_MBID}"}}
    )
    assert p.release is not None and p.release.mb_release_id == OTHER_MBID
    assert p.match.chosen is Source.MUSICBRAINZ
    assert issue(p, "release_match").resolved == f"use:{OTHER_MBID}"
    # MB year 2009 differs from Deezer and YT Music -> mismatch issue
    assert issue(p, "mismatch:release_year") is not None


async def test_release_match_keep_and_manual(world: World) -> None:
    world.mb = _uncertain()
    world.fetched[MBID] = mb_album()
    p = await settled()
    p = await pv.patch_preview(p.id, {"issue": {"id": "release_match", "action": "keep"}})
    assert issue(p, "release_match").resolved == "keep"
    assert p.release is not None and p.release.mb_release_id is None
    assert p.auto_ready
    p = await pv.patch_preview(
        p.id, {"issue": {"id": "release_match", "action": "manual", "value": MBID}}
    )
    assert p.release is not None and p.release.mb_release_id == MBID
    p = await pv.patch_preview(
        p.id,
        {"issue": {"id": "release_match", "action": "manual", "value": {"album": "Inny"}}},
    )
    assert p.release is not None and p.release.album == "Inny"
    with pytest.raises(pv.PreviewError):
        await pv.patch_preview(
            p.id, {"issue": {"id": "release_match", "action": "manual", "value": "zły"}}
        )


async def test_mismatch_issue_and_actions(world: World) -> None:
    world.mb = (MatchResult("confident", Source.MUSICBRAINZ, [], []), mb_album(year=1998))
    p = await settled()
    found = issue(p, "mismatch:release_year")
    assert found is not None and found.kind == "mismatch"
    assert [a.id for a in found.actions] == [
        "source:musicbrainz",
        "source:deezer",
        "source:ytmusic",
    ]
    assert [a.label for a in found.actions][:2] == ["Użyj MusicBrainz", "Zostaw z Deezera"]
    assert p.release is not None and p.release.release_year == 1998 and not p.auto_ready
    p = await pv.patch_preview(
        p.id, {"issue": {"id": "mismatch:release_year", "action": "source:deezer"}}
    )
    assert p.release is not None and p.release.release_year == 1997 and p.auto_ready
    p = await pv.patch_preview(
        p.id, {"issue": {"id": "mismatch:release_year", "action": "source:musicbrainz"}}
    )
    assert p.release is not None and p.release.release_year == 1998


async def test_collision_issue_and_actions(world: World, app_env: Any) -> None:
    folder = Path(app_env.library) / "Radiohead" / "OK Computer"
    folder.mkdir(parents=True)
    (folder / "01 - Airbag.opus").write_bytes(b"x")
    p = await settled()
    key = p.tracks[0].key
    found = issue(p, "collision")
    assert found is not None and [a.label for a in found.actions] == [
        "Pomiń",
        "Nadpisz",
        "Dodaj numer",
    ]
    assert p.paths[key].collision and not p.auto_ready
    p = await pv.patch_preview(p.id, {"issue": {"id": "collision", "action": "number"}})
    assert p.paths[key].rel_path == "Radiohead/OK Computer/01 - Airbag (2).opus"
    assert not p.paths[key].collision
    assert issue(p, "collision").resolved == "number" and p.auto_ready
    p = await pv.patch_preview(p.id, {"issue": {"id": "collision", "action": "overwrite"}})
    assert p.paths[key].collision and issue(p, "collision").resolved == "overwrite"
    # Another format does not collide.
    p = await pv.patch_preview(p.id, {"format": "mp3"})
    assert p.paths[key].rel_path.endswith("01 - Airbag.mp3") and not p.paths[key].collision


async def test_new_preview_uses_default_format_from_settings(world: World, app_env: Any) -> None:
    """Names and "file exists" follow the format the job will use, not the preset's opus."""
    settings.update_settings({"default_format": "m4a", "default_preset": "album-mp3-car"})
    folder = app_env.library / "Radiohead" / "OK Computer"
    folder.mkdir(parents=True)
    (folder / "01 - Airbag.m4a").write_bytes(b"x")
    p = await settled()
    paths = [p.paths[t.key] for t in p.tracks]
    assert paths[0].rel_path == "Radiohead/OK Computer/01 - Airbag.m4a"
    assert paths[0].collision
    assert not paths[1].collision


def _in_library(rel: str) -> str:
    """Albums outside the music folders are hidden, so they are no duplicates."""
    return str(config.get_config().library / rel)


async def test_duplicate_issue(world: World) -> None:
    db.execute(
        "INSERT INTO library_albums (folder_path, layout, album_artist, album, origin, formats) "
        "VALUES (?, 'album', ?, ?, 'scan', '[\"mp3\"]')",
        (_in_library("Radiohead/OK Computer"), "RADIOHEAD", "ok computer"),
    )
    p = await settled()
    found = issue(p, "duplicate")
    assert found is not None and _in_library("Radiohead/OK Computer") in found.message
    assert [a.id for a in found.actions] == ["download", "cancel"]
    p = await pv.patch_preview(p.id, {"issue": {"id": "duplicate", "action": "cancel"}})
    assert p.auto_ready is False
    p = await pv.patch_preview(p.id, {"issue": {"id": "duplicate", "action": "download"}})
    assert p.auto_ready is True


async def test_multi_disc_editions_only_when_asked_for(world: World) -> None:
    await settled()
    assert world.prefer_multi_disc is (deezer_album().total_discs > 1)
    settings.update_settings({"release_discs": "multi"})
    await settled()
    assert world.prefer_multi_disc is True


async def test_deezer_split_into_discs_prefers_multi_disc(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    for discs, expected in ((1, False), (2, True)):
        release = deezer_album()
        release.total_discs = discs
        assert pv._prefer_multi_disc(release) is expected
    assert pv._prefer_multi_disc(None) is False


async def test_album_in_library_keeps_its_folder(world: World) -> None:
    library = config.get_config().library
    folder = library / "Moje" / "OK Computer: stary"
    folder.mkdir(parents=True)
    db.execute(
        "INSERT INTO library_albums (folder_path, layout, album_artist, album, origin) "
        "VALUES (?, 'album', 'Radiohead', 'OK Computer', 'scan')",
        (str(folder),),
    )
    p = await settled()
    assert issue(p, "duplicate") is not None and p.folder_override is None
    assert {Path(x.rel_path).parent.as_posix() for x in p.paths.values()} == {
        "Moje/OK Computer: stary"
    }
    # "Dobierz brakujące" has no duplicate issue but completes the same folder.
    pid = await pv.create_preview(ALBUM_URL, allow_duplicate=True)
    p = await pv.wait_settled(pid, 5)
    assert p is not None and issue(p, "duplicate") is None
    assert all(x.rel_path.startswith("Moje/OK Computer: stary/") for x in p.paths.values())
    p = await pv.patch_preview(pid, {"folder": "A/B"})
    assert all(x.rel_path.startswith("A/B/") for x in p.paths.values())


async def test_fetch_missing_preview_has_no_duplicate_issue(world: World) -> None:
    # "Dobierz brakujące" opens a preview of an album that is in the library by design.
    db.execute(
        "INSERT INTO library_albums (folder_path, layout, album_artist, album, origin, formats) "
        "VALUES (?, 'album', ?, ?, 'scan', '[\"mp3\"]')",
        (_in_library("Radiohead/OK Computer"), "Radiohead", "OK Computer"),
    )
    assert issue(await settled(), "duplicate") is not None  # a plain paste still warns
    pid = await pv.create_preview(ALBUM_URL, allow_duplicate=True)
    p = await pv.wait_settled(pid, 5)
    assert p is not None
    await _drain(pid)
    assert issue(p, "duplicate") is None and p.auto_ready
    # Later recomputations (selection patch, restart) do not bring it back.
    p = await pv.patch_preview(pid, {"selected": {p.tracks[0].key: False}})
    assert issue(p, "duplicate") is None
    pv._ctxs.clear()
    p = await pv.patch_preview(pid, {"selected": {p.tracks[0].key: True}})
    assert issue(p, "duplicate") is None and p.auto_ready


def _album_in_library(library: str, p: pv.Preview, have: dict[str, int]) -> int:
    """OK Computer in the library: the first `have[fmt]` tracks in each format, as files where
    the preview would put them (so they collide), linked to a past job of the album link."""
    album_id = db.execute(
        "INSERT INTO library_albums (folder_path, layout, album_artist, album, mb_release_id, "
        "formats, origin) VALUES (?, 'album', 'Radiohead', 'OK Computer', ?, ?, 'dlad')",
        (str(Path(library) / "Radiohead" / "OK Computer"), MBID, json.dumps(list(have))),
    )
    for fmt, count in have.items():
        for i, t in enumerate(p.tracks[:count]):
            path = Path(library) / Path(p.paths[t.key].rel_path).with_suffix(f".{fmt}")
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x")
            db.execute(
                "INSERT INTO library_tracks (album_id, path, format, disc, track, title, artist, "
                "video_id, mb_recording_id) VALUES (?, ?, ?, 1, ?, ?, 'Radiohead', ?, ?)",
                (album_id, str(path), fmt, i + 1, t.title, t.key, f"rec{i}"),
            )
    db.execute(
        "INSERT INTO previews (id, url, data, created_at, updated_at) VALUES ('p0', ?, '{}', 0, 0)",
        (ALBUM_URL,),
    )
    db.execute(
        "INSERT INTO jobs (id, preview_id, spec, state, created_at) "
        "VALUES ('j0', 'p0', '{}', 'done', 0)"
    )
    db.execute(
        "INSERT INTO job_tracks (job_id, track_key, state) VALUES ('j0', ?, 'done')",
        (p.tracks[0].key,),
    )
    return int(album_id)


def _selected_titles(p: pv.Preview) -> set[str]:
    return {t.title for t in p.tracks if t.selected}


async def test_fetch_missing_selects_tracks_missing_in_chosen_format(
    world: World, app_env: Any
) -> None:
    # Album in opus (3 of 12) and mp3 (2 of 12): "Subterranean Homesick Alien" is missing only
    # in mp3, so an opus preview must not select it (its opus file is already there).
    world.fetched[MBID] = mb_album()
    plain = await settled()
    album_id = _album_in_library(app_env.library, plain, {"opus": 3, "mp3": 2})
    pv._ctxs.clear()

    res = await library.fetch_missing(album_id)
    pid = res["preview_id"]
    p = await pv.wait_settled(pid, 5)
    assert p is not None
    await _drain(pid)
    p = pv.get_preview(pid)
    assert p is not None
    assert res["selected"] == 9
    assert len(_selected_titles(p)) == 9
    assert "Subterranean Homesick Alien" not in _selected_titles(p)
    assert issue(p, "collision") is None  # the existing opus files are not selected

    p = await pv.patch_preview(pid, {"format": "mp3"})
    assert len(_selected_titles(p)) == 10
    assert "Subterranean Homesick Alien" in _selected_titles(p)
    assert issue(p, "collision") is None

    # After a restart the preview still follows the format.
    pv._ctxs.clear()
    p = await pv.patch_preview(pid, {"format": "opus"})
    assert len(_selected_titles(p)) == 9 and "Subterranean Homesick Alien" not in (
        _selected_titles(p)
    )
    pv._ctxs.clear()
    p = await pv.patch_preview(pid, {"format": "mp3"})
    assert len(_selected_titles(p)) == 10
    # A format the album does not have: every track is missing.
    p = await pv.patch_preview(pid, {"format": "m4a"})
    assert len(_selected_titles(p)) == 12


async def test_plain_preview_keeps_selection_on_format_change(world: World) -> None:
    p = await settled()
    key = p.tracks[2].key
    p = await pv.patch_preview(p.id, {"selected": {key: False}})
    p = await pv.patch_preview(p.id, {"format": "mp3"})
    assert [t.key for t in p.tracks if not t.selected] == [key]
    pv._ctxs.clear()
    p = await pv.patch_preview(p.id, {"format": "opus"})
    assert [t.key for t in p.tracks if not t.selected] == [key]


async def test_collision_counts_only_selected_tracks(world: World, app_env: Any) -> None:
    folder = Path(app_env.library) / "Radiohead" / "OK Computer"
    folder.mkdir(parents=True)
    (folder / "01 - Airbag.opus").write_bytes(b"x")
    p = await settled()
    key = p.tracks[0].key
    assert "(1)" in issue(p, "collision").message
    p = await pv.patch_preview(p.id, {"issue": {"id": "collision", "action": "overwrite"}})

    # Only the unselected track collides: no issue, and the preview can start by itself.
    p = await pv.patch_preview(p.id, {"selected": {key: False}})
    assert issue(p, "collision") is None and p.auto_ready
    assert p.paths[key].collision  # the track still shows that its file exists

    # Selected again: the issue is back with its count and the earlier choice.
    p = await pv.patch_preview(p.id, {"selected": {key: True}})
    found = issue(p, "collision")
    assert found is not None and "(1)" in found.message and found.resolved == "overwrite"

    # The choice also survives a restart while the issue is hidden.
    p = await pv.patch_preview(p.id, {"selected": {key: False}})
    pv._ctxs.clear()
    p = await pv.patch_preview(p.id, {"selected": {key: True}})
    found = issue(p, "collision")
    assert found is not None and found.resolved == "overwrite"


async def test_duplicate_ignores_article_and_punctuation(world: World) -> None:
    # Same rule as the library (library.find_duplicate): "The X" == "X", punctuation ignored.
    db.execute(
        "INSERT INTO library_albums (folder_path, layout, album_artist, album, origin) "
        "VALUES (?, 'album', 'The Radiohead', 'OK Computer.', 'scan')",
        (_in_library("y"),),
    )
    p = await settled()
    assert issue(p, "duplicate") is not None


async def test_duplicate_by_musicbrainz_id(world: World) -> None:
    db.execute(
        "INSERT INTO library_albums (folder_path, layout, album_artist, album, mb_release_id, "
        "origin) VALUES (?, 'album', 'Kto inny', 'Inny tytuł', ?, 'dlad')",
        (_in_library("x"), MBID),
    )
    p = await settled()
    assert issue(p, "duplicate") is not None


async def test_cover_low_res(world: World) -> None:
    world.cover_sizes = {"ytmusic": 544, "deezer": 500}
    p = await settled()
    found = issue(p, "cover_low_res")
    assert found is not None and "544×544" in found.message
    assert [a.id for a in found.actions] == ["keep", "choose"]
    assert next(c for c in p.covers if c.id == p.chosen_cover).source is Source.YTMUSIC
    deezer_cover = next(c for c in p.covers if c.source is Source.DEEZER)
    p = await pv.patch_preview(
        p.id, {"issue": {"id": "cover_low_res", "action": "choose", "value": deezer_cover.id}}
    )
    assert p.chosen_cover == deezer_cover.id and p.auto_ready
    p = await pv.patch_preview(p.id, {"issue": {"id": "cover_low_res", "action": "keep"}})
    assert issue(p, "cover_low_res").resolved == "keep"


async def test_cover_prefers_largest_when_deezer_small(world: World) -> None:
    world.cover_sizes = {"ytmusic": 1200, "deezer": 500}
    p = await settled()
    assert next(c for c in p.covers if c.id == p.chosen_cover).source is Source.YTMUSIC
    assert issue(p, "cover_low_res") is None


# ------------------------------------------------------------------ PATCH


async def test_patch_fields(world: World, app_env: Any) -> None:
    p = await settled()
    key = p.tracks[1].key
    world.events.clear()
    p = await pv.patch_preview(
        p.id,
        {
            "release": {
                "album": "OK Computer OKNOTOK",
                "album_artist": "Radiohead",
                "release_year": 2017,
            },
            "selected": {p.tracks[0].key: False},
            "names": {key: "Paranoja"},
            "folder": "Radiohead/OKC",
        },
    )
    assert p.release is not None
    assert (p.release.album, p.release.release_year) == ("OK Computer OKNOTOK", 2017)
    assert p.tracks[0].selected is False and p.tracks[1].selected is True
    assert p.paths[key].rel_path == "Radiohead/OKC/Paranoja.opus"
    assert world.updates() and world.updates()[-1]["folder_override"] == "Radiohead/OKC"
    assert p.sources[Source.USER]["release"]["release_year"] == 2017
    p = await pv.patch_preview(p.id, {"names": {key: None}, "folder": None, "format": "m4a"})
    assert p.paths[key].rel_path == "Radiohead/OK Computer OKNOTOK/02 - Paranoid Android.m4a"
    p = await pv.patch_preview(
        p.id, {"template": "%(album_artist)s - %(album)s/%(track_number)02d %(title)s"}
    )
    assert p.paths[key].rel_path == "Radiohead - OK Computer OKNOTOK/02 Paranoid Android.m4a"
    p = await pv.patch_preview(p.id, {"target_root": str(app_env.folders[0])})
    cover = next(c for c in p.covers if c.source is Source.YTMUSIC)
    p = await pv.patch_preview(p.id, {"cover": cover.id})
    assert p.chosen_cover == cover.id
    assert pv.load_preview(p.id).chosen_cover == cover.id  # type: ignore[union-attr]


@pytest.mark.parametrize(
    "patch",
    [
        {"unknown": 1},
        {"release": {"album": ""}},
        {"release": {"release_year": "1997"}},
        {"release": {"genre": "rock"}},
        {"selected": {"nope": True}},
        {"names": {"nope": "x"}},
        {"folder": "/abs"},
        {"folder": "a/../b"},
        {"cover": "nope"},
        {"format": "flac"},
        {"template": ""},
        {"target_root": "/etc"},
        {"issue": {"id": "nope", "action": "x"}},
        {"track_version": {"x": "official"}},
        {"save_as": "playlist"},
        {"save_as": None},
        {"save_as": True},
    ],
)
async def test_patch_validation(world: World, patch: dict) -> None:
    p = await settled()
    before = to_dict(p)
    with pytest.raises(pv.PreviewError):
        await pv.patch_preview(p.id, patch)
    assert to_dict(pv.get_preview(p.id)) == before


async def test_patch_unknown_id(world: World) -> None:
    with pytest.raises(pv.PreviewNotFound):
        await pv.patch_preview("nope", {"folder": None})


async def test_patch_after_restart(world: World) -> None:
    world.mb = (MatchResult("confident", Source.MUSICBRAINZ, [], []), mb_album(year=1998))
    p = await settled()
    pv._ctxs.clear()
    got = pv.get_preview(p.id)
    assert got is not None and got.release is not None and got.release.release_year == 1998
    p2 = await pv.patch_preview(
        p.id, {"issue": {"id": "mismatch:release_year", "action": "source:deezer"}}
    )
    assert p2.release is not None and p2.release.release_year == 1997
    assert p2.release.mb_release_id == MBID and len(p2.tracks) == 12
    assert p2.paths[p2.tracks[0].key].rel_path.endswith(".opus")


async def test_target_root_is_sent_and_survives_restart(world: World, app_env: Any) -> None:
    p = await settled()
    # Default folder: nothing stored, so the preview keeps following the library.
    assert "target_root" not in p.sources[Source.USER]
    other = str(app_env.folders[0])
    p = await pv.patch_preview(p.id, {"target_root": other})
    assert p.sources[Source.USER]["target_root"] == other

    pv._ctxs.clear()
    got = pv.get_preview(p.id)
    assert got is not None and got.sources[Source.USER]["target_root"] == other
    p = await pv.patch_preview(p.id, {"format": "mp3"})
    assert p.sources[Source.USER]["target_root"] == other
    assert pv._ctxs[p.id].options["target_root"] == other

    p = await pv.patch_preview(p.id, {"target_root": str(app_env.library)})
    assert "target_root" not in p.sources[Source.USER]


@pytest.mark.parametrize("stored", [None, "/no/longer/allowed", 7])
async def test_restore_without_usable_target_root(
    world: World, app_env: Any, stored: object
) -> None:
    # Previews stored before the field existed, and folders removed from the config since.
    p = await settled()
    p.sources[Source.USER].pop("target_root", None)
    if stored is not None:
        p.sources[Source.USER]["target_root"] = stored
    pv.store_preview(p)
    pv._ctxs.clear()
    p = await pv.patch_preview(p.id, {"format": "mp3"})
    assert pv._ctxs[p.id].options["target_root"] == str(app_env.library)
    assert "target_root" not in p.sources[Source.USER]


def _put_first_track(p: pv.Preview, *roots: Any) -> None:
    for root in roots:
        file = root / p.paths[p.tracks[0].key].rel_path
        file.parent.mkdir(parents=True)
        file.write_bytes(b"x")


async def test_collision_answer_holds_only_for_its_folder(world: World, app_env: Any) -> None:
    # "Overwrite" agreed for one folder must not overwrite files in another one.
    p = await settled()
    other = str(app_env.folders[0])
    _put_first_track(p, app_env.library, app_env.folders[0])
    p = await pv.patch_preview(p.id, {"target_root": other})
    p = await pv.patch_preview(p.id, {"issue": {"id": "collision", "action": "overwrite"}})
    p = await pv.patch_preview(p.id, {"target_root": other, "format": "opus"})
    assert issue(p, "collision").resolved == "overwrite"  # same folder: the answer stays

    p = await pv.patch_preview(p.id, {"target_root": str(app_env.library)})
    assert issue(p, "collision").resolved is None and not p.auto_ready
    assert pv._ctxs[p.id].collision_policy == "skip"
    assert "collision" not in p.sources[Source.USER]


async def test_collision_answer_dropped_with_a_removed_folder(world: World, app_env: Any) -> None:
    p = await settled()
    _put_first_track(p, app_env.library, app_env.folders[0])
    p = await pv.patch_preview(p.id, {"target_root": str(app_env.folders[0])})
    p = await pv.patch_preview(p.id, {"issue": {"id": "collision", "action": "overwrite"}})
    p.sources[Source.USER]["target_root"] = "/no/longer/allowed"
    pv.store_preview(p)
    pv._ctxs.clear()
    p = await pv.patch_preview(p.id, {"selected": {p.tracks[0].key: True}})
    assert issue(p, "collision").resolved is None and not p.auto_ready


def _put_file(app_env: Any, rel: str) -> None:
    file = app_env.library / rel
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"x")


async def _overwrite_agreed(app_env: Any) -> pv.Preview:
    p = await settled()
    _put_first_track(p, app_env.library)
    p = await pv.patch_preview(p.id, {"selected": {}})
    p = await pv.patch_preview(p.id, {"issue": {"id": "collision", "action": "overwrite"}})
    assert issue(p, "collision").resolved == "overwrite"
    return p


@pytest.mark.parametrize("change", ["folder", "name", "album", "format", "select", "same_name"])
async def test_overwrite_covers_only_the_files_asked_about(
    world: World, app_env: Any, change: str
) -> None:
    p = await settled()
    first, second = p.tracks[0].key, p.tracks[1].key
    _put_file(app_env, "Radiohead/OK Computer/01 - Airbag.opus")
    if change == "select":
        _put_file(app_env, p.paths[second].rel_path)
    p = await pv.patch_preview(p.id, {"selected": {second: change != "select"}})
    p = await pv.patch_preview(p.id, {"issue": {"id": "collision", "action": "overwrite"}})
    assert issue(p, "collision").resolved == "overwrite"

    _put_file(app_env, "Inny/01 - Airbag.opus")
    _put_file(app_env, "Radiohead/OK Computer/Moje.opus")
    _put_file(app_env, "Radiohead/Inny album/01 - Airbag.opus")
    _put_file(app_env, "Radiohead/OK Computer/01 - Airbag.mp3")
    patch = {
        "folder": {"folder": "Inny"},
        "name": {"names": {first: "Moje"}},
        "album": {"release": {"album": "Inny album"}},
        "format": {"format": "mp3"},
        "select": {"selected": {second: True}},
        "same_name": {"names": {second: "01 - Airbag"}},  # would replace the first track
    }[change]
    p = await pv.patch_preview(p.id, patch)
    assert any(p.paths[k].collision for k in (first, second))
    assert issue(p, "collision").resolved is None and not p.auto_ready
    assert pv._ctxs[p.id].collision_policy == "skip"
    assert "collision" not in p.sources[Source.USER]
    # A job started before the change still needs to know which files it may replace.
    agreed = {first: "Radiohead/OK Computer/01 - Airbag.opus"}
    assert p.sources[Source.USER]["overwrite_files"] == agreed


async def test_overwrite_stays_for_the_same_files(world: World, app_env: Any) -> None:
    p = await _overwrite_agreed(app_env)
    key = p.tracks[0].key
    # A new name without a file there raises no question, and the old name is still agreed.
    p = await pv.patch_preview(p.id, {"names": {key: "Moje"}})
    assert issue(p, "collision") is None
    p = await pv.patch_preview(p.id, {"names": {key: None}})
    assert issue(p, "collision").resolved == "overwrite"
    # Also after a restart, but a file not asked about is asked about.
    pv._ctxs.clear()
    p = await pv.patch_preview(p.id, {"selected": {key: True}})
    assert issue(p, "collision").resolved == "overwrite"
    _put_file(app_env, "Radiohead/OK Computer/Moje.opus")
    pv._ctxs.clear()
    p = await pv.patch_preview(p.id, {"names": {key: "Moje"}})
    assert issue(p, "collision").resolved is None


@pytest.mark.parametrize("change", ["skip", "target_root"])
async def test_withdrawn_overwrite_is_stored_as_no_files(
    world: World, app_env: Any, change: str
) -> None:
    # A job already running with "overwrite" reads a missing list as "every file".
    p = await _overwrite_agreed(app_env)
    if change == "skip":
        p = await pv.patch_preview(p.id, {"issue": {"id": "collision", "action": "skip"}})
    else:
        p = await pv.patch_preview(p.id, {"target_root": str(app_env.folders[0])})
    assert p.sources[Source.USER]["overwrite_files"] == {}


async def test_overwrite_of_an_older_preview_is_asked_again(world: World, app_env: Any) -> None:
    # Previews stored before 2026-12-29 do not say which files the answer was about.
    p = await _overwrite_agreed(app_env)
    p.sources[Source.USER].pop("overwrite_files", None)
    pv.store_preview(p)
    pv._ctxs.clear()
    p = await pv.patch_preview(p.id, {"selected": {}})
    assert issue(p, "collision").resolved is None and not p.auto_ready


async def test_dropped_overwrite_goes_back_to_the_number_setting(
    world: World, app_env: Any
) -> None:
    settings.update_settings({"collision_policy": "number"})
    p = await settled()
    key = p.tracks[0].key
    _put_first_track(p, app_env.library)
    p = await pv.patch_preview(p.id, {"selected": {}})
    p = await pv.patch_preview(p.id, {"issue": {"id": "collision", "action": "overwrite"}})
    assert issue(p, "collision").resolved == "overwrite"
    _put_file(app_env, "Radiohead/OK Computer/Moje.opus")
    p = await pv.patch_preview(p.id, {"names": {key: "Moje"}})
    assert issue(p, "collision").resolved is None
    assert p.paths[key].rel_path.endswith("Moje (2).opus")


# ------------------------------------------------------------------ album music videos

PARANOID = "fHiGbolFFGw"  # MUSIC_VIDEO_TYPE_OMV in the OK Computer fixture
KARMA = "1uYWYWPc9HU"
SURPRISES = "u5CVsCnxyXg"


def track(p: pv.Preview, key: str) -> TrackMeta:
    return next(t for t in p.tracks if t.key == key)


async def test_album_music_videos_replaced_with_official_audio(world: World) -> None:
    p = await settled()
    # Deezer knows the audio length, so it is the one compared.
    assert sorted(world.official_calls) == [
        ("Radiohead", "Karma Police", 264.0, "Karma Police"),
        ("Radiohead", "No Surprises", 229.0, "No Surprises"),
        ("Radiohead", "Paranoid Android", 387.0, "Paranoid Android"),
    ]
    t = track(p, PARANOID)
    assert (t.video_id, t.original_video_id, t.origin) == (
        "atvParanoid",
        PARANOID,
        AudioOrigin.OFFICIAL,
    )
    assert t.duration_s == 387 and t.track_number == 2 and t.title == "Paranoid Android"
    assert all(x.origin is AudioOrigin.OFFICIAL for x in p.tracks)
    assert track(p, "jNY_wLukVW0").original_video_id is None
    assert p.paths[PARANOID].rel_path == "Radiohead/OK Computer/02 - Paranoid Android.opus"
    assert p.issues == [] and p.auto_ready
    # MusicBrainz compares the lengths of the audio that will be downloaded.
    reference = world.mb_references[-1]
    assert next(x for x in reference.tracks if x.key == PARANOID).duration_s == 387
    # The choice survives a restart.
    pv._ctxs.clear()
    p = await pv.patch_preview(p.id, {"folder": None})
    t = track(p, PARANOID)
    assert (t.video_id, t.original_video_id, t.origin) == (
        "atvParanoid",
        PARANOID,
        AudioOrigin.OFFICIAL,
    )


async def test_album_music_video_without_deezer_uses_ytmusic_length(world: World) -> None:
    world.deezer_found = False
    await settled()
    assert ("Radiohead", "Paranoid Android", 388.0, "Paranoid Android") in world.official_calls


async def test_album_music_video_kept_when_audio_missing_or_uncertain(world: World) -> None:
    missing = MatchResult("not_found", Source.YTMUSIC, [], ["Nie znaleziono oficjalnego audio."])
    world.album_official["Paranoid Android"] = (None, None, missing)
    world.album_official["Karma Police"] = album_audio("Karma Police", 264.0, "uncertain")
    p = await settled()
    assert not p.auto_ready
    t = track(p, PARANOID)
    assert (t.video_id, t.original_video_id, t.origin) == (PARANOID, None, AudioOrigin.VIDEO)
    found = issue(p, f"audio_match:{PARANOID}")
    assert found is not None and found.kind == "audio_match" and found.track_key == PARANOID
    assert [a.id for a in found.actions] == ["keep_video"]
    assert "Paranoid Android" in found.message and "Nie znaleziono" in found.message
    unsure = issue(p, f"audio_match:{KARMA}")
    assert unsure is not None
    assert [a.label for a in unsure.actions] == ["Użyj oficjalnego audio", "Zostaw film"]
    assert track(p, KARMA).origin is AudioOrigin.VIDEO
    assert track(p, SURPRISES).video_id != SURPRISES  # confident one replaced
    p = await pv.patch_preview(
        p.id, {"issue": {"id": f"audio_match:{PARANOID}", "action": "keep_video"}}
    )
    assert not p.auto_ready and track(p, PARANOID).origin is AudioOrigin.VIDEO
    # After a restart the uncertain candidate can still be chosen.
    pv._ctxs.clear()
    p = await pv.patch_preview(
        p.id, {"issue": {"id": f"audio_match:{KARMA}", "action": "use_official"}}
    )
    t = track(p, KARMA)
    assert (t.video_id, t.original_video_id, t.origin) == (
        "atvKarmaPol",
        KARMA,
        AudioOrigin.OFFICIAL,
    )
    assert track(p, PARANOID).origin is AudioOrigin.VIDEO
    assert p.auto_ready
    # Back to the video.
    p = await pv.patch_preview(
        p.id, {"issue": {"id": f"audio_match:{KARMA}", "action": "keep_video"}}
    )
    t = track(p, KARMA)
    assert (t.video_id, t.original_video_id, t.origin) == (KARMA, None, AudioOrigin.VIDEO)
    assert t.duration_s == 265


async def test_album_first_preview_before_official_audio_lookup(world: World) -> None:
    world.official_gate = asyncio.Event()
    pid = await pv.create_preview(ALBUM_URL)
    for _ in range(500):
        await asyncio.sleep(0.01)
        if world.official_calls:
            break
    first = next(u for u in world.updates() if u["tracks"])
    paranoid = next(t for t in first["tracks"] if t["key"] == PARANOID)
    assert paranoid["origin"] == "video" and paranoid["video_id"] == PARANOID
    p = await pv.wait_settled(pid, 0.2)
    assert p is not None and not p.auto_ready
    assert p.source_status[Source.MUSICBRAINZ] == "pending"
    world.official_gate.set()
    p = await pv.wait_settled(pid, 5)
    assert p is not None
    await _drain(pid)
    assert p.auto_ready and track(p, PARANOID).origin is AudioOrigin.OFFICIAL


# ------------------------------------------------------------------ playlist


async def test_playlist_with_track_release(world: World) -> None:
    world.pool.results["extract_flat"] = {
        "info": {
            "title": "Moja składanka",
            "entries": [
                {
                    "id": "AAAAAAAAAAA",
                    "title": "Radiohead - Airbag (Official Video)",
                    "duration": 290,
                },
                {"id": "BBBBBBBBBBB", "title": "Coś", "uploader": "Ktoś VEVO", "duration": 100},
            ],
        }
    }
    album = yt_album()
    album.tracks = [copy.deepcopy(album.tracks[0])]
    world.track_releases = {"AAAAAAAAAAA": album, "BBBBBBBBBBB": None}
    p = await settled(PLAYLIST_URL)
    kind, payload, job_id = world.pool.calls[0]
    assert kind == "extract_flat" and job_id == f"preview-{p.id}"
    assert payload["url"] == PLAYLIST_URL
    assert p.layout is LayoutMode.PLAYLIST and p.release is None
    assert p.playlist_name == "Moja składanka"
    a, b = p.tracks
    assert a.release is not None and a.release.album == "OK Computer"
    assert (a.title, a.artist, a.playlist_position) == ("Airbag", "Radiohead", 1)
    assert b.release is None and (b.artist, b.title, b.playlist_position) == ("Ktoś", "Coś", 2)
    assert b.origin is AudioOrigin.VIDEO
    assert Source.MUSICBRAINZ not in p.source_status and Source.DEEZER not in p.source_status
    assert p.source_status[Source.YTMUSIC] == "ok"
    assert p.paths[a.key].rel_path == "Playlisty/Moja składanka/01 - Radiohead - Airbag.opus"
    assert p.auto_ready and p.covers == []


async def test_playlist_extract_error(world: World) -> None:
    world.pool.results["extract_flat"] = {
        "error": {"code": "network", "message_pl": "Brak połączenia.", "detail": None}
    }
    p = await settled(PLAYLIST_URL)
    assert p.tracks == [] and p.match.reasons == ["Brak połączenia."]
    assert p.source_status[Source.YOUTUBE] == "error" and not p.auto_ready


async def test_unavailable_playlist_explains_playlist_not_video(world: World) -> None:
    # yt-dlp says "The playlist does not exist." for a private playlist; the card must
    # not talk about a video.
    world.pool.results["extract_flat"] = {
        "error": {"code": "unavailable", "message_pl": "Film jest niedostępny.", "detail": None}
    }
    p = await settled(PLAYLIST_URL)
    assert p.match.reasons == [pv.EMPTY_PLAYLIST_PL]
    assert p.sources[Source.YOUTUBE]["error"] == pv.EMPTY_PLAYLIST_PL


async def test_empty_playlist_fails_with_reason(world: World) -> None:
    # An empty or private playlist is a failure card, not "Playlista · 0 z 0 utworów".
    world.pool.results["extract_flat"] = {"info": {"title": "Pusta", "entries": []}}
    p = await settled(PLAYLIST_URL)
    assert p.tracks == [] and not p.auto_ready
    assert p.source_status[Source.YOUTUBE] == "error"
    assert p.match.reasons == [pv.EMPTY_PLAYLIST_PL]
    assert p.sources[Source.YOUTUBE]["error"] == pv.EMPTY_PLAYLIST_PL


# ------------------------------------------------------------------ single video


def _video_info(**extra: Any) -> dict:
    info = {
        "id": "AAAAAAAAAAA",
        "title": "Radiohead - Airbag (Official Video)",
        "uploader": "RadioheadVEVO",
        "duration": 300,
        "thumbnail": "https://i.ytimg.com/vi/AAAAAAAAAAA/maxresdefault.jpg",
    }
    info.update(extra)
    return {"info": info, "info_path": "/data/cache/info/x.info.json", "fetched_at": 123.0}


def _official(status: str = "confident", with_album: bool = True) -> Any:
    album = yt_album()
    t = copy.deepcopy(album.tracks[0])
    t.track_number = 1
    return t, (album if with_album else None), MatchResult(status, Source.YTMUSIC, [], ["Powód."])  # type: ignore[arg-type]


async def test_video_with_official_audio_in_album(world: World) -> None:
    world.pool.results["extract_full"] = _video_info()
    world.official = _official()
    p = await settled(VIDEO_URL)
    kind, payload, _ = world.pool.calls[0]
    assert kind == "extract_full" and payload["cache_dir"]
    assert p.full_info_path == "/data/cache/info/x.info.json" and p.full_info_fetched_at == 123.0
    assert p.layout is LayoutMode.ALBUM and len(p.tracks) == 1
    t = p.tracks[0]
    official_id = yt_album().tracks[0].video_id
    assert (t.key, t.video_id, t.original_video_id) == ("AAAAAAAAAAA", official_id, "AAAAAAAAAAA")
    assert t.origin is AudioOrigin.OFFICIAL and t.track_number == 1
    assert p.release is not None and p.release.total_tracks == 12
    assert p.source_status[Source.MUSICBRAINZ] == "ok" and p.auto_ready
    assert p.paths["AAAAAAAAAAA"].rel_path == "Radiohead/OK Computer/01 - Airbag.opus"
    # The first preview showed the video itself.
    first = next(u for u in world.updates() if u["tracks"])
    assert first["layout"] == "single" and first["tracks"][0]["origin"] == "video"
    # Back to the pasted video.
    p = await pv.patch_preview(p.id, {"track_version": {"AAAAAAAAAAA": "original"}})
    t = p.tracks[0]
    assert p.layout is LayoutMode.SINGLE and p.release is None
    assert (t.video_id, t.origin, t.title, t.artist) == (
        "AAAAAAAAAAA",
        AudioOrigin.VIDEO,
        "Airbag (Official Video)",
        "Radiohead",
    )
    assert p.paths["AAAAAAAAAAA"].rel_path.startswith("Radiohead/Single/")
    p = await pv.patch_preview(p.id, {"track_version": {"AAAAAAAAAAA": "official"}})
    assert p.layout is LayoutMode.ALBUM


async def test_pasted_official_audio_is_not_replaced(world: World) -> None:
    """Nick Drake "Introduction": the search would pick another release of the recording."""
    world.pool.results["extract_full"] = _video_info()
    world.official = _official()
    own = _official()
    own[0].video_id = own[1].tracks[0].video_id = "AAAAAAAAAAA"
    world.pasted_official["AAAAAAAAAAA"] = own
    p = await settled(VIDEO_URL)
    t = p.tracks[0]
    assert p.layout is LayoutMode.ALBUM and t.track_number == 1
    assert (t.video_id, t.original_video_id) == ("AAAAAAAAAAA", None)
    assert t.origin is AudioOrigin.OFFICIAL and world.official_calls == []


async def test_pasted_audio_of_a_track_listed_as_video_keeps_album_numbers(world: World) -> None:
    """OKNOTOK: the album page lists the music video, the pasted link is its album audio."""
    world.pool.results["extract_full"] = _video_info()
    own = _official()
    own[0].video_id = "AAAAAAAAAAA"  # the album still lists another id at number 1
    world.pasted_official["AAAAAAAAAAA"] = own
    match, mb = world.mb  # type: ignore[misc]
    mb.total_discs = 2
    for i, t in enumerate(mb.tracks):
        t.disc_number, t.track_number = (1, i + 1) if i < 6 else (2, i - 5)
    world.mb = (match, mb)
    p = await settled(VIDEO_URL)
    t = p.tracks[0]
    assert (t.video_id, t.disc_number, t.track_number) == ("AAAAAAAAAAA", 1, 1)
    assert t.mb_recording_id == mb.tracks[0].mb_recording_id and t.duration_s == own[0].duration_s
    full = pv.full_release(p)
    assert full is not None and len(full.tracks) == 12


async def test_video_uncertain_official_audio(world: World) -> None:
    world.pool.results["extract_full"] = _video_info()
    world.official = _official("uncertain")
    p = await settled(VIDEO_URL)
    found = issue(p, "audio_match")
    assert found is not None and found.track_key == "AAAAAAAAAAA"
    assert [a.label for a in found.actions] == ["Użyj oficjalnego audio", "Zostaw film"]
    assert p.layout is LayoutMode.SINGLE and p.tracks[0].origin is AudioOrigin.VIDEO
    assert not p.auto_ready
    p = await pv.patch_preview(p.id, {"issue": {"id": "audio_match", "action": "keep_video"}})
    assert p.auto_ready and p.layout is LayoutMode.SINGLE
    p = await pv.patch_preview(p.id, {"issue": {"id": "audio_match", "action": "use_official"}})
    assert p.layout is LayoutMode.ALBUM and not p.auto_ready  # Deezer/MusicBrainz now run
    p = await pv.wait_settled(p.id, 5)  # type: ignore[assignment]
    await _drain(p.id)
    assert p.source_status[Source.MUSICBRAINZ] == "ok" and p.auto_ready


async def test_video_official_without_album(world: World) -> None:
    world.pool.results["extract_full"] = _video_info()
    world.official = _official(with_album=False)
    p = await settled(VIDEO_URL)
    assert p.layout is LayoutMode.SINGLE and p.tracks[0].origin is AudioOrigin.OFFICIAL
    assert Source.MUSICBRAINZ not in p.source_status
    assert [c.source for c in p.covers] == [Source.YOUTUBE] and p.auto_ready


async def test_video_without_official_audio(world: World) -> None:
    world.pool.results["extract_full"] = _video_info(
        title="Piosenka", artists=["Zespół"], track="Piosenka"
    )
    world.official = (None, None, MatchResult("not_found", Source.YTMUSIC, [], ["Nie znaleziono."]))
    p = await settled(VIDEO_URL)
    t = p.tracks[0]
    assert (t.artist, t.title, t.origin) == ("Zespół", "Piosenka", AudioOrigin.VIDEO)
    assert p.source_status[Source.YTMUSIC] == "empty" and p.auto_ready
    assert p.paths[t.key].rel_path == "Zespół/Single/Piosenka.opus"
    with pytest.raises(pv.PreviewError):
        await pv.patch_preview(p.id, {"track_version": {t.key: "official"}})
    with pytest.raises(pv.PreviewError):
        await pv.patch_preview(p.id, {"release": {"album": "X"}})


# ------------------------------------------------------------------ "Zapisz jako" (save_as)


SINGLE_PATH = "Radiohead/Single/Airbag.opus"
ALBUM_PATH = "Radiohead/OK Computer/01 - Airbag.opus"


async def _one_selected(p: pv.Preview, **patch: Any) -> pv.Preview:
    first = p.tracks[0].key
    return await pv.patch_preview(
        p.id, {"selected": {t.key: t.key == first for t in p.tracks}, **patch}
    )


def _saved_layout(p: pv.Preview) -> LayoutMode:
    return pv.saved_view(p).layout


async def test_one_album_track_is_saved_as_album_by_default(world: World) -> None:
    p = await _one_selected(await settled())
    assert _saved_layout(p) is LayoutMode.ALBUM
    assert p.paths[p.tracks[0].key].rel_path == ALBUM_PATH
    assert "save_as" not in p.sources[Source.USER]


async def test_save_as_single_keeps_the_album_on_screen(world: World) -> None:
    p = await _one_selected(await settled(), save_as="single")
    first, second = p.tracks[0].key, p.tracks[1].key
    assert p.sources[Source.USER]["save_as"] == "single"
    assert _saved_layout(p) is LayoutMode.SINGLE
    assert p.paths[first].rel_path == SINGLE_PATH
    # The album, its fields and all its tracks are still there.
    assert p.layout is LayoutMode.ALBUM and p.release is not None and len(p.tracks) == 12
    assert p.paths[second].rel_path == "Radiohead/OK Computer/02 - Paranoid Android.opus"
    p = await pv.patch_preview(p.id, {"release": {"album": "Inny"}})
    assert p.release is not None and p.release.album == "Inny"
    assert p.paths[first].rel_path == SINGLE_PATH and p.auto_ready
    p = await pv.patch_preview(p.id, {"save_as": "album"})
    assert "save_as" not in p.sources[Source.USER]
    assert p.paths[first].rel_path == "Radiohead/Inny/01 - Airbag.opus"


async def test_save_as_single_counts_only_for_one_selected_track(world: World) -> None:
    p = await _one_selected(await settled(), save_as="single")
    first, second = p.tracks[0].key, p.tracks[1].key
    p = await pv.patch_preview(p.id, {"selected": {second: True}})
    assert _saved_layout(p) is LayoutMode.ALBUM and p.paths[first].rel_path == ALBUM_PATH
    p = await pv.patch_preview(p.id, {"selected": {first: False, second: False}})
    assert _saved_layout(p) is LayoutMode.ALBUM
    # Back to one track: the choice is still there, and the screen shows it.
    p = await pv.patch_preview(p.id, {"selected": {second: True}})
    assert _saved_layout(p) is LayoutMode.SINGLE
    assert p.paths[second].rel_path == "Radiohead/Single/Paranoid Android.opus"


async def test_save_as_single_for_a_video_matched_to_an_album(world: World) -> None:
    world.pool.results["extract_full"] = _video_info()
    world.official = _official()
    p = await settled(VIDEO_URL)
    p = await pv.patch_preview(p.id, {"save_as": "single"})
    assert p.layout is LayoutMode.ALBUM and p.paths["AAAAAAAAAAA"].rel_path == SINGLE_PATH
    p = await pv.patch_preview(p.id, {"save_as": "album"})
    assert p.paths["AAAAAAAAAAA"].rel_path == ALBUM_PATH


@pytest.mark.parametrize("answer", [None, "download"])
async def test_duplicate_album_does_not_stop_a_single(world: World, answer: str | None) -> None:
    folder = config.get_config().library / "Moje" / "OKC"
    folder.mkdir(parents=True)
    db.execute(
        "INSERT INTO library_albums (folder_path, layout, album_artist, album, origin, formats) "
        "VALUES (?, 'album', 'Radiohead', 'OK Computer', 'scan', '[\"mp3\"]')",
        (str(folder),),
    )
    p = await _one_selected(await settled())
    first = p.tracks[0].key
    assert issue(p, "duplicate") is not None and not p.auto_ready
    if answer:
        p = await pv.patch_preview(p.id, {"issue": {"id": "duplicate", "action": answer}})
    p = await pv.patch_preview(p.id, {"save_as": "single"})
    assert issue(p, "duplicate") is None and p.auto_ready
    assert p.paths[first].rel_path == SINGLE_PATH
    p = await pv.patch_preview(p.id, {"save_as": "album"})
    assert issue(p, "duplicate").resolved is None and not p.auto_ready
    assert p.paths[first].rel_path == "Moje/OKC/01 - Airbag.opus"


async def test_single_collides_with_singles_only(world: World, app_env: Any) -> None:
    _put_file(app_env, ALBUM_PATH)
    p = await _one_selected(await settled())
    p = await pv.patch_preview(p.id, {"issue": {"id": "collision", "action": "overwrite"}})
    p = await pv.patch_preview(p.id, {"save_as": "single"})
    assert issue(p, "collision") is None and p.auto_ready
    # The answer was about the album file, so the file of the single is asked about.
    _put_file(app_env, SINGLE_PATH)
    p = await pv.patch_preview(p.id, {"selected": {}})
    assert p.paths[p.tracks[0].key].collision
    assert issue(p, "collision").resolved is None and not p.auto_ready


async def test_single_does_not_collide_with_other_tracks_of_the_same_title(world: World) -> None:
    p = await settled()
    last = p.tracks[-1].key
    ctx = pv._ctxs[p.id]
    assert ctx.yt is not None and ctx.deezer is not None and ctx.mb is not None
    for release in (ctx.yt, ctx.deezer, ctx.mb):
        release.tracks[-1].title = release.tracks[0].title
    p = await pv.patch_preview(
        p.id, {"selected": {t.key: t.key == last for t in p.tracks}, "save_as": "single"}
    )
    assert p.paths[last].rel_path == SINGLE_PATH and not p.paths[last].collision


async def test_single_follows_the_folder_and_the_name_from_edit(world: World) -> None:
    p = await settled()
    first = p.tracks[0].key
    p = await _one_selected(p, save_as="single", folder="A/B", names={first: "Moje"})
    assert p.paths[first].rel_path == "A/B/Moje.opus"


async def test_save_as_survives_restart(world: World) -> None:
    p = await _one_selected(await settled(), save_as="single")
    first, second = p.tracks[0].key, p.tracks[1].key
    pv._ctxs.clear()
    got = pv.get_preview(p.id)
    assert got is not None and _saved_layout(got) is LayoutMode.SINGLE
    p = await pv.patch_preview(p.id, {"format": "mp3"})
    assert p.sources[Source.USER]["save_as"] == "single"
    assert p.paths[first].rel_path == "Radiohead/Single/Airbag.mp3"
    p = await pv.patch_preview(p.id, {"selected": {second: True}})
    assert p.paths[first].rel_path == "Radiohead/OK Computer/01 - Airbag.mp3"


async def test_preview_stored_before_save_as_is_an_album(world: World) -> None:
    data = _load("preview", "album_one_track_before_save_as.json")
    db.execute(
        "INSERT INTO previews (id, url, data, created_at, updated_at) VALUES (?, ?, ?, 1, 1)",
        (data["id"], data["url"], json.dumps(data)),
    )
    p = pv.get_preview("old-preview")
    assert p is not None and _saved_layout(p) is LayoutMode.ALBUM
    p = await pv.patch_preview("old-preview", {"format": "opus"})
    assert _saved_layout(p) is LayoutMode.ALBUM and p.paths[p.tracks[0].key].rel_path == ALBUM_PATH
    p = await pv.patch_preview("old-preview", {"save_as": "single"})
    assert p.paths[p.tracks[0].key].rel_path == SINGLE_PATH


async def test_save_as_is_only_for_albums(world: World) -> None:
    world.pool.results["extract_full"] = _video_info()
    world.official = (None, None, MatchResult("not_found", Source.YTMUSIC, [], []))
    p = await settled(VIDEO_URL)
    assert p.layout is LayoutMode.SINGLE
    with pytest.raises(pv.PreviewError):
        await pv.patch_preview(p.id, {"save_as": "single"})
    entries = [{"id": "AAAAAAAAAAA", "title": "Radiohead - Airbag", "duration": 290}]
    world.pool.results["extract_flat"] = {"info": {"title": "Składanka", "entries": entries}}
    p = await settled(PLAYLIST_URL)
    assert p.layout is LayoutMode.PLAYLIST and len(p.tracks) == 1
    with pytest.raises(pv.PreviewError):
        await pv.patch_preview(p.id, {"save_as": "single"})
    assert "save_as" not in p.sources[Source.USER]


def test_artist_title_rules() -> None:
    assert pv._artist_title({"title": "A - B (Official)"}) == ("A", "B (Official)")
    assert pv._artist_title({"title": "Song", "uploader": "Band - Topic"}) == ("Band", "Song")
    assert pv._artist_title({"title": "Song", "channel": "BandVEVO"}) == ("Band", "Song")
    assert pv._artist_title({"title": "x", "artist": "A", "track": "T"}) == ("A", "T")


# ------------------------------------------------------------------ API


def test_api_links(world: World) -> None:
    client = api_client()
    r = client.post("/api/preview", json={"url": "https://www.youtube.com/@Radiohead"})
    assert r.status_code == 409 and r.json()["detail"]["code"] == "is_channel"
    r = client.post("/api/preview", json={"url": "https://example.com/x"})
    assert r.status_code == 400
    body = r.json()["detail"]
    assert body["code"] == "bad_link" and "YouTube" in body["message_pl"]
    r = client.post("/api/preview", json={})
    assert r.status_code == 400
    assert client.get("/api/preview/nope").status_code == 404
    assert client.patch("/api/preview/nope", json={}).status_code == 404


def test_api_create_get_patch(world: World) -> None:
    client = api_client()
    r = client.post("/api/preview", json={"url": ALBUM_URL})
    assert r.status_code == 202
    pid = r.json()["id"]
    got = client.get(f"/api/preview/{pid}")
    assert got.status_code == 200 and got.json()["id"] == pid
    r = client.patch(f"/api/preview/{pid}", json={"format": "flac"})
    assert r.status_code == 400 and r.json()["detail"]["message_pl"]
    r = client.patch(f"/api/preview/{pid}", json={"folder": "Inny"})
    assert r.status_code == 200 and r.json()["folder_override"] == "Inny"
