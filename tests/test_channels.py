"""T19: chapter albums in the job queue, the SponsorBlock choice, channel tiles (no network)."""

from __future__ import annotations

import shutil
import time
from pathlib import Path
from typing import Any

import pytest

from app import config, db, jobs, preview
from app.metadata import channels
from app.models import (
    AudioOrigin,
    CoverCandidate,
    LayoutMode,
    LinkKind,
    MatchResult,
    Preview,
    ReleaseMeta,
    Source,
    TrackMeta,
    error_dict,
)
from tests.api_client import api_client
from tests.test_jobs import FakePool, make_spec, manager, wait_job  # noqa: F401 - fixture

VIDEO_ID = "AAAAAAAAAAA"


# ---------------------------------------------------------------- jobs


class ChapterPool(FakePool):
    """download_chapters copies the sine file once per chapter; tracks as in FakePool."""

    def __init__(self, sine: dict[str, Path]) -> None:
        super().__init__(sine)
        self.chapter_payloads: list[dict] = []
        self.chapter_error: str | None = None

    async def run(self, kind: str, payload: dict, *, job_id: str, on_event: Any) -> dict:
        if kind != "download_chapters":
            self.chapter_payloads.append({"kind": kind, **payload})
            return await super().run(kind, payload, job_id=job_id, on_event=on_event)
        self.chapter_payloads.append(payload)
        if self.chapter_error:
            return error_dict(self.chapter_error)
        out = {}
        for ch in payload["chapters"][:-1]:  # the last one is "cut away" by SponsorBlock
            dst = Path(payload["tmp_dir"]) / f"{ch['track_key'].replace('#', '_')}.opus"
            shutil.copy2(self.sine["opus"], dst)
            out[ch["track_key"]] = str(dst)
        return {"paths": out, "reencoded": False}


@pytest.fixture
def fake_pool(sine_files: dict[str, Path], database: config.Config):  # type: ignore[no-untyped-def]
    from app import events, pool

    fake = ChapterPool(sine_files)
    pool.set_pool(fake)  # type: ignore[arg-type]
    events.set_bus(events.EventBus())
    yield fake
    pool.set_pool(None)
    events.set_bus(None)
    jobs.set_manager(None)


def chapter_preview(count: int = 3, *, sponsorblock: dict | None = None) -> Preview:
    tracks = [
        TrackMeta(
            key=f"{VIDEO_ID}#c{i}",
            video_id=VIDEO_ID,
            chapter_index=i,
            title=f"Song {i}",
            artist="Artist A",
            duration_s=200.0,
            track_number=i,
            disc_number=None,
            origin=AudioOrigin.CHAPTER,
            chapter_start_s=(i - 1) * 200.0,
            chapter_end_s=i * 200.0,
        )
        for i in range(1, count + 1)
    ]
    release = ReleaseMeta("Album X", "Artist A", 2001, count, 1, False, None, None, tracks)
    youtube: dict = {"title": "Artist A - Album X (Full Album)"}
    if sponsorblock is not None:
        youtube["sponsorblock"] = sponsorblock
    p = Preview(
        id=f"prev-{time.monotonic_ns()}",
        url=f"https://www.youtube.com/watch?v={VIDEO_ID}",
        kind=LinkKind.VIDEO,
        layout=LayoutMode.ALBUM,
        release=release,
        playlist_name=None,
        tracks=tracks,
        match=MatchResult("confident", Source.YTMUSIC, [], []),
        sources={Source.YOUTUBE: youtube},
        source_status={Source.YOUTUBE: "ok"},
        covers=[],
        chosen_cover=None,
        issues=[],
        auto_ready=True,
        paths={},
        folder_override=None,
        full_info_path=None,
        full_info_fetched_at=None,
        created_at=time.time(),
    )
    preview.store_preview(p)
    return p


