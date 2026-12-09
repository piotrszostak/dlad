"""Incremental preview, metadata merge, "Do sprawdzenia" issues (T14).

Storage helpers (store/load) are part of the contract: JobManager (T13) reads
previews through `load_preview`.

API shapes (contract, coordinator):
- GET /preview/{id} and SSE "preview.updated" data: models.to_dict(Preview).
- POST /preview {"url"} -> 202 {"id"}; channel link -> 409 {"code": "is_channel"};
  bad link -> 400 {"code": "bad_link", "message_pl"}.
- PATCH /preview/{id} body, every key optional -> 200 to_dict(Preview):
    {"release": {"album": str, "album_artist": str, "release_year": int|None},
     "selected": {track_key: bool},
     "names": {track_key: str|None},        # file name without extension; None = automatic
     "folder": str|None,                    # album folder relative to target; None = automatic
     "issue": {"id": str, "action": str, "value": Any},   # resolve an Issue with an action id
     "cover": str,                          # CoverCandidate.id
     "track_version": {track_key: "official"|"original"}, # chosen audio vs pasted video
     "format": "opus"|"m4a"|"mp3", "template": str, "target_root": str}  # recompute paths
"""

from __future__ import annotations

import time

from app import db
from app.models import Preview, from_dict, to_dict

AUTO_READY_TIMEOUT_S = 30.0


def store_preview(p: Preview) -> None:
    now = time.time()
    with db.tx() as conn:
        conn.execute(
            "INSERT INTO previews (id, url, data, created_at, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET data = excluded.data, updated_at = excluded.updated_at",
            (p.id, p.url, db.dumps(to_dict(p)), p.created_at, now),
        )


def load_preview(preview_id: str) -> Preview | None:
    row = db.query_one("SELECT data FROM previews WHERE id = ?", (preview_id,))
    if row is None:
        return None
    return from_dict(Preview, db.loads(row["data"]))


async def create_preview(url: str) -> str:
    """Create a preview, return its id at once; data arrives via SSE (preview:<id>)."""
    raise NotImplementedError


def get_preview(preview_id: str) -> Preview | None:
    """Current preview (memory first, then database)."""
    raise NotImplementedError


async def patch_preview(preview_id: str, patch: dict) -> Preview:
    """Apply user corrections (album fields, selection, names, folder, issue action, cover)."""
    raise NotImplementedError


async def wait_settled(preview_id: str, timeout: float) -> Preview | None:
    """Wait until all metadata sources finished (or timeout); returns the latest preview."""
    raise NotImplementedError


# == T18: cover sources ==

# == T19: chapters, sponsorblock ==
