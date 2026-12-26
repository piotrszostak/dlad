"""Routers. Every module here exposing `router` (fastapi.APIRouter) is mounted under /api
by app.main. Optional module-level `async def startup()` / `async def shutdown()` hooks
are called at app start/stop (in module name order).
"""

from __future__ import annotations

from fastapi import HTTPException

from app.i18n import tr


def not_implemented() -> None:
    raise HTTPException(
        status_code=501,
        detail={"code": "not_implemented", "message_pl": tr("Jeszcze niedostępne.")},
    )
