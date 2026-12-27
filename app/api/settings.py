"""Settings, presets, template preview and cookies (T08)."""

from __future__ import annotations

import logging
from typing import Annotated, Any

from fastapi import APIRouter, Body, HTTPException, UploadFile

from app import library, playlists, pool
from app import settings as settings_mod
from app.i18n import tr

log = logging.getLogger("dlad.api.settings")
router = APIRouter()
JsonObject = Annotated[dict[str, Any], Body()]


def _bad_request(exc: Exception, code: str = "invalid") -> HTTPException:
    return HTTPException(status_code=400, detail={"code": code, "message_pl": str(exc)})


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"code": "not_found", "message_pl": tr("Nie ma takiego zestawu ustawień.")},
    )


@router.get("/settings")
async def get_settings() -> dict:
    return settings_mod.get_settings()


@router.put("/settings")
async def put_settings(patch: JsonObject) -> dict:
    try:
        result = settings_mod.update_settings(patch)
    except ValueError as exc:
        raise _bad_request(exc) from None
    if "language" in patch:
        notices = await _rename_playlists_folder()
        if notices:
            return {**result, "notice": " ".join(notices)}  # shown once, not a setting
    return result


async def _rename_playlists_folder() -> list[str]:
    # A scan that saw the old name would drop the renamed files from the library.
    scanning, status = library.scan_running(), library.scan_status()
    if scanning:
        await library.stop_scan()
    try:
        return await playlists.rename_to_language()
    finally:
        if scanning:
            library.start_scan(full=bool(status and status["full"]))


@router.post("/settings/template-preview")
async def post_settings_template_preview(template: Annotated[str, Body(embed=True)]) -> dict:
    try:
        clean = settings_mod.validate_template(template)
    except ValueError as exc:
        raise _bad_request(exc) from None
    try:
        result = await pool.get_pool().helper("naming.preview_template", {"template": clean})
    except Exception:
        log.exception("Template preview failed")
        raise HTTPException(
            status_code=503,
            detail={
                "code": "helper_unavailable",
                "message_pl": tr("Podgląd szablonu jest chwilowo niedostępny. Spróbuj za chwilę."),
            },
        ) from None
    if isinstance(result, dict) and "error" in result:
        error = result["error"] or {}
        # The helper puts the text of a ValueError (written for the user) only in `detail`.
        kind, _, reason = (error.get("detail") or "").partition(": ")
        message = reason if kind == "ValueError" and reason else error.get("message_pl")
        raise HTTPException(
            status_code=400,
            detail={
                "code": error.get("code", "invalid"),
                "message_pl": message or tr("Nieprawidłowy szablon nazwy."),
            },
        )
    return {"examples": list(result.get("examples", []))}


@router.get("/presets")
async def get_presets() -> list[dict]:
    return settings_mod.list_presets()


@router.post("/presets", status_code=201)
async def post_presets(preset: JsonObject) -> dict:
    preset = {k: v for k, v in preset.items() if k != "id"}  # ids are generated
    try:
        return settings_mod.save_preset(preset)
    except ValueError as exc:
        raise _bad_request(exc) from None


@router.put("/presets/{preset_id}")
async def put_presets_preset_id(preset_id: str, preset: JsonObject) -> dict:
    if settings_mod.get_preset(preset_id) is None:
        raise _not_found()
    try:
        return settings_mod.save_preset({**preset, "id": preset_id})
    except ValueError as exc:
        raise _bad_request(exc) from None


@router.delete("/presets/{preset_id}")
async def delete_presets_preset_id(preset_id: str) -> dict:
    try:
        settings_mod.delete_preset(preset_id)
    except KeyError:
        raise _not_found() from None
    except ValueError as exc:
        raise _bad_request(exc, "builtin") from None
    return {"ok": True}


@router.post("/settings/cookies")
async def post_settings_cookies(file: UploadFile) -> dict:
    raw = await file.read(settings_mod.MAX_COOKIES_BYTES + 1)
    await file.close()
    try:
        settings_mod.save_cookies(raw)
    except ValueError as exc:
        raise _bad_request(exc, "bad_cookies") from None
    return {"present": True}


@router.delete("/settings/cookies")
async def delete_settings_cookies() -> dict:
    settings_mod.delete_cookies()
    return {"present": False}
