"""API router (T18). Stub: every endpoint answers 501 until implemented."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import not_implemented

router = APIRouter()


@router.post("/covers/search")
async def post_covers_search() -> None:
    not_implemented()


@router.post("/covers/from-url")
async def post_covers_from_url() -> None:
    not_implemented()


@router.post("/covers/upload")
async def post_covers_upload() -> None:
    not_implemented()
