"""Host / Origin / CSRF checks and security headers (T08).

CSRF: cookie `dlad_csrf` (SameSite=Strict, Path=/, not HttpOnly) set on GET /;
state-changing requests need the same token in the X-CSRF-Token header and a
matching Origin.
"""

from __future__ import annotations

import hmac
import ipaddress
import json
import re
import secrets

from fastapi import FastAPI
from starlette.requests import cookie_parser
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app import i18n
from app.config import get_config
from app.i18n import tr

CSRF_COOKIE = "dlad_csrf"
CSRF_HEADER = "X-CSRF-Token"
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
    "media-src 'self'; connect-src 'self'; font-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)

SAFE_METHODS = frozenset({"GET", "HEAD"})
_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}\Z")
_SECURITY_HEADERS: list[tuple[bytes, bytes]] = [
    (b"content-security-policy", CSP.encode()),
    (b"x-content-type-options", b"nosniff"),
    (b"referrer-policy", b"no-referrer"),
    (b"x-frame-options", b"DENY"),
]


def new_token() -> str:
    return secrets.token_urlsafe(32)


def allowed_hosts(port: int | None = None) -> set[str]:
    """Accepted `Host` values: localhost and 127.0.0.1 with the external port."""
    port = get_config().port if port is None else port
    hosts = {f"localhost:{port}", f"127.0.0.1:{port}"}
    if port == 80:
        hosts |= {"localhost", "127.0.0.1"}
    return hosts


def allowed_origins(port: int | None = None) -> set[str]:
    return {f"http://{h}" for h in allowed_hosts(port)}


def _valid_token(value: str | None) -> bool:
    return bool(value) and _TOKEN_RE.match(value or "") is not None


def check_request(method: str, headers: dict[str, str]) -> tuple[int, str, str] | None:
    """Return (status, code, Polish message) when the request must be rejected.

    `headers` keys are lower-case header names.
    """
    host = (headers.get("host") or "").strip().lower()
    if host not in allowed_hosts():
        return 400, "bad_host", tr("Nieprawidłowy nagłówek Host. Otwórz aplikację pod 127.0.0.1.")
    if method.upper() in SAFE_METHODS:
        return None
    origin = (headers.get("origin") or "").strip().lower()
    if origin not in allowed_origins():
        return 403, "bad_origin", tr("Zapytanie z innej strony zostało odrzucone.")
    cookie_token = cookie_parser(headers.get("cookie", "")).get(CSRF_COOKIE)
    header_token = headers.get(CSRF_HEADER.lower())
    if not (_valid_token(cookie_token) and _valid_token(header_token)):
        return 403, "csrf", tr("Brak tokenu bezpieczeństwa. Odśwież stronę.")
    if not hmac.compare_digest(str(cookie_token).encode(), str(header_token).encode()):
        return 403, "csrf", tr("Nieprawidłowy token bezpieczeństwa. Odśwież stronę.")
    return None


def _blocked_peer(scope: Scope) -> bool:
    """S-13: the peer is the container's token server (DLAD_BLOCKED_PEERS).

    The token server has no CAP_NET_RAW / CAP_NET_ADMIN (compose cap_drop ALL),
    so it can neither change its address nor spoof another one.
    """
    blocked = get_config().blocked_peers
    client = scope.get("client")
    if not blocked or not client:
        return False
    try:
        peer = ipaddress.ip_address(client[0])
    except ValueError:
        return False
    if isinstance(peer, ipaddress.IPv6Address) and peer.ipv4_mapped is not None:
        peer = peer.ipv4_mapped
    return peer in blocked


class SecurityMiddleware:
    """Pure ASGI middleware (keeps streaming responses such as SSE intact)."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] in ("http", "websocket") and _blocked_peer(scope):
            if scope["type"] == "websocket":
                await receive()
                await send({"type": "websocket.close", "code": 1008})
            else:
                await _send_error(
                    send, 403, "blocked_peer", tr("Połączenie z tego adresu jest zablokowane.")
                )
            return
        if scope["type"] == "websocket":
            # The app has no websocket endpoints; refuse them outright.
            await receive()
            await send({"type": "websocket.close", "code": 1008})
            return
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        method = scope["method"]
        accept_language = headers.get("accept-language")
        i18n.enter_request(accept_language, changes_state=False)
        rejection = check_request(method, headers)
        if rejection is not None:
            status, code, message = rejection
            await _send_error(send, status, code, message)
            return
        if method not in SAFE_METHODS:
            i18n.enter_request(accept_language, changes_state=True)

        set_cookie: bytes | None = None
        if scope["path"] == "/" and method in SAFE_METHODS:
            current = cookie_parser(headers.get("cookie", "")).get(CSRF_COOKIE)
            if not _valid_token(current):
                set_cookie = f"{CSRF_COOKIE}={new_token()}; Path=/; SameSite=Strict".encode()

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                out = [
                    (k, v)
                    for k, v in message.get("headers", [])
                    if k.lower() not in {name for name, _ in _SECURITY_HEADERS}
                ]
                out.extend(_SECURITY_HEADERS)
                if set_cookie is not None:
                    out.append((b"set-cookie", set_cookie))
                message = {**message, "headers": out}
            await send(message)

        await self.app(scope, receive, send_with_headers)


async def _send_error(send: Send, status: int, code: str, message: str) -> None:
    body = json.dumps(
        {"detail": {"code": code, "message_pl": message}}, ensure_ascii=False
    ).encode()
    await send(
        {
            "type": "http.response.start",
            "status": status,
            "headers": [
                (b"content-type", b"application/json"),
                (b"content-length", str(len(body)).encode()),
                *_SECURITY_HEADERS,
            ],
        }
    )
    await send({"type": "http.response.body", "body": body})


def install(app: FastAPI) -> None:
    """Add middlewares (Host, Origin, CSRF, headers). Called by main.py."""
    # == T08: security middleware ==
    app.add_middleware(SecurityMiddleware)
