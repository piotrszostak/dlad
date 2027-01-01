"""Queue, archive, finalization and resume (T13) with a fake worker pool."""

from __future__ import annotations

import asyncio
import dataclasses
import errno
import io
import os
import shutil
import subprocess
import time
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from mutagen.oggopus import OggOpus
from PIL import Image

from app import (
    config,
    covers,
    db,
    events,
    jobs,
    library,
    paths,
    playlists,
    pool,
    preview,
    replaygain,
    settings,
    tagging,
)
from app.models import (
    TEMPLATE_DEFAULT,
    AudioOrigin,
    Format,
    Issue,
    JobSpec,
    LayoutMode,
    LinkKind,
    MatchResult,
    Preview,
    ReleaseMeta,
    Source,
    TrackMeta,
    error_dict,
)
from app.worker import entry
from tests.api_client import api_client

TERMINAL = ("done", "error", "cancelled")
ALLOWED_OPUS_KEYS = {
    "TITLE",
    "ARTIST",
    "ALBUM",
    "ALBUMARTIST",
    "TRACKNUMBER",
    "TRACKTOTAL",
    "DATE",
    "DISCNUMBER",
    "DISCTOTAL",
    "COMPILATION",
    "METADATA_BLOCK_PICTURE",
    "R128_TRACK_GAIN",
    "R128_ALBUM_GAIN",
}


# ---------------------------------------------------------------- fake pool


class FakePool:
    """run("download_track") copies a sine file into tmp_dir; helper runs real naming."""

    def __init__(self, sine: dict[str, Path]) -> None:
        self.sine = sine
        self.calls: list[str] = []
        self.fail: dict[str, str] = {}  # video_id -> error code
        self.block: set[str] = set()  # video ids waiting until cancelled
        self.cancelled: set[str] = set()
        self.started: asyncio.Event | None = None

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def run(self, kind: str, payload: dict, *, job_id: str, on_event: Any) -> dict:
        assert kind == "download_track"
        video_id = payload["video_id"]
        self.calls.append(video_id)
        on_event(
            {
                "type": "progress",
                "track_key": payload["track_key"],
                "stage": "download",
                "percent": 50.0,
                "speed_bps": None,
                "eta_s": None,
                "message": None,
            }
        )
        if self.started is not None:
            self.started.set()
        while video_id in self.block and job_id not in self.cancelled:
            await asyncio.sleep(0.01)
        if job_id in self.cancelled:
            return error_dict("cancelled")
        if video_id in self.fail:
            return error_dict(self.fail[video_id], detail="fake failure")
        fmt = payload["format"]
        dst = Path(payload["tmp_dir"]) / f"{payload['track_key']}.{fmt}"
        shutil.copy2(self.sine[fmt], dst)
        return {"path": str(dst), "reencoded": False, "duration_s": 3.0, "acodec": fmt}

    async def cancel(self, job_id: str) -> None:
        self.cancelled.add(job_id)

    async def helper(self, fn: str, payload: dict) -> dict:
        return await asyncio.to_thread(entry.run_helper, fn, payload)


@pytest.fixture
def fake_pool(sine_files: dict[str, Path], database: config.Config) -> Iterator[FakePool]:
    fake = FakePool(sine_files)
    pool.set_pool(fake)  # type: ignore[arg-type]
    events.set_bus(events.EventBus())
    yield fake
    pool.set_pool(None)
    events.set_bus(None)
    jobs.set_manager(None)


@pytest.fixture
async def manager(fake_pool: FakePool) -> AsyncIterator[jobs.JobManager]:
    mgr = jobs.JobManager()
    jobs.set_manager(mgr)
    await mgr.start()
    yield mgr
    await mgr.stop()


# ---------------------------------------------------------------- data helpers


def vid(n: int) -> str:
    return f"vid{n:08d}"


def make_tracks(count: int, *, origin: AudioOrigin = AudioOrigin.OFFICIAL) -> list[TrackMeta]:
    return [
        TrackMeta(
            key=vid(i),
            video_id=vid(i),
            chapter_index=None,
            title=f"Song {i}",
            artist="Artist A",
            duration_s=3.0,
            track_number=i,
            disc_number=None,
            origin=origin,
        )
        for i in range(1, count + 1)
    ]


async def cover_id() -> str:
    buf = io.BytesIO()
    Image.new("RGB", (640, 360), (200, 30, 30)).save(buf, "JPEG")
    return (await covers.register_bytes(buf.getvalue(), Source.USER)).id


async def make_preview(
    count: int = 3,
    *,
    layout: LayoutMode = LayoutMode.ALBUM,
    with_cover: bool = True,
    issues: list[Issue] | None = None,
) -> Preview:
    tracks = make_tracks(count)
    release = None
    playlist_name = None
    if layout is LayoutMode.ALBUM:
        release = ReleaseMeta(
            album="Album X",
            album_artist="Artist A",
            release_year=2001,
            total_tracks=count,
            total_discs=1,
            compilation=False,
            mb_release_id="mb-release-1",
            mb_release_group_id=None,
            tracks=tracks,
        )
    elif layout is LayoutMode.PLAYLIST:
        playlist_name = "Moja składanka"
        for i, t in enumerate(tracks, start=1):
            t.playlist_position = i
            t.origin = AudioOrigin.VIDEO
    else:
        tracks[0].origin = AudioOrigin.VIDEO
    chosen = await cover_id() if with_cover else None
    p = Preview(
        id=f"prev-{time.monotonic_ns()}",
        url="https://music.youtube.com/browse/MPREb_test",
        kind=LinkKind.YTM_ALBUM,
        layout=layout,
        release=release,
        playlist_name=playlist_name,
        tracks=tracks,
        match=MatchResult("confident", Source.YTMUSIC, [], []),
        sources={},
        source_status={Source.YTMUSIC: "ok"},
        covers=[c for c in [covers.get_candidate(chosen)] if c] if chosen else [],
        chosen_cover=chosen,
        issues=issues or [],
        auto_ready=True,
        paths={},
        folder_override=None,
        full_info_path=None,
        full_info_fetched_at=None,
        created_at=time.time(),
    )
    preview.store_preview(p)
    return p


def make_spec(p: Preview, fmt: str = "opus", **kw: Any) -> JobSpec:
    values: dict[str, Any] = {
        "preview_id": p.id,
        "preset_id": "album-opus",
        "format": Format(fmt),
        "target_root": str(config.get_config().library),
        "template": TEMPLATE_DEFAULT,
        "collision_policy": "skip",
        "sponsorblock": None,
        "replaygain": False,
        "ydl_extra": {},
        "selected_keys": [t.key for t in p.tracks],
    }
    values.update(kw)
    return JobSpec(**values)


async def wait_job(mgr: jobs.JobManager, job_id: str, states: tuple[str, ...] = TERMINAL) -> dict:
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        job = mgr.get_job(job_id)
        if job is not None and job["state"] in states:
            return job
        await asyncio.sleep(0.02)
    raise AssertionError(f"job did not reach {states}: {mgr.get_job(job_id)}")


def library_files() -> list[Path]:
    root = config.get_config().library
    return sorted(p for p in root.rglob("*") if p.is_file())


def library_entries() -> list[Path]:
    root = config.get_config().library
    return sorted(root.rglob("*"))


def assert_clean_library() -> None:
    """Only audio files and cover.jpg; no temp folders."""
    for entry_path in library_entries():
        assert paths.TMP_DIR_NAME not in entry_path.parts, entry_path
        if entry_path.is_file():
            assert entry_path.suffix in (".opus", ".m4a", ".mp3") or entry_path.name == "cover.jpg"


# ---------------------------------------------------------------- album flow


