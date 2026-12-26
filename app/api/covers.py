"""API router (T11): cover thumbnails and full images from the cover cache.

GET changes nothing except the cache (a missing file is downloaded or rebuilt).
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, HTTPException
from fastapi.responses import FileResponse

from app import covers, fetch
from app.i18n import tr

router = APIRouter()

startup = covers.start_maintenance  # app start: purge unused covers, then daily
shutdown = covers.stop_maintenance

CACHE_CONTROL = "private, max-age=604800"


def _not_found() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"code": "not_found", "message_pl": tr("Nie znaleziono okładki.")},
    )


async def _serve(cover_id: str, *, thumb: bool) -> FileResponse:
    if not covers.COVER_ID_RE.match(cover_id):
        raise _not_found()
    try:
        path: Path = await (covers.thumb_image if thumb else covers.full_image)(cover_id)
    except KeyError:
        raise _not_found() from None
    except fetch.FetchError as exc:
        raise HTTPException(
            status_code=502, detail={"code": "fetch_failed", "message_pl": exc.message_pl}
        ) from None
    return FileResponse(
        path,
        media_type="image/webp" if thumb else "image/jpeg",
        headers={"Cache-Control": CACHE_CONTROL},
    )


@router.get("/covers/{cover_id}/thumb")
async def get_covers_cover_id_thumb(cover_id: str) -> FileResponse:
    return await _serve(cover_id, thumb=True)


@router.get("/covers/{cover_id}/full")
async def get_covers_cover_id_full(cover_id: str) -> FileResponse:
    return await _serve(cover_id, thumb=False)
