"""Covers from several sources (T18). No network: fetch.get_json and register_remote are fakes."""

from __future__ import annotations

import asyncio
import hashlib
import io
import json
from pathlib import Path
from typing import Any

import pytest
from PIL import Image

from app import cover_sources, covers, fetch, settings
from app import preview as pv
from app.metadata import itunes
from app.models import CoverCandidate, Source
from tests.api_client import api_client
from tests.test_preview import MBID, World, settled, world  # noqa: F401 -- fixture

FIX = Path(__file__).resolve().parent / "fixtures"
ORDER = ["coverartarchive", "itunes", "deezer", "youtube"]
CAA_JSON = {
    "images": [
        {
            "front": False,
            "image": "http://coverartarchive.org/release/x/back.jpg",
            "thumbnails": {"1200": "http://coverartarchive.org/release/x/back-1200.jpg"},
        },
        {
            "front": True,
            "image": "http://coverartarchive.org/release/x/1.png",
            "thumbnails": {"1200": "http://coverartarchive.org/release/x/1-1200.jpg"},
        },
    ]
}


def cand(source: Source, size: int, height: int | None = None, name: str = "") -> CoverCandidate:
    cid = hashlib.sha256(f"{source}{size}{name}".encode()).hexdigest()[:32]
    return CoverCandidate(
        cid, source, size, height or size, f"/api/covers/{cid}/thumb", f"/api/covers/{cid}/full"
    )


def load(area: str, name: str) -> Any:
    return json.loads((FIX / area / f"{name}.json").read_text("utf-8"))


# --------------------------------------------------------------------------- default choice


def test_default_choice_follows_source_order_and_600_px() -> None:
    yt = cand(Source.YTMUSIC, 1200)
    dz = cand(Source.DEEZER, 1000)
    it = cand(Source.ITUNES, 3000)
    caa_small = cand(Source.COVERARTARCHIVE, 500)
    all_ = [yt, dz, it, caa_small]
    assert cover_sources.default_choice(all_, ORDER) == it.id  # CAA is below 600 px
    assert cover_sources.default_choice(all_, ["deezer", "itunes"]) == dz.id
    assert cover_sources.default_choice(all_, ["youtube", "deezer"]) == yt.id
    assert cover_sources.default_choice([], ORDER) is None


def test_default_choice_without_big_cover_takes_the_largest() -> None:
    small = [cand(Source.ITUNES, 300), cand(Source.YOUTUBE, 1280, 480), cand(Source.DEEZER, 500)]
    assert cover_sources.default_choice(small, ORDER) == small[2].id


def test_video_thumbnail_counts_by_its_shorter_side_and_square_wins() -> None:
    wide = cand(Source.YOUTUBE, 1280, 720)
    square = cand(Source.YTMUSIC, 700)
    assert cover_sources.default_choice([wide, square], ORDER) == square.id
    assert cover_sources.sort_candidates([wide, square], ORDER) == [square, wide]


def test_source_order_comes_from_settings(database: Any) -> None:
    assert cover_sources.source_order() == ORDER
    settings.update_settings({"cover_sources_order": ["deezer", "youtube"]})
    assert cover_sources.source_order() == ["deezer", "youtube"]


# --------------------------------------------------------------------------- search


class FakeNet:
    """fetch.get_json and covers.register_remote without network."""

    def __init__(self) -> None:
        self.json_calls: list[tuple[str, dict | None]] = []
        self.registered: list[str] = []
        self.answers: dict[str, Any] = {
            itunes.SEARCH_URL: load("itunes", "search_ok_computer"),
            "https://api.deezer.com/search/album": load("deezer", "search_ok_computer"),
            cover_sources.CAA_URL.format(mbid=MBID): CAA_JSON,
        }
        self.broken: set[str] = set()

    async def get_json(self, url: str, *, params: Any = None, kind: str = "", headers: Any = None):
        self.json_calls.append((url, params))
        answer = self.answers.get(url)
        if answer is None:
            raise fetch.FetchError("404", status=404)
        return answer

    async def register_remote(self, url: str, source: Source) -> CoverCandidate:
        self.registered.append(url)
        if url in self.broken:
            raise fetch.FetchError("Plik jest za duży.")
        return cand(source, 1400, name=url)

    def calls_to(self, host: str) -> int:
        return sum(1 for url, _ in self.json_calls if host in url)


