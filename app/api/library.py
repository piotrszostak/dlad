"""API router (T20). Stub: every endpoint answers 501 until implemented."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import not_implemented

router = APIRouter()


@router.get("/library/folders")
async def get_library_folders() -> None:
    not_implemented()


@router.get("/library")
async def get_library() -> None:
    not_implemented()


@router.post("/library/scan")
async def post_library_scan() -> None:
    not_implemented()


@router.get("/library/{album_id}")
async def get_library_album_id(album_id: str) -> None:
    not_implemented()


@router.post("/library/{album_id}/move")
async def post_library_album_id_move(album_id: str) -> None:
    not_implemented()


@router.post("/library/{album_id}/refresh")
async def post_library_album_id_refresh(album_id: str) -> None:
    not_implemented()


@router.post("/library/{album_id}/refresh/apply")
async def post_library_album_id_refresh_apply(album_id: str) -> None:
    not_implemented()


@router.post("/library/{album_id}/completeness")
async def post_library_album_id_completeness(album_id: str) -> None:
    not_implemented()


@router.post("/library/{album_id}/cover")
async def post_library_album_id_cover(album_id: str) -> None:
    not_implemented()


@router.post("/library/{album_id}/open")
async def post_library_album_id_open(album_id: str) -> None:
    not_implemented()


@router.delete("/library/{album_id}/archive")
async def delete_library_album_id_archive(album_id: str) -> None:
    not_implemented()


@router.get("/library/{album_id}/tracks/{track_id}/audio")
async def get_library_album_id_tracks_track_id_audio(album_id: str, track_id: str) -> None:
    not_implemented()
