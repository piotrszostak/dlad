"""Manual script (needs network): record real Deezer API responses for tests/test_deezer.py.

Usage (from the repository root): python -m tests.record.deezer
Writes tests/fixtures/deezer/*.json through app.fetch (no cache). Signed preview links
and share links are dropped, everything else is kept as Deezer returned it.
Never run by pytest.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from app import fetch
from app.metadata import deezer

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "deezer"

# (fixture name, artist, album) for searches; then albums fetched with their track lists.
SEARCHES = (
    ("search_the_wall", "Pink Floyd", "The Wall"),
    ("search_ok_computer", "Radiohead", "OK Computer"),
    ("search_shrek_2", "Various Artists", "Shrek 2"),
    ("search_empty", "zzqxv nonexistent", "qqzzx"),
)
# (fixture name, artist, album) for the plain fallback search (artist filter finds nothing).
PLAIN_SEARCHES = (("search_plain_eminem_revival", "Eminem", "Revival"),)
ALBUMS = ("12114248", "14879699", "15801622", "53227232")
DROP_KEYS = frozenset({"preview", "share"})


def _strip(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _strip(v) for k, v in value.items() if k not in DROP_KEYS}
    if isinstance(value, list):
        return [_strip(v) for v in value]
    return value


def _save(name: str, data: Any) -> None:
    path = FIXTURES / f"{name}.json"
    path.write_text(json.dumps(_strip(data), ensure_ascii=False, indent=1) + "\n", "utf-8")
    print("saved", path)


async def main() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for name, artist, album in SEARCHES:
        params = deezer.search_params(artist, album)
        _save(name, await fetch.get_json(deezer.SEARCH_URL, params=params, kind="none"))
    for name, artist, album in PLAIN_SEARCHES:
        params = deezer.plain_search_params(artist, album)
        _save(name, await fetch.get_json(deezer.SEARCH_URL, params=params, kind="none"))
    for album_id in ALBUMS:
        _save(f"album_{album_id}", await fetch.get_json(deezer.album_url(album_id), kind="none"))
        _save(
            f"album_{album_id}_tracks",
            await fetch.get_json(
                deezer.tracks_url(album_id), params=deezer.TRACKS_PARAMS, kind="none"
            ),
        )
    await fetch.aclose()


if __name__ == "__main__":
    asyncio.run(main())
