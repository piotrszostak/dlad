"""GET/POST /api/system/update: yt-dlp update state, check and install (T22)."""

from __future__ import annotations

from typing import Literal, NoReturn

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import updates

router = APIRouter()

_STATUS = {"busy": 409, "up_to_date": 409, "no_update": 409}


class UpdateBody(BaseModel):
    action: Literal["install", "check"] = "install"


def _raise(exc: updates.UpdateError) -> NoReturn:
    raise HTTPException(
        status_code=_STATUS.get(exc.code, 400),
        detail={"code": exc.code, "message_pl": exc.message_pl},
    ) from exc


@router.get("/system/update")
async def get_system_update() -> dict:
    return await updates.status()


@router.post("/system/update")
async def post_system_update(body: UpdateBody | None = None) -> dict:
    """{"action": "install"} (default) starts the install; {"action": "check"} asks PyPI now."""
    if body is not None and body.action == "check":
        return await updates.check()
    try:
        return await updates.install()
    except updates.UpdateError as exc:
        _raise(exc)


async def startup() -> None:
    await updates.start()


async def shutdown() -> None:
    await updates.stop()
