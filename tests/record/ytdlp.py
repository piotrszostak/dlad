"""Manual script (needs network): refresh format-list fixtures for T09 tests.

Usage: python tests/record/ytdlp.py NAME URL [NAME URL]
Runs a full yt-dlp extraction (no download) of at most 2 videos and writes
tests/fixtures/ytdlp/formats_<NAME>.json with the format list only. Stream URLs
are shortened to domain + ID so no signatures land in the repository.
Never run by pytest.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from app.worker.download import redact  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "ytdlp"
KEEP = (
    "format_id",
    "format_note",
    "ext",
    "acodec",
    "vcodec",
    "abr",
    "asr",
    "audio_channels",
    "audio_ext",
    "video_ext",
    "protocol",
    "quality",
    "container",
    "filesize",
    "width",
    "height",
    "fps",
    "language",
    "source_preference",
)


def record(name: str, url: str) -> Path:
    import yt_dlp

    with yt_dlp.YoutubeDL({"quiet": True, "skip_download": True, "noplaylist": True}) as ydl:
        info = ydl.sanitize_info(ydl.extract_info(url, download=False))
    formats = []
    for fmt in info.get("formats") or []:
        item = {k: fmt[k] for k in KEEP if fmt.get(k) is not None}
        if fmt.get("url"):
            item["url"] = redact(fmt["url"])
        formats.append(item)
    data = {
        "_note": f"Recorded with yt-dlp {yt_dlp.version.__version__} by tests/record/ytdlp.py.",
        "id": info.get("id"),
        "title": info.get("title"),
        "extractor_key": info.get("extractor_key"),
        "duration": info.get("duration"),
        "_format_sort_fields": info.get("_format_sort_fields"),
        "formats": formats,
    }
    out = FIXTURES / f"formats_{name}.json"
    out.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return out


def main(argv: list[str]) -> int:
    if len(argv) not in (2, 4):
        print(__doc__)
        return 2
    for i in range(0, len(argv), 2):
        print(record(argv[i], argv[i + 1]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
