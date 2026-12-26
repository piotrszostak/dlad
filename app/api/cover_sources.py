"""Cover search, "Wklej adres obrazka" and "Wgraj własny plik" (T18).

Shapes (CoverCandidate = models.to_dict):
- POST /covers/search {artist, album, preview_id?, mb_release_id?}
  -> {"covers": [CoverCandidate], "default": id|None}. With preview_id the covers are also
  added to that preview (and the release id of its match is used for Cover Art Archive).
- POST /covers/from-url {url, preview_id?} -> {"cover": CoverCandidate}
- POST /covers/upload (multipart: file, preview_id?) -> {"cover": CoverCandidate}
  With preview_id the new cover is added to the preview and chosen.
Errors: 400 {"code": "invalid" | "bad_image", "message_pl"}, 404 {"code": "not_found"}.
"""

from __future__ import annotations

import asyncio
from typing import Annotated, Any

from fastapi import APIRouter, Body, Form, HTTPException, UploadFile

from app import cover_sources, covers, fetch
from app import preview as preview_mod
from app.i18n import tr
from app.models import CoverCandidate, LayoutMode, Source, to_dict

router = APIRouter()

MAX_FIELD_LEN = 300
MAX_URL_LEN = 2000


def _not_found() -> dict:
    return {"code": "not_found", "message_pl": tr("Nie ma takiego podglądu.")}


def _invalid(message_pl: str) -> HTTPException:
    return HTTPException(status_code=400, detail={"code": "invalid", "message_pl": message_pl})


def _text(body: dict[str, Any], key: str, *, limit: int = MAX_FIELD_LEN) -> str | None:
    value = body.get(key)
    if value is None:
        return None
    if not isinstance(value, str) or len(value) > limit:
        raise _invalid(tr("Nieprawidłowe dane wyszukiwania okładki."))
    return value.strip()


def _preview_id(value: Any) -> str | None:
    if value is None or value == "":
        return None
    if not isinstance(value, str) or len(value) > 100:
        raise _invalid(tr("Nieprawidłowy identyfikator podglądu."))
    if preview_mod.get_preview(value) is None:
        raise HTTPException(status_code=404, detail=_not_found())
    return value


async def _attach(
    preview_id: str | None, found: list[CoverCandidate], choose: str | None = None
) -> None:
    if preview_id is None:
        return
    try:
        await preview_mod.add_covers(preview_id, found, choose=choose)
    except preview_mod.PreviewNotFound:
        raise HTTPException(status_code=404, detail=_not_found()) from None


@router.post("/covers/search")
async def post_covers_search(body: Annotated[dict[str, Any], Body()]) -> dict:
    artist = _text(body, "artist") or ""
    album = _text(body, "album") or ""
    mb_release_id = _text(body, "mb_release_id")
    preview_id = _preview_id(body.get("preview_id"))
    if preview_id is not None and not mb_release_id:
        p = preview_mod.get_preview(preview_id)
        if p is not None and p.layout is LayoutMode.ALBUM and p.release is not None:
            mb_release_id = p.release.mb_release_id
    if not artist and not album:
        raise _invalid(tr("Podaj wykonawcę albo album."))
    order = cover_sources.source_order()
    found = await cover_sources.search(artist, album, mb_release_id=mb_release_id, order=order)
    await _attach(preview_id, found)
    return {
        "covers": [to_dict(c) for c in found],
        "default": cover_sources.default_choice(found, order),
    }


async def _register_user(data: bytes) -> CoverCandidate:
    return await covers.register_bytes(data, Source.USER)


def _bad_image(exc: fetch.FetchError) -> HTTPException:
    return HTTPException(
        status_code=400, detail={"code": "bad_image", "message_pl": exc.message_pl}
    )


@router.post("/covers/from-url")
async def post_covers_from_url(body: Annotated[dict[str, Any], Body()]) -> dict:
    url = _text(body, "url", limit=MAX_URL_LEN)
    if not url:
        raise _invalid(tr("Wklej adres obrazka."))
    preview_id = _preview_id(body.get("preview_id"))
    try:
        data = await fetch.fetch_untrusted_image(url)  # SSRF checks, limits, JPEG re-encode
        cand = await _register_user(data)
    except fetch.FetchError as exc:
        raise _bad_image(exc) from None
    await _attach(preview_id, [cand], cand.id)
    return {"cover": to_dict(cand)}


@router.post("/covers/upload")
async def post_covers_upload(
    file: UploadFile, preview_id: Annotated[str | None, Form()] = None
) -> dict:
    raw = await file.read(fetch.MAX_IMAGE_BYTES + 1)
    await file.close()
    pid = _preview_id(preview_id)
    try:
        # size and pixel limits, JPEG re-encode
        data = await asyncio.to_thread(fetch.verify_uploaded_image, raw)
        cand = await _register_user(data)
    except fetch.FetchError as exc:
        raise _bad_image(exc) from None
    await _attach(pid, [cand], cand.id)
    return {"cover": to_dict(cand)}
