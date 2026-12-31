"""Network access: limits per host, cache, User-Agent, SSRF protection (T02).

Every network request goes through this module (CLAUDE.md rule 4).

Pieces that tests replace: the clock (`set_clock`), the DNS resolver
(`set_resolver`) and the httpx transport (`set_transport`).
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import hashlib
import io
import ipaddress
import json
import logging
import os
import socket
import sqlite3
import tempfile
import time
import warnings
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal, Protocol

import httpx
from PIL import Image

from app import db, settings
from app.config import APP_NAME, APP_VERSION, get_config
from app.i18n import tr

CacheKind = Literal["metadata", "cover", "search", "none"]
CACHE_TTL_S: dict[str, float] = {
    "metadata": 30 * 86400,
    "cover": 90 * 86400,
    "search": 1 * 86400,
}
MAX_IMAGE_BYTES = 20 * 1024 * 1024
UNTRUSTED_TIMEOUT_S = 15.0
MAX_REDIRECTS = 3
MAX_IMAGE_PIXELS = 50_000_000

TRUSTED_TIMEOUT_S = 20.0
MAX_RETRIES = 2
MAX_RETRY_WAIT_S = 10.0
JPEG_QUALITY = 92
ALLOWED_IMAGE_FORMATS = ("JPEG", "PNG", "WEBP", "GIF", "BMP")
_REDIRECT_CODES = frozenset({301, 302, 303, 307, 308})

log = logging.getLogger(__name__)


class FetchError(Exception):
    """Network/validation error. `message_pl` is for the UI; `status` is the HTTP status if any."""

    def __init__(self, message_pl: str, *, status: int | None = None, detail: str | None = None):
        super().__init__(message_pl)
        self.message_pl = message_pl
        self.status = status
        self.detail = detail


# --------------------------------------------------------------------------- clock, DNS, transport


class Clock(Protocol):
    def time(self) -> float: ...

    async def sleep(self, seconds: float) -> None: ...


class SystemClock:
    def time(self) -> float:
        return time.time()

    async def sleep(self, seconds: float) -> None:
        await asyncio.sleep(max(0.0, seconds))


Resolver = Callable[[str, int], Awaitable[list[str]]]


async def system_resolve(host: str, port: int) -> list[str]:
    """All addresses of `host` from the system resolver (order preserved, no duplicates)."""
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    found: list[str] = []
    for info in infos:
        addr = str(info[4][0])
        if addr not in found:
            found.append(addr)
    return found


_clock: Clock = SystemClock()
_resolver: Resolver = system_resolve
_transport: httpx.AsyncBaseTransport | None = None


def set_clock(clock: Clock | None) -> None:
    """For tests: replace the clock used by rate limits and cache expiry (None = system)."""
    global _clock
    _clock = clock or SystemClock()
    _reset_state()


def set_resolver(resolver: Resolver | None) -> None:
    """For tests: replace the DNS resolver used by `fetch_untrusted_image` (None = system)."""
    global _resolver
    _resolver = resolver or system_resolve


def set_transport(transport: httpx.AsyncBaseTransport | None) -> None:
    """For tests: route every request through `transport` (e.g. httpx.MockTransport)."""
    global _transport
    _transport = transport
    _reset_state()


# --------------------------------------------------------------------------- rate limits


class RateLimiter:
    """At most `max_calls` per `period` seconds; callers wait in FIFO order instead of failing."""

    def __init__(self, max_calls: int, period: float) -> None:
        self.max_calls = max_calls
        self.period = period
        self._calls: collections.deque[float] = collections.deque()
        self._lock = asyncio.Lock()

    async def acquire(self) -> None:
        async with self._lock:
            while True:
                now = _clock.time()
                while self._calls and now - self._calls[0] >= self.period:
                    self._calls.popleft()
                if len(self._calls) < self.max_calls:
                    self._calls.append(now)
                    return
                await _clock.sleep(self._calls[0] + self.period - now)


# (host suffix, max calls, period in seconds). The first matching suffix wins.
RATE_LIMITS: tuple[tuple[str, int, float], ...] = (
    ("musicbrainz.org", 1, 1.0),  # 1/s for the whole app (MusicBrainz API rules)
    ("itunes.apple.com", 20, 60.0),  # ~20/min
    ("deezer.com", 50, 5.0),  # 50 per 5 s
    ("coverartarchive.org", 10, 1.0),
    ("archive.org", 10, 1.0),  # Cover Art Archive redirects here
    ("pypi.org", 10, 1.0),
)
DEFAULT_RATE_LIMIT = (10, 1.0)


def _limit_group(host: str) -> tuple[str, int, float]:
    host = host.lower().rstrip(".")
    for suffix, calls, period in RATE_LIMITS:
        if host == suffix or host.endswith("." + suffix):
            return suffix, calls, period
    return host, *DEFAULT_RATE_LIMIT


@dataclass
class _State:
    """Per event loop: asyncio objects cannot be shared between loops."""

    loop: asyncio.AbstractEventLoop
    client: httpx.AsyncClient | None = None
    limiters: dict[str, RateLimiter] = field(default_factory=dict)


_state: _State | None = None


def _get_state() -> _State:
    global _state
    loop = asyncio.get_running_loop()
    if _state is None or _state.loop is not loop:
        _state = _State(loop=loop)
    return _state


def _reset_state() -> None:
    global _state
    _state = None


def _limiter(host: str) -> RateLimiter:
    state = _get_state()
    group, calls, period = _limit_group(host)
    limiter = state.limiters.get(group)
    if limiter is None:
        limiter = state.limiters[group] = RateLimiter(calls, period)
    return limiter


def _client() -> httpx.AsyncClient:
    state = _get_state()
    if state.client is None:
        state.client = httpx.AsyncClient(
            transport=_transport,
            timeout=TRUSTED_TIMEOUT_S,
            follow_redirects=False,  # redirects are followed by hand (_get_trusted)
            headers={"User-Agent": user_agent()},
        )
    return state.client


def user_agent(*, musicbrainz: bool = False) -> str:
    """`dlad/<version>`; for MusicBrainz `dlad/<version> ( <contact> )` (contact optional)."""
    base = f"{APP_NAME}/{APP_VERSION}"
    if not musicbrainz:
        return base
    contact = settings.get_settings()["mb_contact"]
    return f"{base} ( {contact} )" if contact else base


def _is_musicbrainz(host: str) -> bool:
    host = host.lower().rstrip(".")
    return host == "musicbrainz.org" or host.endswith(".musicbrainz.org")


# --------------------------------------------------------------------------- cache


def cache_key(method: str, url: str, params: dict[str, Any] | None = None) -> str:
    """sha256 of method + URL + params (sorted, so order does not matter)."""
    canon = json.dumps(
        [method.upper(), url, sorted((str(k), str(v)) for k, v in (params or {}).items())],
        ensure_ascii=False,
        separators=(",", ":"),
    )
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def _cache_files_dir() -> Path:
    return get_config().cache_dir / "http"


def _cache_get(key: str) -> sqlite3.Row | None:
    try:
        row = db.query_one("SELECT body, file, expires_at FROM http_cache WHERE key = ?", (key,))
    except sqlite3.Error as exc:
        log.warning("HTTP cache read failed: %s", exc)
        return None
    if row is None or row["expires_at"] <= _clock.time():
        return None
    return row


def _cache_put(
    key: str, kind: str, url: str, *, body: str | None = None, file: str | None = None
) -> None:
    now = _clock.time()
    try:
        db.execute(
            "INSERT OR REPLACE INTO http_cache (key, kind, url, body, file, fetched_at, expires_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (key, kind, url, body, file, now, now + CACHE_TTL_S[kind]),
        )
    except sqlite3.Error as exc:
        log.warning("HTTP cache write failed: %s", exc)


def cache_get_json(key: str) -> Any | None:
    """Cached JSON value for `key` (from cache_key) or None when missing/expired.

    Public cache API for clients with their own HTTP stack (ytmusicapi).
    """
    row = _cache_get(key)
    if row is None or row["body"] is None:
        return None
    return json.loads(row["body"])


def cache_put_json(key: str, kind: CacheKind, label: str, value: Any) -> None:
    """Store a JSON-serializable value under `key` with the TTL of `kind`."""
    if kind == "none":
        return
    body = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    _cache_put(key, kind, label, body=body)


def _write_cache_file(key: str, data: bytes) -> str:
    """Write `data` atomically under the cache folder (inside the data dir); returns rel name."""
    rel = f"{key[:2]}/{key}"
    target = _cache_files_dir() / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=target.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.replace(tmp, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return rel


def _read_cache_file(rel: str) -> bytes | None:
    base = _cache_files_dir().resolve()
    path = (base / rel).resolve()
    if base not in path.parents:
        return None
    try:
        return path.read_bytes()
    except OSError:
        return None


def purge_expired() -> int:
    """Delete expired cache entries and their files. Returns the number of removed entries."""
    now = _clock.time()
    rows = db.query("SELECT key, file FROM http_cache WHERE expires_at <= ?", (now,))
    base = _cache_files_dir().resolve()
    for row in rows:
        if row["file"]:
            path = (base / row["file"]).resolve()
            if base in path.parents:
                with contextlib.suppress(OSError):
                    path.unlink()
    db.execute("DELETE FROM http_cache WHERE expires_at <= ?", (now,))
    return len(rows)


# --------------------------------------------------------------------------- trusted requests


def _host_of(url: str) -> str:
    try:
        parsed = httpx.URL(url)
    except httpx.InvalidURL as exc:
        raise FetchError(tr("Nieprawidłowy adres."), detail=str(exc)) from exc
    if parsed.scheme not in ("http", "https") or not parsed.host:
        raise FetchError(tr("Dozwolone są tylko adresy http i https."))
    return parsed.host


async def _read_limited(response: httpx.Response, max_bytes: int) -> bytes:
    declared = response.headers.get("content-length")
    if declared and declared.isdigit() and int(declared) > max_bytes:
        raise FetchError(tr("Plik jest za duży."), detail=f"content-length {declared}")
    chunks: list[bytes] = []
    total = 0
    async for chunk in response.aiter_bytes():
        total += len(chunk)
        if total > max_bytes:
            raise FetchError(tr("Plik jest za duży."), detail=f"more than {max_bytes} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


def _retry_wait(response: httpx.Response, attempt: int) -> float:
    value = response.headers.get("retry-after", "")
    wait = float(value) if value.isdigit() else float(attempt + 1)
    return min(wait, MAX_RETRY_WAIT_S)


async def _check_redirect_target(url: str, origin_host: str) -> None:
    """Refuse a redirect to a non-http(s) URL, a login-bearing URL or a private address."""
    parsed = httpx.URL(url)
    if parsed.scheme not in ("http", "https") or not parsed.host or parsed.userinfo:
        raise FetchError(tr("Niedozwolone przekierowanie."), detail=url[:200])
    if parsed.host == origin_host:
        return  # same host we were already allowed to contact
    await _checked_ip(
        parsed.raw_host.decode("ascii").strip("[]"),
        parsed.port or (443 if parsed.scheme == "https" else 80),
    )


async def _get_trusted(
    url: str,
    *,
    params: dict[str, Any] | None,
    headers: dict[str, str] | None,
    max_bytes: int,
) -> bytes:
    """GET with the host's rate limit, retrying 429/503 a few times."""
    host = _host_of(url)
    req_headers = dict(headers or {})
    if _is_musicbrainz(host):
        req_headers.setdefault("User-Agent", user_agent(musicbrainz=True))
    limiter = _limiter(host)
    client = _client()
    for attempt in range(MAX_RETRIES + 1):
        await limiter.acquire()
        try:
            current, current_params = url, params
            for _hop in range(MAX_REDIRECTS + 1):
                async with client.stream(
                    "GET", current, params=current_params, headers=req_headers
                ) as resp:
                    if resp.status_code in _REDIRECT_CODES:
                        # A redirect may only stay on the original host or reach another
                        # public one: a trusted host must not bounce us into the LAN (S-04).
                        location = resp.headers.get("location")
                        if not location:
                            raise FetchError(tr("Nieprawidłowe przekierowanie."))
                        current = str(resp.url.join(location))
                        current_params = None
                        await _check_redirect_target(current, host)
                        continue
                    if resp.status_code in (429, 503) and attempt < MAX_RETRIES:
                        wait = _retry_wait(resp, attempt)
                        break
                    if resp.status_code != 200:
                        raise FetchError(
                            tr(
                                "Serwis {host} odpowiedział błędem {status_code}.",
                                host=host,
                                status_code=resp.status_code,
                            ),
                            status=resp.status_code,
                        )
                    return await _read_limited(resp, max_bytes)
            else:
                raise FetchError(tr("Za dużo przekierowań z {host}.", host=host))
        except httpx.TimeoutException as exc:
            raise FetchError(
                tr("Serwis {host} nie odpowiedział na czas.", host=host), detail=str(exc)
            ) from exc
        except httpx.HTTPError as exc:
            raise FetchError(
                tr("Nie udało się połączyć z {host}.", host=host), detail=str(exc)
            ) from exc
        log.info("Rate limited by %s, retrying in %.1f s", host, wait)
        await _clock.sleep(wait)
    raise AssertionError("unreachable")


