"""Cover cache, thumbnails, square crop and the /api/covers endpoints (no network)."""

from __future__ import annotations

import asyncio
import io
import os
import stat
import time
from pathlib import Path

import pytest
from PIL import Image

from app import config, covers, db, fetch
from app.models import Source

URL = "https://i.ytimg.com/vi/abc/maxresdefault.jpg"


def _wide_image(fmt: str = "PNG", size: tuple[int, int] = (1280, 720)) -> bytes:
    """16:9 image: red left fifth, green centre, blue right fifth."""
    width, height = size
    img = Image.new("RGB", size, (0, 200, 0))
    img.paste((255, 0, 0), (0, 0, width // 5, height))
    img.paste((0, 0, 255), (width - width // 5, 0, width, height))
    out = io.BytesIO()
    img.save(out, format=fmt)
    return out.getvalue()


class FakeBytes:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.calls: list[str] = []

    async def get_bytes(self, url: str, *, kind="cover", max_bytes=0) -> bytes:
        self.calls.append(url)
        return self.data


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch, database: config.Config) -> FakeBytes:
    fake = FakeBytes(_wide_image())
    monkeypatch.setattr(fetch, "get_bytes", fake.get_bytes)
    return fake


def test_register_remote_makes_square_webp_thumbnail(fake: FakeBytes) -> None:
    cand = asyncio.run(covers.register_remote(URL, Source.YOUTUBE))
    assert (cand.width, cand.height) == (1280, 720)
    assert cand.source is Source.YOUTUBE
    assert cand.thumb_url == f"/api/covers/{cand.id}/thumb"
    assert cand.full_url == f"/api/covers/{cand.id}/full"

    thumb = asyncio.run(covers.thumb_image(cand.id))
    with Image.open(thumb) as img:
        assert img.format == "WEBP"
        assert img.size == (covers.THUMB_PX, covers.THUMB_PX)
        assert img.convert("RGB").getpixel((150, 150))[1] > 150  # centre kept (green)
    full = asyncio.run(covers.full_image(cand.id))
    with Image.open(full) as img:
        assert img.format == "JPEG"  # PNG source stored as JPEG
        assert img.size == (1280, 720)
    assert full.is_relative_to(config.get_config().cache_dir / "covers")

    again = asyncio.run(covers.register_remote(URL, Source.YTMUSIC))
    assert again.id == cand.id
    assert again.source is Source.YTMUSIC
    assert fake.calls == [URL]  # second registration served from the cover cache
    assert covers.get_candidate(cand.id) == again


def test_full_image_downloads_again_when_file_missing(fake: FakeBytes) -> None:
    cand = asyncio.run(covers.register_remote(URL, Source.DEEZER))
    path = asyncio.run(covers.full_image(cand.id))
    path.unlink()
    assert asyncio.run(covers.full_image(cand.id)).is_file()
    assert fake.calls == [URL, URL]


def test_register_bytes_keeps_jpeg_and_has_stable_id(fake: FakeBytes) -> None:
    data = fetch.verify_uploaded_image(_wide_image("PNG", (800, 800)))
    first = asyncio.run(covers.register_bytes(data, Source.USER))
    second = asyncio.run(covers.register_bytes(data, Source.USER))
    assert first.id == second.id
    assert (first.width, first.height) == (800, 800)
    assert asyncio.run(covers.full_image(first.id)).read_bytes() == data
    assert fake.calls == []


def test_register_rejects_non_image(fake: FakeBytes) -> None:
    fake.data = b"<html>not an image</html>"
    with pytest.raises(fetch.FetchError):
        asyncio.run(covers.register_remote(URL, Source.YOUTUBE))


def test_unknown_id(database: config.Config) -> None:
    assert covers.get_candidate("0" * 32) is None
    assert covers.get_candidate("../etc/passwd") is None
    with pytest.raises(KeyError):
        asyncio.run(covers.full_image("0" * 32))


def test_square_jpeg_crops_16_9_to_centre(database: config.Config) -> None:
    work = config.get_config().data_dir / "work"
    work.mkdir()
    src = work / "wide.png"
    src.write_bytes(_wide_image())
    dst = work / "out" / "cover.jpg"
    covers.square_jpeg(src, dst, max_px=500)
    with Image.open(dst) as img:
        assert img.format == "JPEG"
        assert img.size == (500, 500)
        rgb = img.convert("RGB")
        for x in (5, 250, 494):  # crop is 280..1000 of 1280: red and blue fifths cut off
            r, g, b = rgb.getpixel((x, 250))
            assert g > 150 and r < 60 and b < 60

    covers.square_jpeg(src, dst)  # smaller than max_px: no upscaling
    with Image.open(dst) as img:
        assert img.size == (720, 720)


def test_square_jpeg_gets_default_permissions(database: config.Config) -> None:
    src = database.library / "wide.png"
    src.write_bytes(_wide_image())
    dst = database.library / "A" / "Album" / "cover.jpg"
    old = os.umask(0o022)
    try:
        covers.square_jpeg(src, dst)
    finally:
        os.umask(old)
    assert stat.S_IMODE(dst.stat().st_mode) == 0o644


def test_square_jpeg_rejects_paths_outside_allowed(tmp_path: Path, database) -> None:
    src = tmp_path / "wide.png"
    src.write_bytes(_wide_image())
    with pytest.raises(Exception, match="dozwolon"):
        covers.square_jpeg(src, tmp_path / "x.jpg")


def test_endpoints(fake: FakeBytes) -> None:
    from fastapi.testclient import TestClient

    from app.main import app

    cand = asyncio.run(covers.register_remote(URL, Source.YOUTUBE))
    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        r = client.get(cand.thumb_url)
        assert r.status_code == 200
        assert r.headers["content-type"] == "image/webp"
        assert "max-age" in r.headers["cache-control"]
        assert Image.open(io.BytesIO(r.content)).size == (300, 300)

        r = client.get(cand.full_url)
        assert r.status_code == 200
        assert r.headers["content-type"] == "image/jpeg"
        assert Image.open(io.BytesIO(r.content)).size == (1280, 720)

        for bad in ("0" * 32, "nothex", "..%2F..%2Fdlad.sqlite3"):
            assert client.get(f"/api/covers/{bad}/thumb").status_code == 404
            assert client.get(f"/api/covers/{bad}/full").status_code == 404


# --------------------------------------------------------------------------- expiry

OLD = 200 * 86400.0  # well past covers.COVER_MAX_AGE_DAYS


def _register(n: int) -> str:
    data = fetch.verify_uploaded_image(_wide_image("PNG", (64 + n, 64 + n)))
    return asyncio.run(covers.register_bytes(data, Source.USER)).id


def _age(cover_id: str, seconds: float = OLD) -> None:
    """Pretend the cover was registered and last used `seconds` ago."""
    when = time.time() - seconds
    db.execute("UPDATE covers SET created_at = ? WHERE id = ?", (when, cover_id))
    row = db.query_one("SELECT full_path, thumb_path FROM covers WHERE id = ?", (cover_id,))
    for rel in (row["full_path"], row["thumb_path"]):
        os.utime(covers.covers_dir() / rel, (when, when))


def _gone(cover_id: str) -> bool:
    files = list(covers.covers_dir().glob(f"*/{cover_id}*"))
    return covers.get_candidate(cover_id) is None and not files


def _add_job(job_id: str, preview_data: str, state: str, preview_age: float = OLD) -> None:
    when = time.time() - preview_age
    db.execute(
        "INSERT INTO previews (id, url, data, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
        (f"p-{job_id}", "https://x", preview_data, when, when),
    )
    db.execute(
        "INSERT INTO jobs (id, preview_id, spec, state, created_at) VALUES (?, ?, '{}', ?, ?)",
        (job_id, f"p-{job_id}", state, when),
    )


def test_purge_removes_old_unreferenced_and_keeps_fresh(database: config.Config) -> None:
    old, fresh = _register(1), _register(2)
    _age(old)
    assert covers.purge_unused() == 1
    assert _gone(old)
    assert covers.get_candidate(fresh) is not None
    assert asyncio.run(covers.thumb_image(fresh)).is_file()


def test_purge_keeps_cover_shown_in_library(database: config.Config) -> None:
    cover_id = _register(1)
    _age(cover_id)
    db.execute(
        "INSERT INTO library_albums (id, folder_path, layout, origin) VALUES (1, 'A', 'album', 'scan')"
    )
    db.execute(
        "INSERT INTO library_covers (album_id, source_path, source_size, source_mtime, cover_id)"
        " VALUES (1, '/a/cover.jpg', 1, 1.0, ?)",
        (cover_id,),
    )
    assert covers.purge_unused() == 0
    assert covers.get_candidate(cover_id) is not None


def test_purge_keeps_covers_of_active_jobs_and_recent_previews(database: config.Config) -> None:
    queued, done, recent, history = (_register(n) for n in range(4))
    for cover_id in (queued, done, recent, history):
        _age(cover_id)
    _add_job("j1", f'{{"chosen_cover": "{queued}"}}', "queued")
    _add_job("j2", f'{{"chosen_cover": "{done}"}}', "done")
    _add_job("j3", f'{{"covers": [{{"id": "{recent}"}}]}}', "done", preview_age=3600)
    _add_job("j4", "{}", "done")
    db.execute(
        "INSERT INTO job_meta (job_id, cover_thumb) VALUES ('j4', ?)",
        (covers.thumb_url(history),),
    )
    assert covers.purge_unused() == 1
    assert _gone(done)
    for kept in (queued, recent, history):
        assert covers.get_candidate(kept) is not None


def test_serving_a_cover_counts_as_use(database: config.Config) -> None:
    cover_id = _register(1)
    _age(cover_id)
    asyncio.run(covers.thumb_image(cover_id))
    assert covers.purge_unused() == 0
    assert covers.get_candidate(cover_id) is not None


def test_registering_again_counts_as_use(database: config.Config) -> None:
    cover_id = _register(1)
    _age(cover_id)
    assert _register(1) == cover_id
    assert covers.purge_unused() == 0


def test_purge_removes_old_orphan_files(database: config.Config) -> None:
    sub = covers.covers_dir() / "ab"
    sub.mkdir(parents=True, exist_ok=True)
    orphan = sub / ("ab" + "0" * 30 + ".jpg")
    tmp_left = sub / ".tmp-xyz"
    fresh_tmp = sub / ".tmp-new"
    for path in (orphan, tmp_left, fresh_tmp):
        path.write_bytes(b"x")
    when = time.time() - OLD
    os.utime(orphan, (when, when))
    os.utime(tmp_left, (when, when))
    covers.purge_unused()
    assert not orphan.exists()
    assert not tmp_left.exists()
    assert fresh_tmp.exists()


def test_purge_without_cache_folder(database: config.Config) -> None:
    assert covers.purge_unused() == 0


def test_maintenance_purges_on_start(database: config.Config) -> None:
    cover_id = _register(1)
    _age(cover_id)

    async def run() -> None:
        await covers.start_maintenance()
        for _ in range(100):
            if covers.get_candidate(cover_id) is None:
                break
            await asyncio.sleep(0.01)
        await covers.stop_maintenance()

    asyncio.run(run())
    assert _gone(cover_id)
