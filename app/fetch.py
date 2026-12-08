"""Network access: limits per host, cache, User-Agent, SSRF protection (T02).

Every network request goes through this module (CLAUDE.md rule 4).
"""

from __future__ import annotations

from typing import Any, Literal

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


class FetchError(Exception):
    """Network/validation error. `message_pl` is for the UI; `status` is the HTTP status if any."""

    def __init__(self, message_pl: str, *, status: int | None = None, detail: str | None = None):
        super().__init__(message_pl)
        self.message_pl = message_pl
        self.status = status
        self.detail = detail


def user_agent(*, musicbrainz: bool = False) -> str:
    """`dlad/<version>`; for MusicBrainz `dlad/<version> ( <contact> )` (contact optional)."""
    raise NotImplementedError


async def get_json(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    kind: CacheKind = "metadata",
    headers: dict[str, str] | None = None,
) -> Any:
    """GET JSON from a trusted API host with rate limiting and cache. Raises FetchError."""
    raise NotImplementedError


async def get_bytes(
    url: str, *, kind: CacheKind = "cover", max_bytes: int = MAX_IMAGE_BYTES
) -> bytes:
    """GET raw bytes (e.g. an image) from a trusted host, with rate limiting and file cache."""
    raise NotImplementedError


async def fetch_untrusted_image(url: str) -> bytes:
    """Download an image from a user-supplied URL with full SSRF protection.

    Returns re-encoded JPEG bytes. Raises FetchError with a Polish message.
    """
    raise NotImplementedError


def verify_uploaded_image(data: bytes) -> bytes:
    """Validate uploaded bytes as an image (size, pixel limit) and re-encode as JPEG."""
    raise NotImplementedError


async def aclose() -> None:
    """Close the shared HTTP client (app shutdown)."""
    raise NotImplementedError