async def get_json(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    kind: CacheKind = "metadata",
    headers: dict[str, str] | None = None,
) -> Any:
    """GET JSON from a trusted API host with rate limiting and cache. Raises FetchError."""
    key = cache_key("GET", url, params)
    if kind != "none":
        row = await asyncio.to_thread(_cache_get, key)
        if row is not None and row["body"] is not None:
            return json.loads(row["body"])
    req_headers = {"Accept": "application/json", **(headers or {})}
    raw = await _get_trusted(url, params=params, headers=req_headers, max_bytes=MAX_IMAGE_BYTES)
    try:
        value = json.loads(raw)
    except ValueError as exc:
        host = _host_of(url)
        raise FetchError(
            tr("Serwis {host} zwrócił nieczytelną odpowiedź.", host=host), detail=str(exc)
        ) from exc
    if kind != "none":
        body = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
        await asyncio.to_thread(_cache_put, key, kind, url, body=body)
    return value


async def get_bytes(
    url: str, *, kind: CacheKind = "cover", max_bytes: int = MAX_IMAGE_BYTES
) -> bytes:
    """GET raw bytes (e.g. an image) from a trusted host, with rate limiting and file cache."""
    key = cache_key("GET", url)
    if kind != "none":
        row = await asyncio.to_thread(_cache_get, key)
        if row is not None and row["file"]:
            cached = await asyncio.to_thread(_read_cache_file, row["file"])
            if cached is not None:
                return cached
    data = await _get_trusted(url, params=None, headers=None, max_bytes=max_bytes)
    if kind != "none":

        def store() -> None:
            rel = _write_cache_file(key, data)
            _cache_put(key, kind, url, file=rel)

        await asyncio.to_thread(store)
    return data


