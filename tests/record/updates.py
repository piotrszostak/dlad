"""Manual script (needs network): record the PyPI JSON for yt-dlp for tests/test_updates.py.

Usage (from the repository root): python -m tests.record.updates
Writes tests/fixtures/updates/pypi_yt_dlp.json through app.fetch (no cache). Only the
fields the update check reads are kept (`info` subset, file names); `releases` is dropped
(deprecated in the PyPI JSON API and large). Never run by pytest.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from app import fetch, updates

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "updates"
INFO_KEYS = (
    "name",
    "version",
    "yanked",
    "yanked_reason",
    "requires_python",
    "requires_dist",
    "provides_extra",
)


async def main() -> None:
    data = await fetch.get_json(updates.PYPI_URL, kind="none")
    out = {
        "info": {k: data["info"].get(k) for k in INFO_KEYS},
        "last_serial": data.get("last_serial"),
        "urls": [
            {k: u.get(k) for k in ("filename", "packagetype", "yanked")}
            for u in data.get("urls", [])
        ],
    }
    FIXTURES.mkdir(parents=True, exist_ok=True)
    (FIXTURES / "pypi_yt_dlp.json").write_text(json.dumps(out, indent=1) + "\n", encoding="utf-8")
    await fetch.aclose()
    print(out["info"]["version"], updates.parse_release(out))


if __name__ == "__main__":
    asyncio.run(main())
