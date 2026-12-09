"""CLI download (T13) with a fake pool and a stubbed YouTube Music album."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from app import cli, config, events, jobs, pool
from app.metadata import ytmusic
from app.models import AudioOrigin, ReleaseMeta, TrackMeta
from tests.test_jobs import FakePool

ALBUM_URL = "https://music.youtube.com/browse/MPREb_abcdefghijk"


@pytest.fixture
def fake(sine_files: dict[str, Path], database: config.Config) -> Iterator[FakePool]:
    fake_pool = FakePool(sine_files)
    pool.set_pool(fake_pool)  # type: ignore[arg-type]
    events.set_bus(events.EventBus())
    yield fake_pool
    pool.set_pool(None)
    events.set_bus(None)
    jobs.set_manager(None)


def _release() -> ReleaseMeta:
    tracks = [
        TrackMeta(
            key=f"cli{i:08d}",
            video_id=f"cli{i:08d}",
            chapter_index=None,
            title=f"Utwór {i}",
            artist="Kult",
            duration_s=3.0,
            track_number=i,
            disc_number=None,
            origin=AudioOrigin.OFFICIAL,
        )
        for i in (1, 2)
    ]
    return ReleaseMeta(
        album="Spokojnie",
        album_artist="Kult",
        release_year=1988,
        total_tracks=2,
        total_discs=1,
        compilation=False,
        mb_release_id=None,
        mb_release_group_id=None,
        tracks=tracks,
    )


async def _album(_link: object) -> ReleaseMeta:
    return _release()


def test_cli_downloads_album(
    fake: FakePool, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(ytmusic, "album", _album)
    code = cli.main(["download", ALBUM_URL, "--format", "m4a"])
    out = capsys.readouterr().out
    assert code == 0, out
    folder = config.get_config().library / "Kult" / "Spokojnie"
    assert sorted(p.name for p in folder.iterdir()) == ["01 - Utwór 1.m4a", "02 - Utwór 2.m4a"]
    assert "gotowe" in out
    assert fake.calls == ["cli00000001", "cli00000002"]


def test_cli_failed_album_exit_code(fake: FakePool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(ytmusic, "album", _album)
    fake.fail = {"cli00000001": "geo", "cli00000002": "geo"}
    assert cli.main(["download", ALBUM_URL]) == 1


def test_cli_rejects_video_link(fake: FakePool, capsys: pytest.CaptureFixture[str]) -> None:
    assert cli.main(["download", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"]) == 2
    assert "interfejs" in capsys.readouterr().err
