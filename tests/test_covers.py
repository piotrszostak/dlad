"""Cover cache, thumbnails, square crop and the /api/covers endpoints (no network)."""

from __future__ import annotations

import asyncio
import io
from pathlib import Path

import pytest
from PIL import Image

from app import config, covers, fetch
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
