"""Music folder API. Shapes: see app/music_folder.py.

GET /music-folder          -> {"chosen", "can_change", "busy", "path"}
PUT /music-folder {"path"} -> the same after the change (409 container_mode)
"""

from __future__ import annotations

from typing import NoReturn

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app import music_folder
from app.music_folder import FolderError

router = APIRouter()


class FolderBody(BaseModel):
    path: str


def _raise(exc: FolderError) -> NoReturn:
    raise HTTPException(
        status_code=exc.status, detail={"code": exc.code, "message_pl": exc.message_pl}
    ) from exc


@router.get("/music-folder")
async def get_music_folder() -> dict:
    return music_folder.state()


@router.put("/music-folder")
async def put_music_folder(body: FolderBody) -> dict:
    try:
        return await music_folder.choose(body.path)
    except FolderError as exc:
        _raise(exc)
