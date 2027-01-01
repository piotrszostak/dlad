"""Library API (T20). Shapes: see the docstrings in app/library.py.

GET /library?q=&filter=review&cursor=&limit=  -> {"items", "next_cursor", "total", "scan",
                                                  "review_count"}
GET /library/folders?q=                       -> {"items": [{"path", "kind"}]}
POST /library/scan {"full"?}                  -> scan status (runs in the background)
DELETE /library/scan                          -> scan status (stops after the current folder)
POST /library/{id}/move {"folder", "target_root"?}
POST /library/{id}/refresh                    -> differences (nothing changes)
POST /library/{id}/refresh/apply              -> album after writing tags and names
POST /library/{id}/completeness {"fetch_missing"?} -> missing tracks / {"preview_id"}
GET /library/{id}/releases                    -> {"releases"}: editions that fit the files,
                                                 the stored one with "current": true
PUT /library/{id}/release {"mb_release_id"}    -> {"mb_release_id"}; the edition picked from
                                                 GET releases or from the "releases" that refresh
                                                 and completeness give with 409 choose_release
POST /library/{id}/cover {"cover_id"}
POST /library/{id}/open                       -> native mode only (409 container_mode)
DELETE /library/{id}/archive                  -> {"removed"}
GET /library/{id}/tracks/{track_id}/audio     -> audio file with Range support
"""

from __future__ import annotations

from typing import Any, NoReturn

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app import library
from app.library import ChooseRelease, LibraryError

router = APIRouter()


class ScanBody(BaseModel):
    full: bool = False


class MoveBody(BaseModel):
    folder: str = Field(min_length=1, max_length=1000)
    target_root: str | None = Field(default=None, max_length=4096)


class CompletenessBody(BaseModel):
    fetch_missing: bool = False


class ReleaseBody(BaseModel):
    mb_release_id: str = Field(pattern=r"^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$")


class CoverBody(BaseModel):
    cover_id: str = Field(min_length=1, max_length=128)


def _raise(exc: LibraryError) -> NoReturn:
    detail: dict[str, Any] = {"code": exc.code, "message_pl": exc.message_pl}
    if isinstance(exc, ChooseRelease):
        detail["releases"] = exc.releases
    raise HTTPException(status_code=exc.status, detail=detail) from exc


async def startup() -> None:
    """First start (or an unfinished scan): read the existing collection in the background."""
    if library.needs_first_scan():
        library.start_scan(full=False)


async def shutdown() -> None:
    await library.stop_scan()


@router.get("/library/folders")
async def get_library_folders(q: str = "") -> dict:
    return {"items": library.folder_suggestions(q[:500])}


@router.get("/library")
async def get_library(
    q: str = "", filter: str = "", cursor: str | None = None, limit: int = library.PAGE_SIZE
) -> dict:
    try:
        return await library.list_albums(
            q=q[:500], review=filter == "review", cursor=cursor, limit=limit
        )
    except LibraryError as exc:
        _raise(exc)


@router.post("/library/scan", status_code=202)
async def post_library_scan(body: ScanBody | None = None) -> dict:
    return library.start_scan(full=bool(body and body.full))


@router.delete("/library/scan", status_code=202)
async def delete_library_scan() -> dict:
    return library.cancel_scan()


@router.get("/library/{album_id}")
async def get_library_album_id(album_id: int) -> dict:
    try:
        return await library.get_album(album_id)
    except LibraryError as exc:
        _raise(exc)


@router.post("/library/{album_id}/move")
async def post_library_album_id_move(album_id: int, body: MoveBody) -> dict:
    try:
        return await library.move_album(album_id, body.folder, body.target_root)
    except LibraryError as exc:
        _raise(exc)


@router.post("/library/{album_id}/refresh")
async def post_library_album_id_refresh(album_id: int) -> dict:
    try:
        return await library.refresh_diff(album_id)
    except LibraryError as exc:
        _raise(exc)


@router.post("/library/{album_id}/refresh/apply")
async def post_library_album_id_refresh_apply(album_id: int) -> dict:
    try:
        return await library.refresh_apply(album_id)
    except LibraryError as exc:
        _raise(exc)


@router.post("/library/{album_id}/completeness")
async def post_library_album_id_completeness(
    album_id: int, body: CompletenessBody | None = None
) -> dict[str, Any]:
    try:
        if body is not None and body.fetch_missing:
            return await library.fetch_missing(album_id)
        return await library.completeness(album_id)
    except LibraryError as exc:
        _raise(exc)


@router.get("/library/{album_id}/releases")
async def get_library_album_id_releases(album_id: int) -> dict:
    try:
        return await library.list_releases(album_id)
    except LibraryError as exc:
        _raise(exc)


@router.put("/library/{album_id}/release")
async def put_library_album_id_release(album_id: int, body: ReleaseBody) -> dict:
    try:
        await library.choose_release(album_id, body.mb_release_id)
        return {"mb_release_id": body.mb_release_id}
    except LibraryError as exc:
        _raise(exc)


@router.post("/library/{album_id}/cover")
async def post_library_album_id_cover(album_id: int, body: CoverBody) -> dict:
    try:
        return await library.set_cover(album_id, body.cover_id)
    except LibraryError as exc:
        _raise(exc)


@router.post("/library/{album_id}/open")
async def post_library_album_id_open(album_id: int) -> dict:
    try:
        return await library.open_folder(album_id)
    except LibraryError as exc:
        _raise(exc)


@router.delete("/library/{album_id}/archive")
async def delete_library_album_id_archive(album_id: int) -> dict:
    try:
        return library.remove_from_archive(album_id)
    except LibraryError as exc:
        _raise(exc)


@router.get("/library/{album_id}/tracks/{track_id}/audio")
async def get_library_album_id_tracks_track_id_audio(album_id: int, track_id: int) -> FileResponse:
    """Starlette's FileResponse answers Range requests (206, 416) itself."""
    try:
        path, media_type = library.audio_file(album_id, track_id)
    except LibraryError as exc:
        _raise(exc)
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "no-store"})
