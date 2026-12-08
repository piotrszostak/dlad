"""API router (T08). Stub: every endpoint answers 501 until implemented."""

from __future__ import annotations

from fastapi import APIRouter

from app.api import not_implemented

router = APIRouter()


@router.get("/settings")
async def get_settings() -> None:
    not_implemented()


@router.put("/settings")
async def put_settings() -> None:
    not_implemented()


@router.post("/settings/template-preview")
async def post_settings_template_preview() -> None:
    not_implemented()


@router.get("/presets")
async def get_presets() -> None:
    not_implemented()


@router.post("/presets")
async def post_presets() -> None:
    not_implemented()


@router.put("/presets/{preset_id}")
async def put_presets_preset_id(preset_id: str) -> None:
    not_implemented()


@router.delete("/presets/{preset_id}")
async def delete_presets_preset_id(preset_id: str) -> None:
    not_implemented()


@router.post("/settings/cookies")
async def post_settings_cookies() -> None:
    not_implemented()


@router.delete("/settings/cookies")
async def delete_settings_cookies() -> None:
    not_implemented()
