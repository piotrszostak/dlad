"""Manual script (needs network): record real iTunes Search API answers for T18 tests.

Usage (from the repository root): python -m tests.record.itunes
Writes tests/fixtures/itunes/*.json through app.fetch (no cache). Only the fields the app
reads are kept (no prices, no store links). Never run by pytest.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from app import fetch
from app.metadata import itunes

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "itunes"

# (fixture name, artist, album)
SEARCHES = (
    ("search_ok_computer", "Radiohead", "OK Computer"),
    ("search_empty", "zzqxv nonexistent", "qqzzx"),
)
KEEP = frozenset(
    {"wrapperType", "collectionType", "artistName", "collectionName", "trackCount"}
    | {"artworkUrl60", "artworkUrl100", "releaseDate"}
)


def _strip(data: Any) -> Any:
    results = [{k: v for k, v in r.items() if k in KEEP} for r in data.get("results") or []]
    return {"resultCount": len(results), "results": results}


async def main() -> None:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    for name, artist, album in SEARCHES:
        data = await fetch.get_json(
            itunes.SEARCH_URL, params=itunes.search_params(artist, album), kind="none"
        )
        path = FIXTURES / f"{name}.json"
        path.write_text(json.dumps(_strip(data), ensure_ascii=False, indent=1) + "\n", "utf-8")
        print("saved", path)
    await fetch.aclose()


if __name__ == "__main__":
    asyncio.run(main())