# --------------------------------------------------------------------------- untrusted images


def is_public_ip(addr: str) -> bool:
    """True only for globally routable unicast addresses (PROMPT.md → Zewnętrzne dane)."""
    try:
        ip = ipaddress.ip_address(addr)
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address):
        # IPv4 written as IPv6 (mapped, 6to4, NAT64, Teredo) is rejected outright.
        if ip.ipv4_mapped is not None or ip.sixtofour is not None or ip.teredo is not None:
            return False
        if ip in ipaddress.ip_network("64:ff9b::/96") or ip in ipaddress.ip_network(
            "64:ff9b:1::/48"
        ):
            return False
        if ip.is_site_local:
            return False
    return not (
        not ip.is_global
        or ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or ip in ipaddress.ip_network("100.64.0.0/10")  # CGNAT
    )


async def _checked_ip(host: str, port: int) -> str:
    """Resolve `host` once and return an address that passed the check."""
    with contextlib.suppress(ValueError):
        ipaddress.ip_address(host)
        if not is_public_ip(host):
            raise FetchError(
                tr("Adres obrazka wskazuje na sieć lokalną lub prywatną."), detail=host
            )
        return host
    try:
        addrs = await _resolver(host, port)
    except (OSError, UnicodeError) as exc:
        raise FetchError(tr("Nie znaleziono serwera obrazka."), detail=str(exc)) from exc
    if not addrs:
        raise FetchError(tr("Nie znaleziono serwera obrazka."), detail=host)
    # Every address must be public: otherwise an attacker picks which one we connect to.
    bad = [a for a in addrs if not is_public_ip(a)]
    if bad:
        raise FetchError(tr("Adres obrazka wskazuje na sieć lokalną lub prywatną."), detail=host)
    return addrs[0]


