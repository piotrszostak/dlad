"""Folder list for "Przeglądaj". Shapes: see app/folder_browser.py.

GET /music-folder/browse?path=<text> (400 bad_folder, 403 outside_places|unreadable,
409 container_mode)
"""

from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException

from app import folder_browser
from app.music_folder import FolderError

router = APIRouter()


@router.get("/music-folder/browse")
async def browse_folders(path: str = "") -> dict:
    try:
        return await asyncio.to_thread(folder_browser.browse, path)
    except FolderError as exc:
        raise HTTPException(
            status_code=exc.status, detail={"code": exc.code, "message_pl": exc.message_pl}
        ) from exc
