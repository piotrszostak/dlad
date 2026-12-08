"""Host / Origin / CSRF checks and security headers (T08).

CSRF: cookie `dlad_csrf` (SameSite=Strict, Path=/, not HttpOnly) set on GET /;
state-changing requests need the same token in the X-CSRF-Token header and a
matching Origin.
"""

from __future__ import annotations

from fastapi import FastAPI

CSRF_COOKIE = "dlad_csrf"
CSRF_HEADER = "X-CSRF-Token"
CSP = (
    "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' blob:; "
    "media-src 'self'; connect-src 'self'; font-src 'self'; object-src 'none'; "
    "base-uri 'none'; form-action 'self'; frame-ancestors 'none'"
)


def install(app: FastAPI) -> None:
    """Add middlewares (Host, Origin, CSRF, headers). Called by main.py."""
    # == T08: security middleware ==
