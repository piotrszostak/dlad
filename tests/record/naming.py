"""Manual script (needs network): collect real hard titles for naming tests.

Usage: python tests/record/naming.py URL [URL ...]
Runs `yt-dlp --dump-json --flat-playlist` for each URL and merges titles, artists
and uploaders that contain characters needing cleanup into
tests/fixtures/naming/hard_titles.json. Never run by pytest.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "naming" / "hard_titles.json"
INTERESTING = set('/\\:*?"<>|.') | {"\t", "\n"}


def _is_hard(text: str) -> bool:
    return (
        bool(set(text) & INTERESTING)
        or len(text.encode("utf-8")) > 100
        or any(ord(c) > 0xFFFF for c in text)
        or text != text.strip()
    )


def collect(url: str) -> list[str]:
    result = subprocess.run(
        [sys.executable, "-m", "yt_dlp", "--dump-json", "--flat-playlist", "--", url],
        capture_output=True,
        text=True,
        timeout=300,
        check=True,
    )
    found: list[str] = []
    for line in result.stdout.splitlines():
        info = json.loads(line)
        for key in ("title", "track", "artist", "album", "uploader", "channel"):
            value = info.get(key)
            if isinstance(value, str) and _is_hard(value):
                found.append(value)
    return found


def main(urls: list[str]) -> None:
    data = json.loads(FIXTURE.read_text(encoding="utf-8"))
    titles: list[str] = data["titles"]
    for url in urls:
        for text in collect(url):
            if text not in titles:
                titles.append(text)
    data["source"] = "hand-written + tests/record/naming.py"
    FIXTURE.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"{len(titles)} tytułów w {FIXTURE}")


if __name__ == "__main__":
    main(sys.argv[1:])