async def test_album_with_one_failed_track_is_done_and_needs_review(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(3)
    fake_pool.fail[vid(2)] = "unavailable"
    job_id = await manager.submit(make_spec(p))
    job = await wait_job(manager, job_id)

    assert job["state"] == "done"
    assert job["needs_review"] is True
    assert any("Song 2" in r and "niedostępny" in r for r in job["review_reasons"])
    states = {t["key"]: t["state"] for t in job["tracks"]}
    assert states == {vid(1): "done", vid(2): "error", vid(3): "done"}
    failed = next(t for t in job["tracks"] if t["key"] == vid(2))
    assert failed["error_code"] == "unavailable"
    assert job["progress"]["done"] == 2 and job["progress"]["total"] == 3
    assert job["folder"] == "Artist A/Album X"
    assert job["cover_thumb"] and job["cover_thumb"].startswith("/api/covers/")

    album_dir = config.get_config().library / "Artist A" / "Album X"
    names = sorted(p.name for p in album_dir.iterdir())
    assert names == ["01 - Song 1.opus", "03 - Song 3.opus", "cover.jpg"]
    assert_clean_library()

    row = db.query_one("SELECT * FROM library_albums")
    assert row["folder_path"] == str(album_dir)
    assert row["needs_review"] == 1
    assert db.loads(row["formats"]) == ["opus"]
    assert row["mb_release_id"] == "mb-release-1"
    assert row["origin"] == "dlad"
    assert any("Song 2" in r for r in db.loads(row["review_reasons"]))
    assert len(db.query("SELECT * FROM library_tracks")) == 2
    assert len(db.query("SELECT * FROM archive WHERE format = 'opus'")) == 2


async def test_done_job_links_to_its_library_album(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(2)
    job_id = await manager.submit(make_spec(p))
    job = await wait_job(manager, job_id)

    album = db.query_one("SELECT id FROM library_albums")
    assert job["album_id"] == album["id"]
    listed = manager.list_jobs(state="done")["items"]
    assert [j["album_id"] for j in listed] == [album["id"]]


async def test_job_without_library_album_has_no_album_id(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    # Jobs from before the link, or whose album was removed from the library.
    p = await make_preview(1)
    job_id = await manager.submit(make_spec(p))
    await wait_job(manager, job_id)
    db.execute("DELETE FROM library_albums")

    job = manager.get_job(job_id)
    assert job is not None and job["state"] == "done"
    assert job["album_id"] is None
    queued = await jobs.JobManager().submit(make_spec(await make_preview(1)))
    assert jobs.JobManager().get_job(queued)["album_id"] is None


async def test_multi_disc_track_total_is_that_of_the_disc(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    """One pasted track of a 2-disc album (3 + 2 tracks): the total comes from the source."""
    p = await make_preview(1)
    assert p.release is not None
    for t in (*p.tracks, *p.release.tracks):
        t.disc_number = 2
    p.release.total_tracks, p.release.total_discs = 5, 2
    numbers = [(1, 1), (1, 2), (1, 3), (2, 1), (2, 2)]
    p.sources[Source.DEEZER] = {
        "album": "Album X",
        "total_tracks": 5,
        "total_discs": 2,
        "tracks": [{"disc_number": d, "track_number": n} for d, n in numbers],
    }
    preview.store_preview(p)
    job = await wait_job(manager, await manager.submit(make_spec(p)))
    assert job["state"] == "done"
    [path] = (config.get_config().library / "Artist A" / "Album X").glob("*.opus")
    tags = tagging.read_tags(path)
    assert (tags["track_number"], tags["total_tracks"]) == (1, 2)
    assert (tags["disc_number"], tags["total_discs"]) == (2, 2)


async def test_files_have_only_basic_tags_and_cover(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(2)
    job = await wait_job(manager, await manager.submit(make_spec(p, replaygain=True)))
    assert job["state"] == "done" and not job["needs_review"]
    path = config.get_config().library / "Artist A" / "Album X" / "01 - Song 1.opus"
    keys = {k.upper() for k, _v in OggOpus(path).tags}
    assert keys <= ALLOWED_OPUS_KEYS
    assert {"R128_TRACK_GAIN", "R128_ALBUM_GAIN", "METADATA_BLOCK_PICTURE"} <= keys
    tags = tagging.read_tags(path)
    assert tags["title"] == "Song 1"
    assert tags["album"] == "Album X"
    assert tags["album_artist"] == "Artist A"
    assert tags["track_number"] == 1 and tags["total_tracks"] == 2
    assert tags["release_year"] == 2001
    assert tags["has_cover"] is True
    assert tags["mb_release_id"] is None


async def test_all_tracks_failed_is_error(manager: jobs.JobManager, fake_pool: FakePool) -> None:
    p = await make_preview(2)
    fake_pool.fail = {vid(1): "geo", vid(2): "geo"}
    job = await wait_job(manager, await manager.submit(make_spec(p)))
    assert job["state"] == "error"
    assert job["error"]["code"] == "geo"
    assert library_files() == []
    assert_clean_library()


async def test_retry_downloads_only_failed_tracks(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(3)
    fake_pool.fail[vid(3)] = "network"
    job_id = await manager.submit(make_spec(p))
    await wait_job(manager, job_id)
    fake_pool.fail.clear()
    fake_pool.calls.clear()
    await manager.retry(job_id)
    job = await wait_job(manager, job_id)
    assert fake_pool.calls == [vid(3)]
    assert job["state"] == "done"
    assert job["needs_review"] is False
    row = db.query_one("SELECT needs_review, review_reasons FROM library_albums")
    assert row["needs_review"] == 0
    with pytest.raises(jobs.JobError):
        await manager.retry(job_id)


async def test_unresolved_preview_issue_marks_review(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    issue = Issue(
        id="i1", kind="release_match", message="Niepewne dopasowanie wydania.", actions=[]
    )
    p = await make_preview(1, issues=[issue])
    job = await wait_job(manager, await manager.submit(make_spec(p)))
    assert job["state"] == "done"
    assert job["review_reasons"] == ["Niepewne dopasowanie wydania."]
    assert db.query_one("SELECT needs_review FROM library_albums")["needs_review"] == 1


# ---------------------------------------------------------------- cancel, resume


async def test_cancel_during_download(manager: jobs.JobManager, fake_pool: FakePool) -> None:
    p = await make_preview(2)
    fake_pool.block = {vid(1), vid(2)}
    job_id = await manager.submit(make_spec(p))
    await wait_job(manager, job_id, ("downloading",))
    while len(fake_pool.calls) < 2:
        await asyncio.sleep(0.01)
    await manager.cancel(job_id)
    job = await wait_job(manager, job_id)
    assert job["state"] == "cancelled"
    assert job["error"]["code"] == "cancelled"
    assert library_files() == []
    assert_clean_library()
    assert manager.status()["active"] == 0


async def test_cancel_queued_job(fake_pool: FakePool) -> None:
    mgr = jobs.JobManager()
    await mgr.start()
    try:
        mgr._brake_until = time.time() + 600  # the brake holds the job in the queue
        p = await make_preview(1)
        job_id = await mgr.submit(make_spec(p))
        assert mgr.get_job(job_id)["state"] == "queued"
        await mgr.cancel(job_id)
        assert mgr.get_job(job_id)["state"] == "cancelled"
        assert fake_pool.calls == []
    finally:
        await mgr.stop()


async def test_resume_after_restart_skips_finished_tracks(fake_pool: FakePool) -> None:
    p = await make_preview(3)
    first = jobs.JobManager()  # never started: behaves like the app before a crash
    job_id = await first.submit(make_spec(p))
    library = config.get_config().library
    tmp = paths.tmp_dir_for(library, job_id)
    done_file = library / "Artist A" / "Album X" / "01 - Song 1.opus"
    done_file.parent.mkdir(parents=True)
    shutil.copy2(fake_pool.sine["opus"], done_file)
    downloaded = tmp / f"{vid(2)}.opus"
    shutil.copy2(fake_pool.sine["opus"], downloaded)
    db.execute("UPDATE jobs SET state = 'tagging', started_at = 1 WHERE id = ?", (job_id,))
    db.execute(
        "UPDATE job_tracks SET state = 'done', final_path = ? WHERE track_key = ?",
        (str(done_file), vid(1)),
    )
    db.execute(
        "UPDATE job_tracks SET state = 'downloaded', tmp_path = ? WHERE track_key = ?",
        (str(downloaded), vid(2)),
    )
    db.execute("UPDATE job_tracks SET state = 'downloading' WHERE track_key = ?", (vid(3),))

    second = jobs.JobManager()
    await second.start()
    try:
        job = await wait_job(second, job_id)
    finally:
        await second.stop()
    assert fake_pool.calls == [vid(3)]
    assert job["state"] == "done"
    assert [t["state"] for t in job["tracks"]] == ["done", "done", "done"]
    names = sorted(x.name for x in done_file.parent.iterdir())
    assert names == ["01 - Song 1.opus", "02 - Song 2.opus", "03 - Song 3.opus", "cover.jpg"]
    assert_clean_library()


async def test_resume_redownloads_when_tmp_file_is_gone(fake_pool: FakePool) -> None:
    p = await make_preview(1)
    first = jobs.JobManager()
    job_id = await first.submit(make_spec(p))
    db.execute("UPDATE jobs SET state = 'downloading' WHERE id = ?", (job_id,))
    db.execute(
        "UPDATE job_tracks SET state = 'downloaded', tmp_path = ? WHERE job_id = ?",
        (str(config.get_config().data_dir / "missing.opus"), job_id),
    )
    second = jobs.JobManager()
    await second.start()
    try:
        job = await wait_job(second, job_id)
    finally:
        await second.stop()
    assert fake_pool.calls == [vid(1)]
    assert job["state"] == "done"


# ---------------------------------------------------------------- archive


async def test_archive_same_format_skips_other_format_downloads(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(2)
    await wait_job(manager, await manager.submit(make_spec(p)))
    assert len(fake_pool.calls) == 2

    again = await wait_job(manager, await manager.submit(make_spec(p)))
    assert len(fake_pool.calls) == 2  # nothing downloaded
    assert again["state"] == "done"
    assert [t["state"] for t in again["tracks"]] == ["skipped", "skipped"]

    mp3 = await wait_job(manager, await manager.submit(make_spec(p, "mp3")))
    assert mp3["state"] == "done"
    assert len(fake_pool.calls) == 4
    rows = db.query("SELECT * FROM library_albums")
    assert len(rows) == 1
    assert db.loads(rows[0]["formats"]) == ["opus", "mp3"]
    album_dir = config.get_config().library / "Artist A" / "Album X"
    assert sorted(x.name for x in album_dir.iterdir()) == [
        "01 - Song 1.mp3",
        "01 - Song 1.opus",
        "02 - Song 2.mp3",
        "02 - Song 2.opus",
        "cover.jpg",
    ]
    assert len(db.query("SELECT * FROM library_tracks")) == 4
    assert_clean_library()


async def test_archived_track_from_other_album_is_copied_not_skipped(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    # A single downloaded first must not leave a hole in the album downloaded later.
    first = await make_preview(2)
    await wait_job(manager, await manager.submit(make_spec(first)))
    fake_pool.calls.clear()

    other = await make_preview(2)
    assert other.release is not None
    other.release.album = "Album Y"
    other.release.mb_release_id = "mb-release-2"
    preview.store_preview(other)
    job_id = await manager.submit(make_spec(other))
    job = await wait_job(manager, job_id)

    assert fake_pool.calls == []  # copied from disk, nothing downloaded again
    assert job["state"] == "done"
    assert [t["state"] for t in job["tracks"]] == ["done", "done"]
    lib = config.get_config().library / "Artist A"
    copied = lib / "Album Y" / "01 - Song 1.opus"
    assert OggOpus(copied)["album"] == ["Album Y"]
    assert OggOpus(lib / "Album X" / "01 - Song 1.opus")["album"] == ["Album X"]
    assert "kopiuję" in manager.job_log(job_id)
    assert_clean_library()


async def test_album_in_library_gets_new_files_in_its_folder(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    # Another source spelled the title differently: still one album, one folder.
    first = await make_preview(2)
    await wait_job(manager, await manager.submit(make_spec(first)))
    other = await make_preview(2)
    assert other.release is not None
    other.release.album = "Album: X"
    other.release.mb_release_id = None
    preview.store_preview(other)
    job = await wait_job(manager, await manager.submit(make_spec(other, "mp3")))

    assert job["state"] == "done"
    lib = config.get_config().library / "Artist A"
    assert [d.name for d in lib.iterdir()] == ["Album X"]
    assert (lib / "Album X" / "01 - Song 1.mp3").is_file()
    assert len(db.query("SELECT * FROM library_albums")) == 1


async def test_folder_typed_in_another_letter_case_is_the_same_album_on_exfat(
    manager: jobs.JobManager, fake_pool: FakePool, ignores_case: None
) -> None:
    await wait_job(manager, await manager.submit(make_spec(await make_preview(1))))
    p = await make_preview(1)
    p.folder_override = "ARTIST a/album X"
    preview.store_preview(p)

    job = await wait_job(manager, await manager.submit(make_spec(p, "mp3")))

    folder = config.get_config().library / "Artist A" / "Album X"
    assert job["tracks"][0]["final_path"] == str(folder / "01 - Song 1.mp3")
    assert [r["folder_path"] for r in db.query("SELECT * FROM library_albums")] == [str(folder)]


async def test_disconnected_folder_fails_before_the_download(
    manager: jobs.JobManager, fake_pool: FakePool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    gone = tmp_path / "media" / "stick" / "Muzyka"
    monkeypatch.setattr(
        config, "_current", dataclasses.replace(config.get_config(), library=gone, folders=())
    )
    p = await make_preview(1)
    gone.parent.parent.mkdir()
    gone.parent.parent.chmod(0o500)  # the system removed the mount point, like /run/media/<user>
    try:
        job_id = await manager.submit(make_spec(p, target_root=str(gone)))
        job = await wait_job(manager, job_id)
    finally:
        gone.parent.parent.chmod(0o700)

    assert fake_pool.calls == []
    assert job["error"]["code"] == "folder_denied"
    assert job["error"]["message_pl"] == (
        f"Folder {gone} jest odłączony albo niedostępny. Podłącz dysk i kliknij „Ponów”."
    )


async def test_disk_pulled_out_during_the_download_is_named(
    manager: jobs.JobManager, fake_pool: FakePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Seen with a real USB stick: the folder still "exists" for a moment, reading it fails.
    root = config.get_config().library
    pulled = False
    scandir = os.scandir

    def move(*_args: Any, **_kw: Any) -> Path:
        nonlocal pulled
        pulled = True
        raise OSError(errno.ENODEV, "No such device")

    def scan(path: Any = ".") -> Any:
        if pulled and path == root:
            raise OSError(errno.EIO, "Input/output error", str(path))
        return scandir(path)

    p = await make_preview(1)
    monkeypatch.setattr(jobs.paths, "atomic_move", move)
    monkeypatch.setattr(os, "scandir", scan)
    job = await wait_job(manager, await manager.submit(make_spec(p)))

    assert job["tracks"][0]["error_message"] == (
        f"Folder {root} jest odłączony albo niedostępny. Podłącz dysk i kliknij „Ponów”."
    )


async def test_archive_entry_without_file_downloads_again(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(2)
    await wait_job(manager, await manager.submit(make_spec(p)))
    gone = config.get_config().library / "Artist A" / "Album X" / "02 - Song 2.opus"
    gone.unlink()
    fake_pool.calls.clear()
    job_id = await manager.submit(make_spec(p))
    job = await wait_job(manager, job_id)
    assert fake_pool.calls == [vid(2)]
    assert [t["state"] for t in job["tracks"]] == ["skipped", "done"]
    assert gone.is_file()
    assert "zniknął" in manager.job_log(job_id)


async def test_track_kept_outside_the_library_downloads_again(
    manager: jobs.JobManager, fake_pool: FakePool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    # The user chose another music folder: files left in the old one are not in the Library.
    p = await make_preview(2)
    first = await manager.submit(make_spec(p))
    await wait_job(manager, first)
    assert manager.get_job(first)["album_id"] is not None
    new = tmp_path / "new folder"
    new.mkdir()
    monkeypatch.setattr(
        config, "_current", dataclasses.replace(config.get_config(), library=new, folders=())
    )
    fake_pool.calls.clear()
    second = await manager.submit(make_spec(p))
    job = await wait_job(manager, second)
    assert sorted(fake_pool.calls) == [vid(1), vid(2)]
    assert [t["state"] for t in job["tracks"]] == ["done", "done"]
    assert (new / "Artist A" / "Album X" / "01 - Song 1.opus").is_file()
    assert "zniknął" not in manager.job_log(second)
    assert manager.get_job(first)["album_id"] is None  # its album is hidden
    assert job["album_id"] is not None


async def test_retry_after_a_folder_change_uses_the_new_folder(
    manager: jobs.JobManager, fake_pool: FakePool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    p = await make_preview(2)
    fake_pool.fail[vid(2)] = "unavailable"
    job_id = await manager.submit(make_spec(p))
    await wait_job(manager, job_id)
    new = tmp_path / "new folder"
    new.mkdir()
    monkeypatch.setattr(
        config, "_current", dataclasses.replace(config.get_config(), library=new, folders=())
    )
    fake_pool.fail.clear()
    await manager.retry(job_id)
    job = await wait_job(manager, job_id)
    assert job["state"] == "done"
    assert job["target_root"] == str(new)
    assert (new / "Artist A" / "Album X" / "02 - Song 2.opus").is_file()


async def test_collision_with_existing_file_skips(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(1)
    existing = config.get_config().library / "Artist A" / "Album X" / "01 - Song 1.opus"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"not mine")
    job = await wait_job(manager, await manager.submit(make_spec(p)))
    assert job["state"] == "done"
    assert job["tracks"][0]["state"] == "skipped"
    assert existing.read_bytes() == b"not mine"
    assert_clean_library()


async def _overwrite_job(
    manager: jobs.JobManager, fake_pool: FakePool, p: Preview, agreed: dict[str, str]
) -> str:
    """A job started after the answer "overwrite" about `agreed`, held in its first download."""
    p.sources[Source.USER] = {"collision": "overwrite", "overwrite_files": agreed}
    preview.store_preview(p)
    fake_pool.block.add(vid(1))
    fake_pool.started = asyncio.Event()
    job_id = await manager.submit(make_spec(p, collision_policy="overwrite"))
    await asyncio.wait_for(fake_pool.started.wait(), 5)
    return job_id


def _library_file(rel: str) -> Path:
    file = config.get_config().library / rel
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(b"not mine")
    return file


@pytest.mark.parametrize("answer_dropped", [False, True])
async def test_overwrite_spares_a_file_under_a_name_changed_during_the_download(
    manager: jobs.JobManager, fake_pool: FakePool, answer_dropped: bool
) -> None:
    p = await make_preview(2)
    agreed = {vid(1): "Artist A/Album X/01 - Song 1.opus"}
    old = _library_file(agreed[vid(1)])
    job_id = await _overwrite_job(manager, fake_pool, p, agreed)

    new = _library_file("Artist A/Album X/Inna nazwa.opus")
    p.tracks[0].name_override = "Inna nazwa"
    if answer_dropped:  # the preview noticed the new file and asks again
        del p.sources[Source.USER]["collision"]
    preview.store_preview(p)
    fake_pool.block.clear()
    job = await wait_job(manager, job_id)

    assert [t["state"] for t in job["tracks"]] == ["skipped", "done"]
    assert new.read_bytes() == old.read_bytes() == b"not mine"
    assert_clean_library()


async def test_overwrite_replaces_the_agreed_file_but_not_one_that_appeared_later(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(2)
    agreed = {vid(1): "Artist A/Album X/01 - Song 1.opus"}
    old = _library_file(agreed[vid(1)])
    job_id = await _overwrite_job(manager, fake_pool, p, agreed)
    later = _library_file("Artist A/Album X/02 - Song 2.opus")
    fake_pool.block.clear()
    job = await wait_job(manager, job_id)

    assert [t["state"] for t in job["tracks"]] == ["done", "skipped"]
    assert old.read_bytes() != b"not mine"
    assert later.read_bytes() == b"not mine"


async def test_overwrite_spares_a_file_that_appeared_while_tagging(
    manager: jobs.JobManager, fake_pool: FakePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    p = await make_preview(1)
    job_id = await _overwrite_job(manager, fake_pool, p, {})
    write_tags = tagging.write_tags
    late: list[Path] = []

    def tag_then_file(*args: Any) -> None:
        write_tags(*args)
        late.append(_library_file("Artist A/Album X/01 - Song 1.opus"))

    monkeypatch.setattr(tagging, "write_tags", tag_then_file)
    fake_pool.block.clear()
    job = await wait_job(manager, job_id)

    assert job["tracks"][0]["state"] == "error"
    assert late[0].read_bytes() == b"not mine"


async def test_overwrite_follows_a_playlists_folder_renamed_by_a_language_change(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(1, layout=LayoutMode.PLAYLIST)
    names = list(playlists.PLAYLISTS_FOLDERS.values())
    now = playlists.folder(config.get_config().library)
    before = next(n for n in names if n != now)
    planned = "Moja składanka/01 - Artist A - Song 1.opus"
    old = _library_file(f"{now}/{planned}")
    job_id = await _overwrite_job(manager, fake_pool, p, {vid(1): f"{before}/{planned}"})
    fake_pool.block.clear()
    job = await wait_job(manager, job_id)

    assert job["tracks"][0]["state"] == "done", job["tracks"][0]
    assert old.read_bytes() != b"not mine"


async def test_part_of_a_long_playlist_keeps_the_numbers_shown_in_the_preview(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(100, layout=LayoutMode.PLAYLIST, with_cover=False)
    job = await wait_job(manager, await manager.submit(make_spec(p, selected_keys=[vid(7)])))
    assert job["state"] == "done"
    assert [f.name for f in library_files()] == ["007 - Artist A - Song 7.opus"]


# ---------------------------------------------------------------- brake, space


async def test_brake_requeues_and_resume_continues(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    sub = events.get_bus().subscribe(["system"])
    p = await make_preview(2)
    fake_pool.fail[vid(1)] = "rate_limited"
    job_id = await manager.submit(make_spec(p))
    job = await wait_job(manager, job_id, ("queued",))
    while manager.status()["active"]:
        await asyncio.sleep(0.01)
    status = manager.status()
    assert status["brake"] is not None
    assert status["brake"]["until"] > time.time() + jobs.BRAKE_SECONDS - 5
    assert "429" in status["brake"]["reason"]
    job = manager.get_job(job_id)
    assert job["state"] == "queued"
    assert {t["key"]: t["state"] for t in job["tracks"]}[vid(1)] == "queued"
    brake_event = await asyncio.wait_for(sub.__anext__(), 2)
    assert brake_event["type"] == "system.brake" and brake_event["data"]["until"]

    fake_pool.fail.clear()
    await manager.resume()
    job = await wait_job(manager, job_id)
    assert job["state"] == "done"
    assert manager.status()["brake"] is None
    assert fake_pool.calls.count(vid(2)) == 1  # downloaded once, kept across the brake
    released = await asyncio.wait_for(sub.__anext__(), 2)
    assert released["data"] == {"reason": None, "until": None}
    sub.close()


async def test_no_space(
    manager: jobs.JobManager, fake_pool: FakePool, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs.paths, "free_space", lambda _p: 1024)
    p = await make_preview(2)
    job = await wait_job(manager, await manager.submit(make_spec(p)))
    assert job["state"] == "error"
    assert job["error"]["code"] == "no_space"
    assert "miejsca" in job["error"]["message_pl"]
    assert fake_pool.calls == []


# ---------------------------------------------------------------- single, playlist


async def test_single_without_cover_file(manager: jobs.JobManager, fake_pool: FakePool) -> None:
    p = await make_preview(1, layout=LayoutMode.SINGLE)
    job = await wait_job(manager, await manager.submit(make_spec(p)))
    assert job["state"] == "done"
    files = library_files()
    assert [f.relative_to(config.get_config().library).as_posix() for f in files] == [
        "Artist A/Single/Song 1.opus"
    ]
    assert tagging.read_tags(files[0])["has_cover"] is True
    row = db.query_one("SELECT layout, cover_path FROM library_albums")
    assert row["layout"] == "single" and row["cover_path"] is None


async def make_single_choice(count: int = 3, selected: int = 1) -> Preview:
    """An album preview with "Zapisz jako: Singiel" and the first `selected` tracks chosen."""
    p = await make_preview(count)
    for t in p.tracks[selected:]:
        t.selected = False
    p.sources[Source.USER] = {"save_as": "single"}
    preview.store_preview(p)
    return p


def selected_spec(p: Preview, **kw: Any) -> JobSpec:
    return make_spec(p, selected_keys=[t.key for t in p.tracks if t.selected], **kw)


def library_paths() -> list[str]:
    root = config.get_config().library
    return [f.relative_to(root).as_posix() for f in library_files()]


def assert_single_tags(path: Path) -> None:
    tags = tagging.read_tags(path)
    assert (tags["title"], tags["album"], tags["album_artist"]) == ("Song 1", "Song 1", "Artist A")
    assert tags["track_number"] is None and tags["total_tracks"] is None
    assert tags["release_year"] is None and tags["has_cover"] is True


async def test_album_track_saved_as_a_single(manager: jobs.JobManager, fake_pool: FakePool) -> None:
    p = await make_single_choice()
    duplicate = Issue(id="duplicate", kind="duplicate", message="Już jest.", actions=[])
    p.issues = [duplicate]
    preview.store_preview(p)
    job = await wait_job(manager, await manager.submit(selected_spec(p, replaygain=True)))

    assert job["state"] == "done" and not job["needs_review"]
    assert (job["title"], job["artist"], job["folder"]) == ("Song 1", "Artist A", "Artist A/Single")
    assert library_paths() == ["Artist A/Single/Song 1.opus"]  # no cover.jpg
    file = library_files()[0]
    assert_single_tags(file)
    keys = {k.upper() for k, _v in OggOpus(file).tags}
    assert "R128_TRACK_GAIN" in keys and "R128_ALBUM_GAIN" not in keys
    row = db.query_one("SELECT * FROM library_albums")
    assert (row["layout"], row["album"], row["album_artist"]) == ("single", "Single", "Artist A")
    assert row["release_year"] is None and row["mb_release_id"] is None
    assert row["cover_path"] is None
    assert db.query_one("SELECT track FROM library_tracks")["track"] is None
    assert_clean_library()


async def test_two_tracks_are_an_album_despite_the_single_choice(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_single_choice(3, selected=2)
    job = await wait_job(manager, await manager.submit(selected_spec(p)))
    assert job["title"] == "Album X"
    assert library_paths() == [
        "Artist A/Album X/01 - Song 1.opus",
        "Artist A/Album X/02 - Song 2.opus",
        "Artist A/Album X/cover.jpg",
    ]
    assert db.query_one("SELECT layout FROM library_albums")["layout"] == "album"


@pytest.mark.parametrize("started_as", ["single", "album"])
async def test_job_keeps_the_choice_it_started_with(
    manager: jobs.JobManager, fake_pool: FakePool, started_as: str
) -> None:
    p = await make_single_choice()
    p.sources[Source.USER] = {"save_as": "single"} if started_as == "single" else {}
    preview.store_preview(p)
    fake_pool.block.add(vid(1))
    fake_pool.started = asyncio.Event()
    job_id = await manager.submit(selected_spec(p))
    await asyncio.wait_for(fake_pool.started.wait(), 5)

    # The other choice, and in the single's case also more tracks, come after the start.
    p.sources[Source.USER] = {} if started_as == "single" else {"save_as": "single"}
    if started_as == "single":
        for t in p.tracks:
            t.selected = True
    preview.store_preview(p)
    fake_pool.block.clear()
    job = await wait_job(manager, job_id)

    assert job["state"] == "done"
    files = {
        "single": ["Artist A/Single/Song 1.opus"],
        "album": ["Artist A/Album X/01 - Song 1.opus", "Artist A/Album X/cover.jpg"],
    }
    assert library_paths() == files[started_as]
    assert db.query_one("SELECT layout FROM library_albums")["layout"] == started_as
    title = tagging.read_tags(library_files()[0])["album"]
    assert title == ("Song 1" if started_as == "single" else "Album X")


async def test_single_choice_survives_a_restart_and_a_retry(fake_pool: FakePool) -> None:
    p = await make_single_choice()
    first = jobs.JobManager()  # never started: behaves like the app before a crash
    job_id = await first.submit(selected_spec(p))
    p.sources[Source.USER] = {}
    preview.store_preview(p)
    fake_pool.fail[vid(1)] = "network"
    second = jobs.JobManager()
    await second.start()
    try:
        assert (await wait_job(second, job_id))["state"] == "error"
        fake_pool.fail.clear()
        await second.retry(job_id)
        assert (await wait_job(second, job_id))["state"] == "done"
    finally:
        await second.stop()
    assert library_paths() == ["Artist A/Single/Song 1.opus"]


@pytest.mark.parametrize("fmt", ["opus", "m4a", "mp3"])
async def test_album_track_copied_to_a_single_leaves_the_album_alone(
    manager: jobs.JobManager, fake_pool: FakePool, fmt: str
) -> None:
    album = await make_preview(2)
    await wait_job(manager, await manager.submit(make_spec(album, fmt, replaygain=True)))
    folder = config.get_config().library / "Artist A" / "Album X"
    before = {f.name: f.read_bytes() for f in folder.iterdir()}
    row = dict(db.query_one("SELECT * FROM library_albums"))
    fake_pool.calls.clear()

    p = await make_single_choice(2)
    job = await wait_job(manager, await manager.submit(selected_spec(p, fmt=fmt)))
    assert job["state"] == "done" and fake_pool.calls == []  # copied from disk
    assert {f.name: f.read_bytes() for f in folder.iterdir()} == before
    assert dict(db.query_one("SELECT * FROM library_albums WHERE layout = 'album'")) == row
    single = folder.parent / "Single" / f"Song 1.{fmt}"
    assert_single_tags(single)
    gains = {k.upper() for k in tagging.read_tags(single)["replaygain"]}
    assert gains and not any("ALBUM" in k for k in gains)

    # Once more: the single is already there.
    again = await wait_job(manager, await manager.submit(selected_spec(p, fmt=fmt)))
    assert [t["state"] for t in again["tracks"]] == ["skipped"]


async def test_single_copied_to_its_album_stays(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_single_choice(2)
    await wait_job(manager, await manager.submit(selected_spec(p)))
    single = library_files()[0]
    before = single.read_bytes()
    fake_pool.calls.clear()
    album = await make_preview(2)
    job = await wait_job(manager, await manager.submit(make_spec(album)))
    assert job["state"] == "done" and fake_pool.calls == [vid(2)]
    assert single.read_bytes() == before
    copied = single.parent.parent / "Album X" / "01 - Song 1.opus"
    assert OggOpus(copied)["album"] == ["Album X"]


async def test_playlist_without_cover_file(manager: jobs.JobManager, fake_pool: FakePool) -> None:
    p = await make_preview(2, layout=LayoutMode.PLAYLIST)
    job = await wait_job(manager, await manager.submit(make_spec(p)))
    assert job["state"] == "done"
    rel = [f.relative_to(config.get_config().library).as_posix() for f in library_files()]
    assert rel == [
        "Playlisty/Moja składanka/01 - Artist A - Song 1.opus",
        "Playlisty/Moja składanka/02 - Artist A - Song 2.opus",
    ]
    assert_clean_library()


async def test_playlist_after_a_language_change(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    from app import i18n, playlists

    (config.get_config().library / "Playlisty").mkdir()
    i18n.use("en")
    p = await make_preview(1, layout=LayoutMode.PLAYLIST)
    assert await playlists.rename_to_language() == []
    job = await wait_job(manager, await manager.submit(make_spec(p)))
    assert job["state"] == "done"
    rel = [f.relative_to(config.get_config().library).as_posix() for f in library_files()]
    assert rel == ["Playlists/Moja składanka/01 - Artist A - Song 1.opus"]
    assert job["folder"] == "Playlists/Moja składanka"


async def test_untitled_chapter_is_not_copied_after_a_language_change(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(1)
    job = await wait_job(manager, await manager.submit(make_spec(p)))
    old = Path(job["tracks"][0]["final_path"])
    track = p.tracks[0]
    track.chapter_index, track.title = 1, "Chapter 1"
    db.execute("UPDATE archive SET chapter_index = 1")
    job_id = "again"
    skipped: list[dict] = []
    manager._set_track = lambda _j, _k, **f: skipped.append(f)  # type: ignore[method-assign]
    manager._log = lambda *_a: None  # type: ignore[method-assign]
    await manager._reuse_archived(job_id, make_spec(p), p, old.parent, [(track, str(old))])
    assert [f["state"] for f in skipped] == ["skipped"]


# ---------------------------------------------------------------- scheduler, logs


async def test_queue_starts_even_when_autostart_was_saved_as_off(fake_pool: FakePool) -> None:
    """The old "queue_autostart" setting is gone; a saved "off" must not hold jobs forever."""
    db.execute("INSERT INTO settings (key, value) VALUES ('queue_autostart', 'false')")
    mgr = jobs.JobManager()
    await mgr.start()
    try:
        job_id = await mgr.submit(make_spec(await make_preview(1)))
        assert (await wait_job(mgr, job_id))["state"] == "done"
        assert "queue_autostart" not in settings.get_settings()
    finally:
        await mgr.stop()


async def test_replaced_folder_characters_are_logged_once(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(3)
    assert p.release is not None
    p.release.album = "Album: X"
    preview.store_preview(p)
    job_id = await manager.submit(make_spec(p))
    await wait_job(manager, job_id)
    lines = [x for x in manager.job_log(job_id).splitlines() if "niedozwolone znaki" in x]
    assert len(lines) == 1
    assert lines[0].endswith("Artist A/Album： X: zamieniono niedozwolone znaki w nazwie folderu")


async def test_log_redacts_and_old_logs_removed(fake_pool: FakePool) -> None:
    logs = config.get_config().logs_dir
    logs.mkdir(parents=True, exist_ok=True)
    old = logs / "old.log"
    old.write_text("x", encoding="utf-8")
    past = time.time() - 31 * 86400
    os.utime(old, (past, past))
    mgr = jobs.JobManager()
    await mgr.start()
    try:
        assert not old.exists()
        p = await make_preview(1)
        job_id = await mgr.submit(make_spec(p))
        await wait_job(mgr, job_id)
        text = mgr.job_log(job_id)
        assert "music.youtube.com/…vid00000001" in text
        assert "watch?v=" not in text
    finally:
        await mgr.stop()


def test_redact() -> None:
    line = (
        "GET https://rr3---sn.googlevideo.com/videoplayback?expire=1&id=abc&sig=SECRET "
        "for https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=1 Cookie: SID=secret"
    )
    out = jobs.redact(line)
    assert "SECRET" not in out and "SID=secret" not in out
    assert "www.youtube.com/…dQw4w9WgXcQ" in out
    assert "rr3---sn.googlevideo.com/…" in out


# ---------------------------------------------------------------- list, cursor, API


async def test_list_search_and_cursor(manager: jobs.JobManager, fake_pool: FakePool) -> None:
    ids = []
    for _ in range(3):
        p = await make_preview(1)
        job_id = await manager.submit(make_spec(p))
        await wait_job(manager, job_id)
        ids.append(job_id)
    page1 = manager.list_jobs(state="done", limit=2)
    assert [j["id"] for j in page1["items"]] == [ids[2], ids[1]]
    page2 = manager.list_jobs(state="done", limit=2, cursor=page1["next_cursor"])
    assert [j["id"] for j in page2["items"]] == [ids[0]]
    assert page2["next_cursor"] is None
    assert len(manager.list_jobs(q="album x")["items"]) == 3
    assert manager.list_jobs(q="nieistnieje")["items"] == []
    assert manager.list_jobs(state="active")["items"] == []


async def test_history_lists_every_finished_job_and_clears_them_for_good(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    def ids() -> list[str]:
        return [j["id"] for j in manager.list_jobs(state="history")["items"]]

    done = await manager.submit(make_spec(await make_preview(1)))
    await wait_job(manager, done)
    fake_pool.fail = {vid(2): "network"}
    partial = await manager.submit(make_spec(await make_preview(2)))
    await wait_job(manager, partial)
    # cleared_at: set by older versions, which had two lists
    db.execute("UPDATE job_meta SET cleared_at = 1 WHERE job_id = ?", (partial,))
    page = manager.list_jobs(state="history")
    assert ids() == [partial, done]
    assert page["failed"] == 1  # a finished album with a failed track counts too

    fake_pool.fail.clear()
    assert await manager.retry_failed() == 1
    assert ids() == [done]
    await wait_job(manager, partial)
    assert ids() == [partial, done]
    assert manager.list_jobs(state="history", limit=1)["failed"] == 0

    for state in ("done", "error", "active"):
        with pytest.raises(jobs.JobError):
            manager.clear(state)
    assert manager.clear("history") == 2
    assert manager.get_job(done) is None
    assert ids() == []
    assert not manager.log_path(partial).exists()
    assert len(db.query("SELECT * FROM archive")) == 2  # archive stays, the albums share a track


async def test_retry_failed_takes_only_failures_since_the_app_started(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    fake_pool.fail = {vid(1): "network", vid(2): "network"}
    old_error = await manager.submit(make_spec(await make_preview(1)))
    await wait_job(manager, old_error)
    fake_pool.fail = {vid(2): "network"}
    old_partial = await manager.submit(make_spec(await make_preview(2)))
    await wait_job(manager, old_partial)
    assert manager.get_job(old_error)["state"] == "error"
    assert manager.get_job(old_partial)["state"] == "done"
    assert manager.list_jobs(state="history")["failed"] == 2

    await manager.stop()
    restarted = jobs.JobManager()
    await restarted.start()
    try:
        page = restarted.list_jobs(state="history")
        assert {j["id"] for j in page["items"]} == {old_error, old_partial}
        assert page["failed"] == 0
        assert await restarted.retry_failed() == 0

        # one by one still works, and failing again makes it a failure of this session
        await restarted.retry(old_partial)
        await wait_job(restarted, old_partial)
        assert restarted.list_jobs(state="history")["failed"] == 1
        assert await restarted.retry_failed() == 1
        await wait_job(restarted, old_partial)
        assert restarted.get_job(old_error)["state"] == "error"
    finally:
        await restarted.stop()


async def test_history_starts_with_the_last_finished_job(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    ids = {}
    for name, hours, state in (
        ("retried", 0, "done"),
        ("old", 25, "done"),
        ("cancelled", 2, "cancelled"),
        ("failed", 900, "error"),
    ):
        ids[name] = await manager.submit(make_spec(await make_preview(1)))
        await wait_job(manager, ids[name])
        db.execute(
            "UPDATE jobs SET state = ?, finished_at = ? WHERE id = ?",
            (state, time.time() - hours * 3600, ids[name]),
        )
    first = manager.list_jobs(state="history", limit=3)
    rest = manager.list_jobs(state="history", limit=3, cursor=first["next_cursor"])
    listed = [j["id"] for j in first["items"] + rest["items"]]
    assert listed == [ids[n] for n in ("retried", "cancelled", "old", "failed")]
    assert rest["next_cursor"] is None


def test_api_job_follows_collision_choice_from_preview(fake_pool: FakePool) -> None:
    """'Nadpisz' chosen in the preview's collision issue wins over the settings' policy."""
    with api_client() as client:
        issue = Issue(
            id="collision", kind="collision", message="", actions=[], resolved="overwrite"
        )
        p = asyncio.run(make_preview(1, issues=[issue]))
        existing = config.get_config().library / "Artist A" / "Album X" / "01 - Song 1.opus"
        existing.parent.mkdir(parents=True)
        existing.write_bytes(b"not mine")
        r = client.post(
            "/api/jobs", json={"preview_id": p.id, "preset_id": "album-opus", "format": "opus"}
        )
        assert r.status_code == 201, r.text
        job_id = r.json()["id"]
        deadline = time.monotonic() + 20
        job = client.get(f"/api/jobs/{job_id}").json()
        while job["state"] not in TERMINAL and time.monotonic() < deadline:
            time.sleep(0.05)
            job = client.get(f"/api/jobs/{job_id}").json()
        assert job["state"] == "done"
        assert job["tracks"][0]["state"] == "done"
        assert existing.read_bytes() != b"not mine"


def test_api_flow(fake_pool: FakePool) -> None:
    with api_client() as client:
        p = asyncio.run(make_preview(2))
        r = client.post(
            "/api/jobs", json={"preview_id": p.id, "preset_id": "album-opus", "format": "opus"}
        )
        assert r.status_code == 201, r.text
        job_id = r.json()["id"]
        deadline = time.monotonic() + 20
        job = client.get(f"/api/jobs/{job_id}").json()
        while job["state"] not in TERMINAL and time.monotonic() < deadline:
            time.sleep(0.05)
            job = client.get(f"/api/jobs/{job_id}").json()
        assert job["state"] == "done"
        assert set(job) == {
            "id",
            "preview_id",
            "state",
            "title",
            "artist",
            "cover_thumb",
            "format",
            "target_root",
            "folder",
            "created_at",
            "started_at",
            "finished_at",
            "error",
            "needs_review",
            "review_reasons",
            "progress",
            "tracks",
            "album_id",
        }
        assert job["title"] == "Album X" and job["artist"] == "Artist A"
        album = db.query_one("SELECT id FROM library_albums")
        assert job["album_id"] == album["id"]

        listed = client.get("/api/jobs", params={"state": "done", "q": "artist"}).json()
        assert [j["id"] for j in listed["items"]] == [job_id]
        log = client.get(f"/api/jobs/{job_id}/log")
        assert log.status_code == 200
        assert log.headers["content-type"].startswith("text/plain")
        assert "Gotowe" in log.text

        assert client.get("/api/queue").json()["brake"] is None
        assert client.post("/api/queue/resume").status_code == 200
        assert client.post(f"/api/jobs/{job_id}/retry").status_code == 409
        assert client.post(f"/api/jobs/{job_id}/cancel").status_code == 409
        assert client.post("/api/jobs/retry-failed").json() == {"count": 0}
        assert client.get("/api/jobs/nope").status_code == 404
        assert client.get("/api/jobs", params={"state": "weird"}).status_code == 400
        assert client.delete("/api/jobs", params={"state": "active"}).status_code == 400
        assert client.delete("/api/jobs", params={"state": "done"}).status_code == 400
        assert client.delete("/api/jobs", params={"state": "history"}).json() == {"deleted": 1}

        bad = client.post("/api/jobs", json={"preview_id": "missing"})
        assert bad.status_code == 404
        assert bad.json()["detail"]["code"] == "preview_not_found"
        bad = client.post("/api/jobs", json={"preview_id": p.id, "target_root": "/etc"})
        assert bad.status_code == 400
        assert bad.json()["detail"]["code"] == "bad_options"
        bad = client.post("/api/jobs", json={"preview_id": p.id, "format": "flac"})
        assert bad.status_code == 422


def test_history_migration_on_a_database_that_never_ran_003(app_env, tmp_path: Path) -> None:
    """Databases from before per-number tracking count 003 as applied, without its table."""
    db.set_db_path(tmp_path / "legacy.sqlite3")
    with db.tx() as conn:
        for number, path in db.migration_files():
            if number in (1, 2, 4, 5):
                for statement in db._split_sql(path.read_text(encoding="utf-8")):
                    conn.execute(statement)
        conn.execute("PRAGMA user_version = 5")
    try:
        db.init()
        assert db.query("SELECT cleared_at FROM job_meta") == []
    finally:
        db.set_db_path(None)


# ---------------------------------------------------------------- music folder not chosen


async def test_nothing_is_downloaded_before_the_music_folder_is_chosen(
    manager: jobs.JobManager,
) -> None:
    p = await make_preview(1)
    chosen = config.get_config().library
    config.config_dir().joinpath("config.toml").write_text("", encoding="utf-8")
    config.reset_config_cache()
    with pytest.raises(jobs.JobError) as refused:
        await manager.submit(make_spec(p))
    assert refused.value.code == "no_music_folder"
    assert db.query("SELECT id FROM jobs") == []

    config.save_library(chosen)
    job = await wait_job(manager, await manager.submit(make_spec(p)))
    assert job["state"] == "done"


# ---------------------------------------------------------------- album loudness over older files


def album_folder() -> Path:
    return config.get_config().library / "Artist A" / "Album X"


def sine_at(path: Path, volume_db: int) -> Path:
    """3 s sine at the given level in the format of the suffix (conftest's one is at -20 dB)."""
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i"]
    args += ["sine=frequency=1000:sample_rate=48000:duration=3", "-af", f"volume={volume_db}dB"]
    subprocess.run([*args, str(path)], check=True, timeout=60)
    return path


@pytest.fixture
def louder(tmp_path: Path, fake_pool: FakePool) -> Callable[[str], None]:
    """Call it to make the next downloads much louder than the earlier ones."""

    def switch(fmt: str) -> None:
        fake_pool.sine[fmt] = sine_at(tmp_path / f"loud.{fmt}", -6)

    return switch


async def save_tracks(
    manager: jobs.JobManager, p: Preview, numbers: list[int], fmt: str = "opus", **kw: Any
) -> dict:
    values = {"replaygain": True, "selected_keys": [vid(n) for n in numbers], **kw}
    return await wait_job(manager, await manager.submit(make_spec(p, fmt, **values)))


def gains(path: Path) -> dict[str, str]:
    return tagging.read_tags(path)["replaygain"]


def album_gains(path: Path) -> dict[str, str]:
    return {k: v for k, v in gains(path).items() if "_ALBUM_" in k}


def expected_album_gains(files: list[Path], fmt: str) -> dict[str, str]:
    album = replaygain.measure_album(list(files))
    values = replaygain.tag_values(Format(fmt), album, album)
    return {k: str(v) for k, v in values.items() if "_ALBUM_" in k}


def audio_md5(path: Path) -> str:
    args = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-i", str(path), "-map", "0:a"]
    out = subprocess.run(
        [*args, "-c", "copy", "-f", "md5", "-"], check=True, capture_output=True, timeout=60
    )
    return out.stdout.decode()


def all_but_gain(path: Path) -> tuple:
    tags = tagging.read_tags(path)
    del tags["replaygain"]
    return tags, library._embedded_cover(path), audio_md5(path)


@pytest.mark.parametrize("fmt", ["opus", "m4a", "mp3"])
async def test_missing_tracks_give_the_whole_album_one_gain(
    manager: jobs.JobManager, louder: Callable[[str], None], fmt: str
) -> None:
    p = await make_preview(3)
    await save_tracks(manager, p, [1], fmt)
    older = album_folder() / f"01 - Song 1.{fmt}"
    # A track gain of its own, to see that it is kept and not measured again.
    track_key = "R128_TRACK_GAIN" if fmt == "opus" else "REPLAYGAIN_TRACK_GAIN"
    tagging.write_replaygain(older, {track_key: "-77"})
    before, rest = gains(older), all_but_gain(older)

    louder(fmt)
    job = await save_tracks(manager, p, [2, 3], fmt)

    assert job["state"] == "done" and not job["needs_review"]
    files = sorted(album_folder().glob(f"*.{fmt}"))
    assert len(files) == 3
    expected = expected_album_gains(files, fmt)
    assert [album_gains(f) for f in files] == [expected] * 3
    after = gains(older)
    assert after != before
    assert {k: v for k, v in after.items() if "_TRACK_" in k} == {
        k: v for k, v in before.items() if "_TRACK_" in k
    }
    assert rest[1] and all_but_gain(older) == rest
    assert_clean_library()


async def test_older_file_without_track_gain_gets_it(
    manager: jobs.JobManager, louder: Callable[[str], None]
) -> None:
    p = await make_preview(2)
    await save_tracks(manager, p, [1], replaygain=False)
    older = album_folder() / "01 - Song 1.opus"
    assert gains(older) == {}
    louder("opus")
    await save_tracks(manager, p, [2])
    own = replaygain.tag_values(Format.OPUS, replaygain.measure_track(older), None)
    files = sorted(album_folder().glob("*.opus"))
    assert gains(older) == {
        "R128_TRACK_GAIN": str(own["R128_TRACK_GAIN"]),
        **expected_album_gains(files, "opus"),
    }


async def test_retried_track_gives_the_whole_album_one_gain(
    manager: jobs.JobManager, fake_pool: FakePool, louder: Callable[[str], None]
) -> None:
    p = await make_preview(2)
    fake_pool.fail[vid(2)] = "network"
    job_id = await manager.submit(make_spec(p, replaygain=True))
    await wait_job(manager, job_id)
    fake_pool.fail.clear()
    louder("opus")
    await manager.retry(job_id)
    await wait_job(manager, job_id)
    files = sorted(album_folder().glob("*.opus"))
    assert len(files) == 2
    assert [album_gains(f) for f in files] == [expected_album_gains(files, "opus")] * 2


async def test_older_file_with_the_right_gain_is_not_written(
    manager: jobs.JobManager, fake_pool: FakePool
) -> None:
    p = await make_preview(2)
    await save_tracks(manager, p, [1])
    older = album_folder() / "01 - Song 1.opus"
    before = (older.read_bytes(), older.stat().st_mtime_ns)
    await save_tracks(manager, p, [2])  # the same sine: the album gain stays
    assert (older.read_bytes(), older.stat().st_mtime_ns) == before
    assert album_gains(older) == album_gains(album_folder() / "02 - Song 2.opus")


async def test_only_files_of_the_same_album_and_format_get_its_gain(
    manager: jobs.JobManager, fake_pool: FakePool, louder: Callable[[str], None]
) -> None:
    p = await make_preview(2)
    folder = album_folder()
    folder.mkdir(parents=True)
    same = tagging.basic_tags_for(p.tracks[0], p.release, LayoutMode.ALBUM)
    others = {
        "other album.opus": dataclasses.replace(same, album="Album Y"),
        "other artist.opus": dataclasses.replace(same, album_artist="Artist B"),
        "no album.opus": dataclasses.replace(same, album=""),
        "other format.mp3": same,
        ".hidden.opus": same,
    }
    for name, tags in others.items():
        shutil.copy2(fake_pool.sine[name.rsplit(".", 1)[1]], folder / name)
        tagging.write_tags(folder / name, tags, None)
    before = {name: (folder / name).read_bytes() for name in others}
    # Another spelling, which the Library also takes for this album.
    mine = folder / "mine.opus"
    shutil.copy2(fake_pool.sine["opus"], mine)
    tagging.write_tags(mine, dataclasses.replace(same, album="ALBUM X!"), None)

    louder("opus")
    job = await save_tracks(manager, p, [2])
    assert job["state"] == "done" and not job["needs_review"]
    assert {name: (folder / name).read_bytes() for name in others} == before
    files = [mine, folder / "02 - Song 2.opus"]
    assert [album_gains(f) for f in files] == [expected_album_gains(files, "opus")] * 2


@pytest.mark.parametrize("case", ["replaygain off", "playlist"])
async def test_older_files_stay_when_there_is_no_album_gain(
    manager: jobs.JobManager, louder: Callable[[str], None], case: str
) -> None:
    layout = LayoutMode.PLAYLIST if case == "playlist" else LayoutMode.ALBUM
    p = await make_preview(2, layout=layout)
    await save_tracks(manager, p, [1])
    older = next(f for f in library_files() if f.suffix == ".opus")
    before = older.read_bytes()
    louder("opus")
    await save_tracks(manager, p, [2], replaygain=case == "playlist")
    assert len([f for f in library_files() if f.suffix == ".opus"]) == 2
    assert older.read_bytes() == before


@pytest.mark.parametrize("case", ["cancelled", "not placed"])
async def test_older_files_stay_when_nothing_is_placed(
    manager: jobs.JobManager,
    louder: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    p = await make_preview(2)
    await save_tracks(manager, p, [1])
    before = {f: f.read_bytes() for f in library_files()}
    louder("opus")
    if case == "cancelled":
        apply = replaygain.apply

        def apply_then_cancel(*args: Any, **kw: Any) -> None:
            apply(*args, **kw)
            [job_id] = manager._running
            manager._interrupts[job_id] = jobs._CANCEL

        monkeypatch.setattr(replaygain, "apply", apply_then_cancel)
    else:

        def no_space(*_args: Any, **_kw: Any) -> Path:
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(paths, "atomic_move", no_space)
    job = await save_tracks(manager, p, [2])
    assert job["state"] == ("cancelled" if case == "cancelled" else "error")
    assert {f: f.read_bytes() for f in library_files()} == before


@pytest.mark.parametrize("case", ["unreadable", "unmeasurable", "unwritable"])
async def test_bad_older_file_needs_review_and_the_rest_gets_the_gain(
    manager: jobs.JobManager,
    louder: Callable[[str], None],
    monkeypatch: pytest.MonkeyPatch,
    case: str,
) -> None:
    p = await make_preview(3)
    await save_tracks(manager, p, [1, 2])
    bad, good = album_folder() / "01 - Song 1.opus", album_folder() / "02 - Song 2.opus"
    if case == "unreadable":
        bad.write_bytes(b"broken")
    elif case == "unmeasurable":
        measure_one = replaygain._measure_one

        def measure(path: str | Path) -> replaygain.Measurement:
            if Path(path) == bad:
                raise replaygain.MeasurementError("ffmpeg")
            return measure_one(path)

        monkeypatch.setattr(replaygain, "_measure_one", measure)
    else:
        write = tagging.write_replaygain

        def write_replaygain(path: str | Path, values: dict) -> None:
            if Path(path) == bad:
                raise PermissionError(13, "Permission denied")
            write(path, values)

        monkeypatch.setattr(tagging, "write_replaygain", write_replaygain)
    before = bad.read_bytes()

    louder("opus")
    job = await save_tracks(manager, p, [3])
    reason = "Nie udało się zmierzyć głośności (ReplayGain)."
    assert job["state"] == "done" and job["review_reasons"] == [reason]
    row = db.query_one("SELECT needs_review, review_reasons FROM library_albums")
    assert row["needs_review"] == 1 and db.loads(row["review_reasons"]) == [reason]
    assert any(
        bad.name in line and "ReplayGain" in line
        for line in manager.job_log(job["id"]).splitlines()
    )
    assert bad.read_bytes() == before
    files = [good, album_folder() / "03 - Song 3.opus"]
    measured = [bad, *files] if case == "unwritable" else files
    assert [album_gains(f) for f in files] == [expected_album_gains(measured, "opus")] * 2


async def test_overwritten_file_is_not_an_older_one(
    manager: jobs.JobManager, louder: Callable[[str], None]
) -> None:
    p = await make_preview(1)
    await save_tracks(manager, p, [1])
    db.execute("DELETE FROM archive")
    louder("opus")
    job = await save_tracks(manager, p, [1], collision_policy="overwrite")
    assert job["state"] == "done" and not job["needs_review"]
    [file] = album_folder().glob("*.opus")
    assert album_gains(file) == expected_album_gains([file], "opus")


async def test_two_jobs_saving_to_one_album_agree_on_the_gain(
    manager: jobs.JobManager, fake_pool: FakePool, tmp_path: Path
) -> None:
    settings.update_settings({"parallel_albums": 2})
    p = await make_preview(3)
    await save_tracks(manager, p, [1])
    fake_pool.block = {vid(2), vid(3)}
    specs = [make_spec(p, replaygain=True, selected_keys=[vid(n)]) for n in (2, 3)]
    ids = [await manager.submit(spec) for spec in specs]
    while len(fake_pool.calls) < 3:
        await asyncio.sleep(0.01)
    fake_pool.sine["opus"] = sine_at(tmp_path / "loud.opus", -6)
    fake_pool.block.clear()
    for job_id in ids:
        assert (await wait_job(manager, job_id))["state"] == "done"
    files = sorted(album_folder().glob("*.opus"))
    assert len(files) == 3
    assert [album_gains(f) for f in files] == [expected_album_gains(files, "opus")] * 3