@pytest.fixture
def net(monkeypatch: pytest.MonkeyPatch, database: Any) -> FakeNet:
    fake = FakeNet()
    monkeypatch.setattr(fetch, "get_json", fake.get_json)
    monkeypatch.setattr(covers, "register_remote", fake.register_remote)
    return fake


async def test_itunes_budget_is_one_request_and_largest_size(net: FakeNet) -> None:
    found = await cover_sources.search("Radiohead", "OK Computer", sources=["itunes"])
    assert net.calls_to("itunes.apple.com") == 1
    assert [c.source for c in found] == [Source.ITUNES]
    assert net.registered == [
        "https://is1-ssl.mzstatic.com/image/thumb/Music116/v4/07/60/ba/"
        "0760ba0f-148c-b18f-d0ff-169ee96f3af5/634904078164.png/9999x9999bb.jpg"
    ]
    _url, params = net.json_calls[0]
    assert params == {"term": "Radiohead OK Computer", "media": "music", "entity": "album",
                      "limit": itunes.SEARCH_LIMIT}  # fmt: skip


async def test_without_mb_release_id_no_cover_art_archive(net: FakeNet) -> None:
    found = await cover_sources.search("Radiohead", "OK Computer")
    assert net.calls_to("coverartarchive.org") == 0
    assert {c.source for c in found} == {Source.ITUNES, Source.DEEZER}
    assert [c.source for c in found] == [Source.ITUNES, Source.DEEZER]  # source order


async def test_cover_art_archive_front_image_with_1200_fallback(net: FakeNet) -> None:
    net.broken.add("https://coverartarchive.org/release/x/1.png")
    found = await cover_sources.search(
        "Radiohead", "OK Computer", mb_release_id=MBID, sources=["coverartarchive"]
    )
    assert net.calls_to("coverartarchive.org") == 1
    assert [c.source for c in found] == [Source.COVERARTARCHIVE]
    assert net.registered == [
        "https://coverartarchive.org/release/x/1.png",
        "https://coverartarchive.org/release/x/1-1200.jpg",
    ]


async def test_cover_art_archive_404_and_failing_source_are_skipped(net: FakeNet) -> None:
    other = "66666666-7777-8888-9999-000000000000"
    net.answers.pop(itunes.SEARCH_URL)  # iTunes answers 404 -> FetchError
    found = await cover_sources.search("Radiohead", "OK Computer", mb_release_id=other)
    assert [c.source for c in found] == [Source.DEEZER]


async def test_bad_mbid_never_reaches_the_network(net: FakeNet) -> None:
    await cover_sources.search("A", "B", mb_release_id="../../x", sources=["coverartarchive"])
    assert net.json_calls == []


def test_foreign_hosts_in_source_answers_are_ignored() -> None:
    assert itunes.artwork_url("https://evil.example/x/100x100bb.jpg") is None
    assert itunes.artwork_url("http://is1-ssl.mzstatic.com/x/100x100bb.jpg") is None
    bad = {"images": [{"front": True, "image": "http://127.0.0.1/a.jpg", "thumbnails": {}}]}
    assert cover_sources.parse_caa(bad) == []
    deezer_bad = {
        "data": [{"title": "B", "artist": {"name": "A"}, "cover_xl": "http://10.0.0.1/x"}]
    }
    assert cover_sources.parse_deezer(deezer_bad, "A", "B") == []


def test_itunes_matching_skips_other_albums_and_tributes() -> None:
    data = load("itunes", "search_ok_computer")
    assert len(itunes.parse_results(data, "Radiohead", "OK Computer")) == 1
    assert itunes.parse_results(load("itunes", "search_empty"), "x", "y") == []
    assert itunes.parse_results({"results": "nonsense"}, "x", "y") == []


# --------------------------------------------------------------------------- preview hook


