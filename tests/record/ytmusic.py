"""Manual script (needs network): record ytmusicapi responses for tests/test_ytmusic.py.

Usage: python tests/record/ytmusic.py
Runs a handful of ytmusicapi calls (one single-disc album, one album with a guest,
one compilation, one search with a live version, one watch playlist) and writes the
raw results to tests/fixtures/ytmusic/<method>__<arg>.json. Bulky fields the app
never reads (feedback tokens, descriptions, recommendations) are dropped.
Never run by pytest. Hand-made fixtures in the same folder (not overwritten):
search_songs__Eminem_Walk_On_Water.json, get_watch_playlist__JrIoKNaM-8w.json.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

from ytmusicapi import YTMusic

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ytmusic"
DROP_KEYS = {
    "feedbackTokens",
    "listenAgainFeedbackTokens",
    "description",
    "descriptionRuns",
    "related_recommendations",
    "other_versions",
    "related",
    "lyrics",
}

# (album search query, expected artist) -> recorded album
ALBUM_QUERIES = [
    "Radiohead OK Computer",  # single-disc album
    "Eminem Revival",  # tracks with guests ("feat. Beyoncé")
    "Bravo Hits 100",  # compilation (Various Artists)
]
SONG_SEARCHES = ["Nirvana Come As You Are"]  # has the MTV Unplugged live version
# Song searches whose result albums are recorded too: the single (type "Single") and the
# studio album (type "Album") carry the same song.
SONG_SEARCHES_WITH_ALBUMS = {"Radiohead Paranoid Android": "MPREb_qcBQFrhPGhz MPREb_b9Yfli6Cg79"}
WATCH_VIDEOS = ["vabnZ9-ex7o"]  # Nirvana - Come As You Are (official music video)


def fixture_name(method: str, arg: str) -> str:
    slug = re.sub(r"[^A-Za-z0-9_-]+", "_", arg).strip("_")
    return f"{method}__{slug}.json"


def strip(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: strip(v) for k, v in value.items() if k not in DROP_KEYS}
    if isinstance(value, list):
        return [strip(v) for v in value]
    return value


def save(method: str, arg: str, data: Any) -> None:
    path = FIXTURES / fixture_name(method, arg)
    path.write_text(json.dumps(strip(data), ensure_ascii=False, indent=1) + "\n", "utf-8")
    print("saved", path.name)


def record_song_albums(yt: YTMusic) -> None:
    for query, album_ids in SONG_SEARCHES_WITH_ALBUMS.items():
        save("search_songs", query, yt.search(query, filter="songs", limit=20))
        for album_id in album_ids.split():
            save("get_album", album_id, yt.get_album(album_id))


def main() -> int:
    FIXTURES.mkdir(parents=True, exist_ok=True)
    yt = YTMusic(language="en")
    for query in ALBUM_QUERIES:
        hits = yt.search(query, filter="albums", limit=5)
        if not hits:
            print("no album for", query, file=sys.stderr)
            continue
        album = yt.get_album(hits[0]["browseId"])
        save("get_album", hits[0]["browseId"], album)
        playlist_id = album.get("audioPlaylistId")
        if playlist_id:
            save("get_album_browse_id", playlist_id, yt.get_album_browse_id(playlist_id))
    for query in SONG_SEARCHES:
        save("search_songs", query, yt.search(query, filter="songs", limit=20))
    record_song_albums(yt)
    for video_id in WATCH_VIDEOS:
        watch = yt.get_watch_playlist(videoId=video_id, limit=1)
        watch["tracks"] = watch.get("tracks", [])[:1]
        save("get_watch_playlist", video_id, watch)
        track = watch["tracks"][0] if watch["tracks"] else {}
        album_id = (track.get("album") or {}).get("id") or (
            (track.get("counterpart") or {}).get("album") or {}
        ).get("id")
        if album_id:
            save("get_album", album_id, yt.get_album(album_id))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
