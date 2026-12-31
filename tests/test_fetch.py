"""Tests for app/fetch.py: rate limits, cache, SSRF protection, image checks (no network)."""

from __future__ import annotations

import asyncio
import io
from collections.abc import AsyncIterator, Callable, Iterator

import httpx
import pytest
from PIL import Image

from app import config, db, fetch, settings

PUBLIC_IP = "93.184.215.14"
PUBLIC_IP_2 = "93.184.215.15"


class FakeClock:
    def __init__(self, start: float = 1_000_000.0) -> None:
        self.now = start
        self.sleeps: list[float] = []

    def time(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += max(0.0, seconds)
        await asyncio.sleep(0)


class FakeResolver:
    """Returns the next answer from a list per host (last one repeats); counts calls."""

    def __init__(self, answers: dict[str, list[list[str]]]) -> None:
        self.answers = answers
        self.calls: list[str] = []

    async def __call__(self, host: str, port: int) -> list[str]:
        self.calls.append(host)
        seq = self.answers.get(host)
        if not seq:
            raise OSError("no such host")
        return seq.pop(0) if len(seq) > 1 else seq[0]


def jpeg_bytes(size: tuple[int, int] = (8, 6), mode: str = "RGB", fmt: str = "JPEG") -> bytes:
    out = io.BytesIO()
    Image.new(mode, size, (10, 20, 30) if mode == "RGB" else (10, 20, 30, 128)).save(
        out, format=fmt
    )
    return out.getvalue()


@pytest.fixture(autouse=True)
def _reset_hooks() -> Iterator[None]:
    yield
    fetch.set_clock(None)
    fetch.set_resolver(None)
    fetch.set_transport(None)


@pytest.fixture
def clock() -> FakeClock:
    c = FakeClock()
    fetch.set_clock(c)
    return c


def use_handler(handler: Callable[[httpx.Request], httpx.Response]) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def wrapped(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return handler(request)

    fetch.set_transport(httpx.MockTransport(wrapped))
    return seen


# --------------------------------------------------------------------------- user agent


def test_user_agent_plain_and_musicbrainz(database, app_env: config.Config) -> None:
    assert fetch.user_agent() == f"dlad/{config.APP_VERSION}"
    assert fetch.user_agent(musicbrainz=True) == f"dlad/{config.APP_VERSION}"
    cfg = app_env.config_file
    cfg.write_text(cfg.read_text() + 'mb_contact = "me@example.com"\n', encoding="utf-8")
    config.reset_config_cache()
    assert fetch.user_agent(musicbrainz=True) == f"dlad/{config.APP_VERSION} ( me@example.com )"
    settings.update_settings({"mb_contact": "new@example.com"})
    assert fetch.user_agent(musicbrainz=True) == f"dlad/{config.APP_VERSION} ( new@example.com )"
    assert fetch.user_agent() == f"dlad/{config.APP_VERSION}"
    settings.update_settings({"mb_contact": ""})
    assert fetch.user_agent(musicbrainz=True) == f"dlad/{config.APP_VERSION}"


async def test_musicbrainz_request_uses_contact_user_agent(database, clock) -> None:
    seen = use_handler(lambda r: httpx.Response(200, json={"ok": True}))
    await fetch.get_json("https://musicbrainz.org/ws/2/release", params={"query": "x"})
    await fetch.get_json("https://api.deezer.com/album/1")
    assert seen[0].headers["user-agent"].startswith("dlad/")
    assert seen[0].url.params["query"] == "x"
    assert seen[1].headers["user-agent"] == fetch.user_agent()
    await fetch.aclose()


# --------------------------------------------------------------------------- rate limits


async def test_musicbrainz_one_request_per_second_queued(database, clock) -> None:
    times: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        times.append(clock.now)
        return httpx.Response(200, json={"n": request.url.params["n"]})

    use_handler(handler)
    results = await asyncio.gather(
        *(
            fetch.get_json("https://musicbrainz.org/ws/2/release", params={"n": i}, kind="none")
            for i in range(4)
        )
    )
    assert [r["n"] for r in results] == ["0", "1", "2", "3"]
    assert [t - times[0] for t in times] == [0.0, 1.0, 2.0, 3.0]
    await fetch.aclose()


async def test_deezer_burst_then_wait(database, clock) -> None:
    times: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        times.append(clock.now)
        return httpx.Response(200, json={})

    use_handler(handler)
    await asyncio.gather(
        *(
            fetch.get_json("https://api.deezer.com/search", params={"q": i}, kind="none")
            for i in range(51)
        )
    )
    start = times[0]
    assert all(t == start for t in times[:50])
    assert times[50] == start + 5.0
    await fetch.aclose()


async def test_hosts_have_separate_limits(database, clock) -> None:
    use_handler(lambda r: httpx.Response(200, json={}))
    await fetch.get_json("https://musicbrainz.org/ws/2/a", kind="none")
    await fetch.get_json("https://itunes.apple.com/search", kind="none")
    await fetch.get_json("https://coverartarchive.org/release/x", kind="none")
    assert clock.sleeps == []
    await fetch.get_json("https://musicbrainz.org/ws/2/b", kind="none")
    assert clock.sleeps == [1.0]
    await fetch.aclose()


async def test_retry_on_503_with_retry_after(database, clock) -> None:
    replies = iter(
        [httpx.Response(503, headers={"Retry-After": "2"}), httpx.Response(200, json={"a": 1})]
    )
    use_handler(lambda r: next(replies))
    assert await fetch.get_json("https://musicbrainz.org/ws/2/x", kind="none") == {"a": 1}
    assert 2.0 in clock.sleeps
    await fetch.aclose()


async def test_http_error_raises_fetch_error(database, clock) -> None:
    use_handler(lambda r: httpx.Response(404))
    with pytest.raises(fetch.FetchError) as err:
        await fetch.get_json("https://api.deezer.com/album/0")
    assert err.value.status == 404
    await fetch.aclose()


# --------------------------------------------------------------------------- cache


async def test_json_cache_and_expiry(database, clock) -> None:
    counter = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        counter["n"] += 1
        return httpx.Response(200, json={"n": counter["n"]})

    use_handler(handler)
    url = "https://api.deezer.com/search/album"
    first = await fetch.get_json(url, params={"q": "a", "limit": 5}, kind="search")
    again = await fetch.get_json(url, params={"limit": 5, "q": "a"}, kind="search")
    assert first == again == {"n": 1}
    other = await fetch.get_json(url, params={"q": "b"}, kind="search")
    assert other == {"n": 2}
    clock.now += fetch.CACHE_TTL_S["search"] + 1
    assert await fetch.get_json(url, params={"q": "a", "limit": 5}, kind="search") == {"n": 3}
    await fetch.aclose()


async def test_metadata_ttl_30_days(database, clock) -> None:
    counter = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        counter["n"] += 1
        return httpx.Response(200, json=counter["n"])

    use_handler(handler)
    url = "https://musicbrainz.org/ws/2/release/abc"
    assert await fetch.get_json(url) == 1
    clock.now += 29 * 86400
    assert await fetch.get_json(url) == 1
    clock.now += 2 * 86400
    assert await fetch.get_json(url) == 2
    await fetch.aclose()


async def test_kind_none_is_not_cached(database, clock) -> None:
    seen = use_handler(lambda r: httpx.Response(200, json=1))
    await fetch.get_json("https://api.deezer.com/a", kind="none")
    await fetch.get_json("https://api.deezer.com/a", kind="none")
    assert len(seen) == 2
    assert db.query("SELECT * FROM http_cache") == []
    await fetch.aclose()


async def test_bytes_cached_as_file_and_purged(database, clock) -> None:
    image = jpeg_bytes()
    seen = use_handler(lambda r: httpx.Response(200, content=image))
    url = "https://e-cdns-images.dzcdn.net/images/cover/x/1000x1000.jpg"
    assert await fetch.get_bytes(url) == image
    assert await fetch.get_bytes(url) == image
    assert len(seen) == 1
    row = db.query_one("SELECT body, file, kind FROM http_cache")
    assert row is not None and row["body"] is None and row["kind"] == "cover"
    path = database.cache_dir / "http" / row["file"]
    assert path.read_bytes() == image

    clock.now += fetch.CACHE_TTL_S["cover"] + 1
    assert fetch.purge_expired() == 1
    assert not path.exists()
    assert await fetch.get_bytes(url) == image
    assert len(seen) == 2
    await fetch.aclose()


async def test_get_bytes_size_limit_counted_while_reading(database, clock) -> None:
    async def body() -> AsyncIterator[bytes]:
        for _ in range(5):
            yield b"x" * 100

    use_handler(lambda r: httpx.Response(200, content=body()))
    with pytest.raises(fetch.FetchError):
        await fetch.get_bytes("https://i.ytimg.com/vi/x/maxres.jpg", max_bytes=300)
    await fetch.aclose()


async def test_works_without_cache_table(app_env, clock) -> None:
    use_handler(lambda r: httpx.Response(200, json={"a": 1}))
    assert await fetch.get_json("https://api.deezer.com/a") == {"a": 1}
    await fetch.aclose()


# --------------------------------------------------------------------------- SSRF


@pytest.mark.parametrize(
    "addr",
    [
        "10.0.0.1",
        "172.16.5.4",
        "192.168.1.1",
        "127.0.0.1",
        "169.254.169.254",
        "100.64.0.1",  # CGNAT
        "100.127.255.254",
        "0.0.0.0",
        "224.0.0.1",
        "233.252.0.1",
        "240.0.0.1",
        "255.255.255.255",
        "10.88.0.1",  # podman network
        "::1",
        "::",
        "fe80::1",
        "fc00::1",
        "fd12:3456::1",
        "fec0::1",
        "ff02::1",
        "::ffff:127.0.0.1",  # IPv4 written as IPv6
        "::ffff:8.8.8.8",
        "64:ff9b::a00:1",  # NAT64
        "2002:a00:1::1",  # 6to4
        "2001:db8::1",  # documentation
        "not-an-ip",
    ],
)
def test_non_public_addresses_rejected(addr: str) -> None:
    assert not fetch.is_public_ip(addr)


@pytest.mark.parametrize("addr", ["8.8.8.8", PUBLIC_IP, "2606:4700:4700::1111"])
def test_public_addresses_accepted(addr: str) -> None:
    assert fetch.is_public_ip(addr)


@pytest.mark.parametrize(
    "answer",
    [["192.168.0.10"], ["fd00::5"], ["::ffff:10.0.0.1"], ["100.64.1.1"], [PUBLIC_IP, "10.0.0.1"]],
)
async def test_untrusted_rejects_private_resolution(answer: list[str]) -> None:
    fetch.set_resolver(FakeResolver({"img.example": [answer]}))
    seen = use_handler(lambda r: httpx.Response(200, content=jpeg_bytes()))
    with pytest.raises(fetch.FetchError) as err:
        await fetch.fetch_untrusted_image("https://img.example/a.jpg")
    assert "lokaln" in err.value.message_pl
    assert seen == []


@pytest.mark.parametrize(
    "url",
    [
        "ftp://img.example/a.jpg",
        "file:///etc/passwd",
        "http://127.0.0.1/a.jpg",
        "http://[::1]/a.jpg",
        "http://[::ffff:7f00:1]/a.jpg",
        "https://user:pw@img.example/a.jpg",
    ],
)
async def test_untrusted_rejects_bad_urls(url: str) -> None:
    fetch.set_resolver(FakeResolver({"img.example": [[PUBLIC_IP]]}))
    seen = use_handler(lambda r: httpx.Response(200, content=jpeg_bytes()))
    with pytest.raises(fetch.FetchError):
        await fetch.fetch_untrusted_image(url)
    assert seen == []


async def test_untrusted_connects_to_checked_ip_with_sni_and_host() -> None:
    fetch.set_resolver(FakeResolver({"img.example": [[PUBLIC_IP]]}))
    seen = use_handler(lambda r: httpx.Response(200, content=jpeg_bytes(fmt="PNG")))
    data = await fetch.fetch_untrusted_image("https://img.example:8443/a.png?x=1")
    assert data[:3] == b"\xff\xd8\xff"  # re-encoded as JPEG
    request = seen[0]
    assert request.url.host == PUBLIC_IP
    assert request.url.port == 8443
    assert request.url.params["x"] == "1"
    assert request.headers["host"] == "img.example:8443"
    assert request.extensions["sni_hostname"] == "img.example"


async def test_untrusted_rebinding_uses_first_resolution() -> None:
    resolver = FakeResolver({"img.example": [[PUBLIC_IP], ["127.0.0.1"]]})
    fetch.set_resolver(resolver)
    seen = use_handler(lambda r: httpx.Response(200, content=jpeg_bytes()))
    await fetch.fetch_untrusted_image("http://img.example/a.jpg")
    assert resolver.calls == ["img.example"]  # resolved exactly once
    assert seen[0].url.host == PUBLIC_IP
    assert seen[0].headers["host"] == "img.example"


async def test_untrusted_redirect_to_private_rejected() -> None:
    fetch.set_resolver(
        FakeResolver({"img.example": [[PUBLIC_IP]], "internal.example": [["10.1.2.3"]]})
    )

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://internal.example/secret"})

    seen = use_handler(handler)
    with pytest.raises(fetch.FetchError):
        await fetch.fetch_untrusted_image("https://img.example/a.jpg")
    assert len(seen) == 1


async def test_untrusted_redirect_to_ip_literal_rejected() -> None:
    fetch.set_resolver(FakeResolver({"img.example": [[PUBLIC_IP]]}))
    seen = use_handler(
        lambda r: httpx.Response(302, headers={"Location": "http://169.254.169.254/latest"})
    )
    with pytest.raises(fetch.FetchError):
        await fetch.fetch_untrusted_image("https://img.example/a.jpg")
    assert len(seen) == 1


async def test_untrusted_follows_public_redirects_and_rechecks() -> None:
    resolver = FakeResolver({"img.example": [[PUBLIC_IP]], "cdn.example": [[PUBLIC_IP_2]]})
    fetch.set_resolver(resolver)

    def handler(request: httpx.Request) -> httpx.Response:
        if request.headers["host"] == "img.example":
            return httpx.Response(301, headers={"Location": "https://cdn.example/b.jpg"})
        return httpx.Response(200, content=jpeg_bytes())

    seen = use_handler(handler)
    await fetch.fetch_untrusted_image("https://img.example/a.jpg")
    assert resolver.calls == ["img.example", "cdn.example"]
    assert seen[1].url.host == PUBLIC_IP_2
    assert seen[1].extensions["sni_hostname"] == "cdn.example"


async def test_untrusted_too_many_redirects() -> None:
    fetch.set_resolver(FakeResolver({"img.example": [[PUBLIC_IP]]}))
    seen = use_handler(lambda r: httpx.Response(302, headers={"Location": "/again"}))
    with pytest.raises(fetch.FetchError):
        await fetch.fetch_untrusted_image("https://img.example/a.jpg")
    assert len(seen) == fetch.MAX_REDIRECTS + 1


async def test_untrusted_size_limit_without_content_length(monkeypatch) -> None:
    monkeypatch.setattr(fetch, "MAX_IMAGE_BYTES", 1000)
    fetch.set_resolver(FakeResolver({"img.example": [[PUBLIC_IP]]}))

    async def body() -> AsyncIterator[bytes]:
        for _ in range(20):
            yield b"\xff" * 100

    def handler(request: httpx.Request) -> httpx.Response:
        response = httpx.Response(200, content=body())
        assert "content-length" not in response.headers
        return response

    use_handler(handler)
    with pytest.raises(fetch.FetchError) as err:
        await fetch.fetch_untrusted_image("https://img.example/a.jpg")
    assert "za duży" in err.value.message_pl


async def test_untrusted_not_an_image() -> None:
    fetch.set_resolver(FakeResolver({"img.example": [[PUBLIC_IP]]}))
    use_handler(lambda r: httpx.Response(200, content=b"<html>hello</html>"))
    with pytest.raises(fetch.FetchError) as err:
        await fetch.fetch_untrusted_image("https://img.example/a.jpg")
    assert err.value.message_pl == "Plik nie jest obrazem."


async def test_untrusted_overall_timeout(monkeypatch) -> None:
    monkeypatch.setattr(fetch, "UNTRUSTED_TIMEOUT_S", 0.05)
    fetch.set_resolver(FakeResolver({"img.example": [[PUBLIC_IP]]}))

    async def slow() -> AsyncIterator[bytes]:
        yield b"\xff\xd8"
        await asyncio.sleep(5)
        yield b"x"

    use_handler(lambda r: httpx.Response(200, content=slow()))
    with pytest.raises(fetch.FetchError) as err:
        await fetch.fetch_untrusted_image("https://img.example/a.jpg")
    assert "za długo" in err.value.message_pl


async def test_untrusted_unknown_host() -> None:
    fetch.set_resolver(FakeResolver({}))
    use_handler(lambda r: httpx.Response(200))
    with pytest.raises(fetch.FetchError):
        await fetch.fetch_untrusted_image("https://nope.example/a.jpg")


# --------------------------------------------------------------------------- uploaded images


def test_verify_reencodes_png_with_alpha_as_jpeg() -> None:
    out = fetch.verify_uploaded_image(jpeg_bytes(mode="RGBA", fmt="PNG"))
    with Image.open(io.BytesIO(out)) as img:
        assert img.format == "JPEG"
        assert img.mode == "RGB"
        assert img.size == (8, 6)


def test_verify_rejects_too_many_pixels(monkeypatch) -> None:
    monkeypatch.setattr(fetch, "MAX_IMAGE_PIXELS", 40)
    with pytest.raises(fetch.FetchError) as err:
        fetch.verify_uploaded_image(jpeg_bytes(size=(8, 6)))
    assert "pikseli" in err.value.message_pl


def test_verify_rejects_too_big_file(monkeypatch) -> None:
    monkeypatch.setattr(fetch, "MAX_IMAGE_BYTES", 10)
    with pytest.raises(fetch.FetchError):
        fetch.verify_uploaded_image(jpeg_bytes())


@pytest.mark.parametrize("data", [b"", b"GIF89a broken", b"%PDF-1.4", jpeg_bytes()[:40]])
def test_verify_rejects_non_images(data: bytes) -> None:
    with pytest.raises(fetch.FetchError):
        fetch.verify_uploaded_image(data)
