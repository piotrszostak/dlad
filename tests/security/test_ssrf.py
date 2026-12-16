"""T26: SSRF protection of app/fetch.py (cover from URL) and of the cover source URLs."""

from __future__ import annotations

import io
from urllib.parse import urlsplit

import httpx
import pytest
from PIL import Image

from app import cover_sources, fetch


def _png() -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (8, 8), "red").save(buf, "PNG")
    return buf.getvalue()


class Recorder:
    """MockTransport handler that records every request and answers from a table."""

    def __init__(self, routes: dict[str, httpx.Response] | None = None) -> None:
        self.routes = routes or {}
        self.seen: list[str] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(f"{request.url.host}|{request.headers.get('host')}")
        name = request.headers.get("host", "")
        return self.routes.get(name, httpx.Response(200, content=_png()))


def _resolver(table: dict[str, list[str]]):
    async def resolve(host: str, port: int) -> list[str]:
        return table[host]

    return resolve


@pytest.fixture
def public_dns(monkeypatch: pytest.MonkeyPatch):
    fetch.set_resolver(_resolver({"img.example": ["93.184.216.34"]}))
    yield
    fetch.set_resolver(None)


# --------------------------------------------------------------------------- verified protections


@pytest.mark.parametrize(
    "url",
    [
        "file:///etc/passwd",
        "ftp://img.example/a.png",
        "gopher://img.example/",
        "data:image/png;base64,AAAA",
        "javascript:alert(1)",
        "http://user:pass@img.example/a.png",
        "http://127.0.0.1/a.png",
        "http://[::1]/a.png",
        "http://[::ffff:127.0.0.1]/a.png",
        "http://[::ffff:7f00:1]/a.png",
        "http://[64:ff9b::7f00:1]/a.png",
        "http://[2002:7f00:1::]/a.png",
        "http://169.254.169.254/latest/meta-data/",
        "http://100.100.100.200/",
        "http://10.1.2.3:8080/",
        "http://0.0.0.0/",
        "http://2130706433/",
        "http://0x7f.1/",
        "http://0177.0.0.1/",
        "http://127.1/",
        "http://localhost/",
        "http://[fe80::1%25eth0]/",
        "http://[fd00:ec2::254]/",
    ],
)
async def test_private_and_exotic_urls_never_reach_the_transport(url: str) -> None:
    # Real system resolver on purpose: numeric spellings (2130706433, 0x7f.1, 127.1) are
    # resolved by getaddrinfo without any network traffic.
    rec = Recorder()
    fetch.set_transport(httpx.MockTransport(rec))
    with pytest.raises(fetch.FetchError):
        await fetch.fetch_untrusted_image(url)
    assert rec.seen == []


async def test_redirect_chain_is_checked_hop_by_hop(public_dns) -> None:
    rec = Recorder(
        {
            "img.example": httpx.Response(
                302, headers={"location": "//169.254.169.254/latest/meta-data/"}
            )
        }
    )
    fetch.set_transport(httpx.MockTransport(rec))
    with pytest.raises(fetch.FetchError):
        await fetch.fetch_untrusted_image("http://img.example/a.png")
    assert rec.seen == ["93.184.216.34|img.example"]  # the private hop was never requested


@pytest.mark.parametrize(
    "location", ["file:///etc/passwd", "ftp://img.example/x", "http://[::1]:8765/api/settings"]
)
async def test_redirect_to_other_scheme_or_loopback_rejected(public_dns, location: str) -> None:
    rec = Recorder({"img.example": httpx.Response(301, headers={"location": location})})
    fetch.set_transport(httpx.MockTransport(rec))
    with pytest.raises(fetch.FetchError):
        await fetch.fetch_untrusted_image("https://img.example/a.png")
    assert len(rec.seen) == 1


async def test_dns_answer_with_one_private_address_is_refused() -> None:
    fetch.set_resolver(_resolver({"mixed.example": ["93.184.216.34", "127.0.0.1"]}))
    rec = Recorder()
    fetch.set_transport(httpx.MockTransport(rec))
    try:
        with pytest.raises(fetch.FetchError):
            await fetch.fetch_untrusted_image("http://mixed.example/a.png")
    finally:
        fetch.set_resolver(None)
    assert rec.seen == []


async def test_environment_proxies_are_not_used(public_dns, monkeypatch) -> None:
    """trust_env=False: HTTP(S)_PROXY must not redirect the checked connection."""
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:3128")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:3128")
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:3128")
    rec = Recorder()
    fetch.set_transport(httpx.MockTransport(rec))
    await fetch.fetch_untrusted_image("http://img.example/a.png")
    assert rec.seen == ["93.184.216.34|img.example"]


@pytest.mark.parametrize(
    "url",
    [
        "https://evil.example\\@dzcdn.net/x.jpg",
        "https://evil.example#@dzcdn.net/x.jpg",
        "https://evil.example?@deezer.com/x.jpg",
        "https://dzcdn.net.evil.example/x.jpg",
        "https://evildzcdn.net/x.jpg",
        "ftp://cdns-images.dzcdn.net/x.jpg",
        "javascript://cdns-images.dzcdn.net/x.jpg",
    ],
)
def test_cover_source_host_filter_has_no_parser_differential(url: str) -> None:
    """`_https_on` (urlsplit) and httpx must agree on the host, else the filter is bypassed."""
    out = cover_sources._https_on(url, cover_sources.DEEZER_HOSTS)
    if out is not None:
        host = httpx.URL(out).host
        assert host == "dzcdn.net" or host.endswith((".dzcdn.net", ".deezer.com"))
        assert urlsplit(out).hostname == host


# --------------------------------------------------------------------------- findings


@pytest.mark.xfail(
    strict=True,
    reason="S-04: trusted fetch (get_bytes/get_json) follows redirects without an IP check",
)
async def test_trusted_fetch_does_not_follow_redirect_to_private_address() -> None:
    """A whitelisted host (open redirect) can point the app at 127.0.0.1 / the LAN."""
    seen: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        if request.url.host == "coverartarchive.org":
            return httpx.Response(302, headers={"location": "http://127.0.0.1:9/internal"})
        return httpx.Response(200, content=_png())

    fetch.set_transport(httpx.MockTransport(handler))
    with pytest.raises(fetch.FetchError):
        await fetch.get_bytes("https://coverartarchive.org/release/x/front", kind="none")
    assert not any("127.0.0.1" in s for s in seen)