async def _fetch_untrusted(url: str) -> bytes:
    # Connecting to the checked IP while keeping the hostname for TLS (SNI and certificate
    # check) and for the Host header uses the httpx request extension `sni_hostname`.
    # Docs: https://www.python-httpx.org/advanced/extensions/#sni_hostname
    # (checked 2026-12-08 for httpx 0.29 / httpcore 1.0.9).
    async with httpx.AsyncClient(
        transport=_transport,
        timeout=UNTRUSTED_TIMEOUT_S,
        follow_redirects=False,
        trust_env=False,  # no proxies from the environment: we must reach the checked IP
        headers={"User-Agent": user_agent()},
    ) as client:
        for _hop in range(MAX_REDIRECTS + 1):
            try:
                parsed = httpx.URL(url)
            except httpx.InvalidURL as exc:
                raise FetchError(tr("Nieprawidłowy adres obrazka."), detail=str(exc)) from exc
            if parsed.scheme not in ("http", "https") or not parsed.raw_host:
                raise FetchError(tr("Dozwolone są tylko adresy http i https."))
            if parsed.userinfo:
                raise FetchError(tr("Adres obrazka nie może zawierać loginu ani hasła."))
            host = parsed.raw_host.decode("ascii").strip("[]")
            port = parsed.port or (443 if parsed.scheme == "https" else 80)
            ip = await _checked_ip(host, port)
            host_header = f"[{host}]" if ":" in host else host
            if parsed.port is not None:
                host_header += f":{parsed.port}"
            request = client.build_request(
                "GET",
                parsed.copy_with(host=ip),
                headers={"Host": host_header, "Accept": "image/*"},
                extensions={"sni_hostname": host},
            )
            try:
                response = await client.send(request, stream=True)
            except httpx.TimeoutException as exc:
                raise FetchError(tr("Serwer obrazka nie odpowiedział na czas.")) from exc
            except httpx.HTTPError as exc:
                raise FetchError(
                    tr("Nie udało się pobrać obrazka."), detail=type(exc).__name__
                ) from exc
            try:
                if response.status_code in _REDIRECT_CODES:
                    location = response.headers.get("location")
                    if not location:
                        raise FetchError(tr("Nieprawidłowe przekierowanie."))
                    url = str(parsed.join(location))
                    continue
                if response.status_code != 200:
                    raise FetchError(
                        tr(
                            "Serwer obrazka odpowiedział błędem {status_code}.",
                            status_code=response.status_code,
                        ),
                        status=response.status_code,
                    )
                try:
                    return await _read_limited(response, MAX_IMAGE_BYTES)
                except httpx.HTTPError as exc:
                    raise FetchError(
                        tr("Nie udało się pobrać obrazka."), detail=type(exc).__name__
                    ) from exc
            finally:
                await response.aclose()
        raise FetchError(tr("Za dużo przekierowań."))