async def test_preview_adds_covers_after_musicbrainz_and_reevaluates_low_res(
    world: World,  # noqa: F811 -- fixture
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    world.cover_sizes = {"ytmusic": 500, "deezer": 500}
    calls: list[tuple[str, str, str | None, tuple]] = []
    gate = asyncio.Event()

    async def search(artist: str, album: str, *, mb_release_id=None, order=None, sources=()):
        calls.append((artist, album, mb_release_id, tuple(sources)))
        await gate.wait()
        return [cand(Source.COVERARTARCHIVE, 1200)]

    monkeypatch.setattr(cover_sources, "search", search)
    pid = await pv.create_preview("https://music.youtube.com/browse/MPREb_yXhSI4FCUo6")
    for _ in range(200):  # MusicBrainz done, cover search still running
        p = pv.get_preview(pid)
        if calls and p is not None and p.source_status.get(Source.MUSICBRAINZ) == "ok":
            break
        await asyncio.sleep(0.01)
    p = pv.get_preview(pid)
    assert p is not None
    assert not p.auto_ready
    assert all(i.kind != "cover_low_res" for i in p.issues)  # waits for the search
    gate.set()
    p = await pv.wait_settled(pid, 5)
    assert p is not None
    assert calls == [(calls[0][0], calls[0][1], MBID, ("coverartarchive", "itunes"))]
    assert p.chosen_cover == cand(Source.COVERARTARCHIVE, 1200).id
    assert all(i.kind != "cover_low_res" for i in p.issues)
    assert p.auto_ready


async def test_preview_without_big_cover_gets_low_res_issue(world: World) -> None:  # noqa: F811
    world.cover_sizes = {"ytmusic": 500, "deezer": 400}
    p = await settled()
    assert [i.kind for i in p.issues] == ["cover_low_res"]


# --------------------------------------------------------------------------- API


def png(size: tuple[int, int] = (700, 700)) -> bytes:
    out = io.BytesIO()
    Image.new("RGB", size, (10, 20, 30)).save(out, format="PNG")
    return out.getvalue()


def test_upload_is_verified_and_registered_as_user(database: Any) -> None:
    with api_client() as client:
        r = client.post("/api/covers/upload", files={"file": ("a.png", png(), "image/png")})
        assert r.status_code == 200, r.text
        cover = r.json()["cover"]
        assert cover["source"] == "user" and cover["width"] == 700
        assert cover["thumb_url"].startswith("/api/covers/")
        bad = client.post("/api/covers/upload", files={"file": ("a.png", b"<svg/>", "image/png")})
        assert bad.status_code == 400 and bad.json()["detail"]["code"] == "bad_image"
        missing = client.post(
            "/api/covers/upload",
            files={"file": ("a.png", png(), "image/png")},
            data={"preview_id": "nope"},
        )
        assert missing.status_code == 404


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/a.jpg",
        "http://[::1]/a.jpg",
        "http://169.254.169.254/latest",
        "http://[::ffff:10.0.0.1]/a.jpg",
        "file:///etc/passwd",
        "ftp://example.com/a.jpg",
    ],
)
def test_from_url_rejects_unsafe_addresses(database: Any, url: str) -> None:
    with api_client() as client:
        r = client.post("/api/covers/from-url", json={"url": url})
    assert r.status_code == 400
    assert r.json()["detail"]["code"] == "bad_image"


def test_from_url_needs_csrf(database: Any) -> None:
    with api_client() as client:
        client.headers.pop("X-CSRF-Token")
        r = client.post("/api/covers/from-url", json={"url": "https://example.com/a.jpg"})
    assert r.status_code == 403


def test_search_endpoint_returns_covers_and_default(net: FakeNet) -> None:
    with api_client() as client:
        r = client.post("/api/covers/search", json={"artist": "Radiohead", "album": "OK Computer"})
        assert r.status_code == 200, r.text
        body = r.json()
        assert [c["source"] for c in body["covers"]] == ["itunes", "deezer"]
        assert body["default"] == body["covers"][0]["id"]
        assert client.post("/api/covers/search", json={}).status_code == 400
        assert client.post("/api/covers/search", json={"artist": 5}).status_code == 400