async def test_chapter_album_downloads_once_and_is_cut(
    manager: jobs.JobManager,  # noqa: F811
    fake_pool: ChapterPool,
) -> None:
    p = chapter_preview(3)
    job_id = await manager.submit(make_spec(p))
    job = await wait_job(manager, job_id)
    assert len(fake_pool.chapter_payloads) == 1  # one download for the whole video
    payload = fake_pool.chapter_payloads[0]
    assert payload["url"] == f"https://www.youtube.com/watch?v={VIDEO_ID}"
    assert [c["track_key"] for c in payload["chapters"]] == [t.key for t in p.tracks]
    assert payload["chapters"][1] | {"title": None} == {
        "track_key": f"{VIDEO_ID}#c2",
        "index": 2,
        "title": None,
        "start_s": 200.0,
        "end_s": 400.0,
    }
    states = {t["key"]: t["state"] for t in job["tracks"]}
    assert states == {f"{VIDEO_ID}#c1": "done", f"{VIDEO_ID}#c2": "done", f"{VIDEO_ID}#c3": "error"}
    assert job["state"] == "done" and job["needs_review"] is True
    album = config.get_config().library / "Artist A" / "Album X"
    assert sorted(f.name for f in album.iterdir() if f.suffix == ".opus") == [
        "01 - Song 1.opus",
        "02 - Song 2.opus",
    ]
    rows = db.query("SELECT video_id, chapter_index FROM archive ORDER BY chapter_index")
    assert [(r["video_id"], r["chapter_index"]) for r in rows] == [(VIDEO_ID, 1), (VIDEO_ID, 2)]

    # Retry: only the failed chapter goes to the worker again.
    fake_pool.chapter_payloads.clear()
    await manager.retry(job_id)
    await wait_job(manager, job_id)
    assert [c["track_key"] for c in fake_pool.chapter_payloads[0]["chapters"]] == [f"{VIDEO_ID}#c3"]


async def test_chapter_error_marks_all_chapters(
    manager: jobs.JobManager,  # noqa: F811
    fake_pool: ChapterPool,
) -> None:
    fake_pool.chapter_error = "unavailable"
    p = chapter_preview(2)
    job = await wait_job(manager, await manager.submit(make_spec(p)))
    assert job["state"] == "error"
    assert {t["error_code"] for t in job["tracks"]} == {"unavailable"}


def test_sponsorblock_choice_of_preview() -> None:
    spec = make_spec(_bare_preview({"enabled": False}), sponsorblock=["sponsor"])
    jobs._t19_sponsorblock_choice(spec, _bare_preview({"enabled": False}))
    assert spec.sponsorblock is None
    jobs._t19_sponsorblock_choice(spec, _bare_preview({"enabled": True, "categories": ["intro"]}))
    assert spec.sponsorblock == ["intro"]
    spec.sponsorblock = ["sponsor"]
    jobs._t19_sponsorblock_choice(spec, _bare_preview(None))  # no choice: the preset wins
    assert spec.sponsorblock == ["sponsor"]


def _bare_preview(sb: dict | None) -> Preview:
    youtube = {} if sb is None else {"sponsorblock": sb}
    return Preview(
        id="x",
        url="",
        kind=LinkKind.VIDEO,
        layout=LayoutMode.SINGLE,
        release=None,
        playlist_name=None,
        tracks=[],
        match=MatchResult("confident", Source.YTMUSIC, [], []),
        sources={Source.YOUTUBE: youtube},
        source_status={},
        covers=[],
        chosen_cover=None,
        issues=[],
        auto_ready=True,
        paths={},
        folder_override=None,
        full_info_path=None,
        full_info_fetched_at=None,
        created_at=0.0,
    )


# ---------------------------------------------------------------- channels

ARTIST = {
    "name": "Radiohead",
    "albums": {
        "browseId": "UCartistAlbums",
        "params": "P1",
        "results": [{"title": "Kid A", "year": "2000", "browseId": "MPREb_kida"}],
    },
    "singles": {
        "results": [
            {
                "title": "Creep",
                "year": "1992",
                "browseId": "MPREb_creep",
                "thumbnails": [
                    {"url": "https://lh3.googleusercontent.com/a=w60-h60", "width": 60},
                    {"url": "https://lh3.googleusercontent.com/a=w226-h226", "width": 226},
                    {"url": "https://lh3.googleusercontent.com/a=w544-h544", "width": 544},
                ],
            },
            {"title": "Bad", "browseId": "not-an-album"},
        ]
    },
}
FULL_ALBUMS = [
    {"title": "OK Computer", "year": "1997", "browseId": "MPREb_okc"},
    {"title": "Kid A", "year": "2000", "browseId": "MPREb_kida"},
]


class FakeYTM:
    def __init__(self) -> None:
        self.calls: list[tuple] = []
        self.fail = False

    def get_artist(self, channel_id: str) -> dict:
        self.calls.append(("get_artist", channel_id))
        if self.fail:
            raise ValueError("not an artist")
        return ARTIST

    def get_artist_albums(self, browse_id: str, params: str) -> list:
        self.calls.append(("get_artist_albums", browse_id, params))
        return FULL_ALBUMS


