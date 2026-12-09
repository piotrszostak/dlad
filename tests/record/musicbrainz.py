"""Manual script (needs network): record real MusicBrainz responses for one album.

Usage: python tests/record/musicbrainz.py NAME "ARTIST" "ALBUM"
Saves into tests/fixtures/musicbrainz/: search_NAME.json, release_<mbid>.json for at most
3 releases from the search and browse_<group mbid>.json for the first release group, i.e.
the same requests app/metadata/musicbrainz.py makes. At most 1 request per second, with a
fixed User-Agent and no personal data. Never run by pytest.

The fixtures used by tests/test_musicbrainz.py are hand-made in the same shape (fictional
albums, ids from uuid5), so the tests do not depend on live data changing.
API: https://musicbrainz.org/doc/MusicBrainz_API (checked 2026-12-09).
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import httpx

OUT = Path(__file__).resolve().parents[1] / "fixtures" / "musicbrainz"
API = "https://musicbrainz.org/ws/2"
USER_AGENT = "dlad/0.1.0 ( fixtures recording )"


def _get(client: httpx.Client, url: str, params: dict[str, Any]) -> Any:
    time.sleep(1.1)  # MusicBrainz: at most one request per second
    resp = client.get(url, params={**params, "fmt": "json"}, timeout=30)
    resp.raise_for_status()
    return resp.json()


def _save(name: str, data: Any) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    text = json.dumps(data, ensure_ascii=False, indent=1) + "\n"
    (OUT / name).write_text(text, encoding="utf-8")
    print("saved", name)


def main(name: str, artist: str, album: str) -> None:
    query = f'release:"{album}" AND artist:"{artist}"'
    with httpx.Client(headers={"User-Agent": USER_AGENT}) as client:
        search = _get(client, f"{API}/release", {"query": query, "limit": 25})
        _save(f"search_{name}.json", search)
        releases = search.get("releases") or []
        for rel in releases[:3]:
            inc = "recordings artist-credits release-groups media"
            _save(
                f"release_{rel['id']}.json",
                _get(client, f"{API}/release/{rel['id']}", {"inc": inc}),
            )
        if releases and releases[0].get("release-group"):
            gid = releases[0]["release-group"]["id"]
            params = {"release-group": gid, "inc": "media", "limit": 100}
            _save(f"browse_{gid}.json", _get(client, f"{API}/release", params))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        sys.exit(__doc__)
    main(*sys.argv[1:])