async def fetch_untrusted_image(url: str) -> bytes:
    """Download an image from a user-supplied URL with full SSRF protection.

    Returns re-encoded JPEG bytes. Raises FetchError with a Polish message.
    """
    try:
        async with asyncio.timeout(UNTRUSTED_TIMEOUT_S):
            data = await _fetch_untrusted(url)
    except TimeoutError as exc:
        raise FetchError(tr("Pobieranie obrazka trwało za długo.")) from exc
    return await asyncio.to_thread(verify_uploaded_image, data)


def verify_uploaded_image(data: bytes) -> bytes:
    """Validate uploaded bytes as an image (size, pixel limit) and re-encode as JPEG."""
    if len(data) > MAX_IMAGE_BYTES:
        raise FetchError(tr("Plik jest za duży (limit 20 MB)."))
    if not data:
        raise FetchError(tr("Plik jest pusty."))
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(data), formats=ALLOWED_IMAGE_FORMATS) as probe:
                width, height = probe.size
                if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                    raise FetchError(tr("Obraz ma za dużo pikseli."), detail=f"{width}x{height}")
                probe.verify()
            # verify() leaves the image unusable, so decode again from scratch.
            with Image.open(io.BytesIO(data), formats=ALLOWED_IMAGE_FORMATS) as img:
                img.load()
                rgb = _to_rgb(img)
    except FetchError:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as exc:
        raise FetchError(tr("Obraz ma za dużo pikseli."), detail=str(exc)) from exc
    except Exception as exc:  # Pillow raises many types for broken input
        raise FetchError(tr("Plik nie jest obrazem."), detail=type(exc).__name__) from exc
    out = io.BytesIO()
    rgb.save(out, format="JPEG", quality=JPEG_QUALITY, optimize=True)
    return out.getvalue()


def _to_rgb(img: Image.Image) -> Image.Image:
    if img.mode in ("RGBA", "LA", "PA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        background = Image.new("RGB", rgba.size, (255, 255, 255))
        background.paste(rgba, mask=rgba.getchannel("A"))
        return background
    return img.convert("RGB")


async def aclose() -> None:
    """Close the shared HTTP client (app shutdown)."""
    global _state
    state = _state
    _state = None
    if state is not None and state.client is not None:
        await state.client.aclose()