class WorkerPool:
    def __init__(self, result: dict) -> None:
        self.result = result
        self.payloads: list[dict] = []

    async def run(self, kind: str, payload: dict, *, job_id: str, on_event: Any) -> dict:
        assert kind == "channel_list"
        self.payloads.append(payload)
        return self.result


@pytest.fixture
def ytm(database: Any, monkeypatch: pytest.MonkeyPatch):  # type: ignore[no-untyped-def]
    fake = FakeYTM()
    channels.set_client(fake)
    registered: list[str] = []

    async def register_remote(url: str, source: Source) -> CoverCandidate:
        registered.append(url)
        return CoverCandidate("c1", source, 226, 226, "/api/covers/c1/thumb", "/api/covers/c1/full")

    monkeypatch.setattr(channels.covers, "register_remote", register_remote)
    fake.registered = registered  # type: ignore[attr-defined]
    yield fake
    channels.set_client(None)


CHANNEL = "UC" + "a" * 22


async def test_channel_from_ytmusic(ytm: FakeYTM) -> None:
    out = await channels.channel_overview(f"https://music.youtube.com/channel/{CHANNEL}")
    assert out["name"] == "Radiohead"
    assert [(i["kind"], i["title"], i["year"]) for i in out["items"]] == [
        ("album", "OK Computer", 1997),
        ("album", "Kid A", 2000),
        ("single", "Creep", 1992),
    ]
    assert out["items"][0]["url"] == "https://music.youtube.com/browse/MPREb_okc"
    assert out["items"][2]["cover"] == "/api/covers/c1/thumb"
    assert out["items"][0]["cover"] is None
    assert ytm.registered == ["https://lh3.googleusercontent.com/a=w226-h226"]  # type: ignore[attr-defined]
    assert ("get_artist_albums", "UCartistAlbums", "P1") in ytm.calls


async def test_channel_handle_falls_back_to_releases(
    ytm: FakeYTM, monkeypatch: pytest.MonkeyPatch
) -> None:
    ytm.fail = True
    worker = WorkerPool(
        {
            "channel_id": CHANNEL,
            "channel": "Some Band",
            "items": [
                {"id": "OLAK5uy_abcdefghijk", "title": "First EP", "thumbnail": None},
                {"id": "PLnotanalbum123", "title": "Mix", "thumbnail": None},
            ],
        }
    )
    monkeypatch.setattr(channels.pool, "get_pool", lambda: worker)
    out = await channels.channel_overview("https://www.youtube.com/@someband/videos")
    assert worker.payloads[0]["url"] == "https://www.youtube.com/@someband/releases"
    assert ("get_artist", CHANNEL) in ytm.calls
    assert out["name"] == "Some Band"
    assert out["items"] == [
        {
            "id": "OLAK5uy_abcdefghijk",
            "kind": "release",
            "title": "First EP",
            "year": None,
            "url": "https://music.youtube.com/playlist?list=OLAK5uy_abcdefghijk",
            "cover": None,
        }
    ]


async def test_channel_errors(ytm: FakeYTM, monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(channels.ChannelError) as bad:
        await channels.channel_overview("https://www.youtube.com/watch?v=AAAAAAAAAAA")
    assert bad.value.status == 400
    ytm.fail = True
    monkeypatch.setattr(
        channels.pool,
        "get_pool",
        lambda: WorkerPool({"error": {"message_pl": "Kanał nie istnieje."}}),
    )
    with pytest.raises(channels.ChannelError) as failed:
        await channels.channel_overview(f"https://www.youtube.com/channel/{CHANNEL}")
    assert failed.value.message_pl == "Kanał nie istnieje."


def test_channels_api(ytm: FakeYTM) -> None:
    with api_client() as client:
        r = client.post("/api/channels", json={"url": f"https://www.youtube.com/channel/{CHANNEL}"})
        assert r.status_code == 200 and len(r.json()["items"]) == 3
        r = client.post("/api/channels", json={"url": "https://example.com/x"})
        assert r.status_code == 400 and r.json()["detail"]["code"] == "bad_link"
        r = client.put("/api/sponsorblock/nope", json={"enabled": True})
        assert r.status_code == 404
        r = client.put("/api/sponsorblock/nope", json={"enabled": "yes"})
        assert r.status_code == 400


def test_channel_list_rejects_other_urls() -> None:
    from app.worker import extract

    with pytest.raises(ValueError):
        extract.channel_list({"url": "https://evil.example/@x/releases"}, lambda e: None)
