"""One host filter for every remote cover URL (security review S-04).

Cover URLs come from third-party metadata; only https URLs on these hosts (and their
subdomains) may reach `covers.register_remote` and `fetch.get_bytes`.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from urllib.parse import urlsplit, urlunsplit

CAA_HOSTS = ("coverartarchive.org", "archive.org")
DEEZER_HOSTS = ("dzcdn.net", "deezer.com")
ITUNES_HOSTS = ("mzstatic.com",)
GOOGLE_HOSTS = ("googleusercontent.com", "ggpht.com", "ytimg.com", "youtube.com")
ALLOWED_COVER_HOSTS = CAA_HOSTS + DEEZER_HOSTS + ITUNES_HOSTS + GOOGLE_HOSTS


def https_on(url: Any, hosts: Iterable[str]) -> str | None:
    """https URL on one of the hosts (http upgraded); None for anything else."""
    if not isinstance(url, str):
        return None
    parts = urlsplit(url)
    try:
        port = parts.port
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    if (
        parts.scheme not in ("http", "https")
        or parts.username is not None
        or port not in (None, 443)
        or not any(host == h or host.endswith("." + h) for h in hosts)
    ):
        return None
    return urlunsplit(("https", parts.netloc, parts.path, parts.query, ""))


def allowed_cover_url(url: Any) -> str | None:
    """The URL when it is https (or upgradable) on an allowed cover host, else None."""
    return https_on(url, ALLOWED_COVER_HOSTS)
