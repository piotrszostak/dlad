"""Manual script (needs network): measure how fast the link preview appears.

Usage (from the repository root, with the project's virtualenv):

    .venv/bin/python -m tests.record.bench_preview [--repeat N] [--timeout S] [URL ...]

Without URLs it uses three real links: an album, an album whose Deezer match needs the
plain search, and a music video. For every run it prints the time (seconds since the
preview was created) of three moments, the same ones the screen shows:

- basic: the track list and the target file names are there (YouTube Music only);
- cover: a cover is chosen;
- full:  no source is pending any more (YouTube Music, Deezer, MusicBrainz; extra covers
  from other sources may still arrive a little later).

Targets from PROMPT.md "Wydajność": basic in 2-3 s (limit checked here: 3 s), full within
10 s. The exit code is 1 when a run misses a target or fails, 0 otherwise. The first run of
a link has an empty cache; with --repeat 2 the second run shows the warm-cache time.

Everything happens in a temporary folder (XDG_* variables and a config.toml with its own
library), never in your real library or data. The script uses the real network and is
not a pytest test: its name does not match test_*.py, so pytest does not collect it.
Run it from a normal shell, not from a sandbox without network access.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_LINKS = [
    # Radiohead - OK Computer (album; YouTube Music lists 3 tracks as videos)
    "https://music.youtube.com/browse/MPREb_yXhSI4FCUo6",
    # Eminem - Revival (19 tracks, guests; Deezer finds it only by plain search)
    "https://music.youtube.com/browse/MPREb_4pL8gzRtw1p",
    # Radiohead - Paranoid Android (music video; one full extraction by yt-dlp)
    "https://www.youtube.com/watch?v=fHiGbolFFGw",
]
BASIC_LIMIT_S = 3.0  # PROMPT.md: basic preview in 2-3 s
FULL_LIMIT_S = 10.0  # PROMPT.md: full preview (with MusicBrainz) up to 10 s
POLL_S = 0.02


@dataclass
class Run:
    url: str
    title: str = ""
    tracks: int = 0
    basic: float | None = None
    cover: float | None = None
    full: float | None = None
    sources: dict[str, float] = field(default_factory=dict)  # source -> time it stopped pending
    states: dict[str, str] = field(default_factory=dict)
    error: str = ""

    def ok(self) -> bool:
        return (
            not self.error
            and self.basic is not None
            and self.basic <= BASIC_LIMIT_S
            and self.full is not None
            and self.full <= FULL_LIMIT_S
        )


def _fmt(value: float | None) -> str:
    return "-" if value is None else f"{value:5.2f} s"


async def measure(url: str, timeout: float) -> Run:
    # Imported here: app.config reads the XDG variables, which main() sets first.
    from app import preview

    run = Run(url=url)
    started = time.monotonic()
    try:
        preview_id = await preview.create_preview(url)
    except Exception as exc:  # link rejected before any request: report, do not hide
        run.error = f"{type(exc).__name__}: {exc}"
        return run
    while True:
        now = time.monotonic() - started
        p = preview.get_preview(preview_id)
        if p is not None:
            if run.basic is None and p.tracks and p.paths:
                run.basic = now
                run.tracks = len(p.tracks)
            if run.cover is None and p.chosen_cover:
                run.cover = now
            for source, state in p.source_status.items():
                if state != "pending":
                    run.sources.setdefault(source.value, now)
                    run.states[source.value] = state
            if p.release is not None:
                run.title = f"{p.release.album_artist} - {p.release.album}"
            elif p.playlist_name:
                run.title = p.playlist_name
            if run.basic is not None and all(s != "pending" for s in p.source_status.values()):
                run.full = now
                return run
        if now > timeout:
            run.error = f"timeout after {timeout:.0f} s"
            return run
        await asyncio.sleep(POLL_S)


def print_run(index: int, repeat: int, run: Run) -> None:
    label = "cold cache" if index == 0 else "warm cache"
    print(f"\n{run.url}  ({label}, run {index + 1}/{repeat})")
    if run.title:
        print(f"  {run.title}, {run.tracks} tracks")
    print(f"  basic {_fmt(run.basic)}   cover {_fmt(run.cover)}   full {_fmt(run.full)}")
    if run.sources:
        parts = [
            f"{name} {when:.2f} s ({run.states[name]})"
            for name, when in sorted(run.sources.items(), key=lambda kv: kv[1])
        ]
        print("  sources: " + ", ".join(parts))
    if run.error:
        print(f"  ERROR: {run.error}")
    elif not run.ok():
        print(f"  MISSED: basic <= {BASIC_LIMIT_S:.0f} s, full <= {FULL_LIMIT_S:.0f} s expected")
    else:
        print("  OK")


async def bench(urls: list[str], repeat: int, timeout: float) -> int:
    from app import db, fetch, pool

    db.init()
    await pool.startup()
    failures = 0
    try:
        for url in urls:
            for i in range(repeat):
                run = await measure(url, timeout)
                print_run(i, repeat, run)
                if not run.ok():
                    failures += 1
    finally:
        await pool.shutdown()
        await fetch.aclose()
    print(f"\n{len(urls) * repeat - failures} of {len(urls) * repeat} runs within the targets.")
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Measure link preview time (real network).")
    parser.add_argument("urls", nargs="*", help="links to measure (default: three built-in ones)")
    parser.add_argument("--repeat", type=int, default=1, help="runs per link (2+ shows warm cache)")
    parser.add_argument("--timeout", type=float, default=60.0, help="give up after S seconds")
    args = parser.parse_args(argv)
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")

    with tempfile.TemporaryDirectory(prefix="dlad-bench-") as tmp:
        root = Path(tmp)
        (root / "cfg" / "dlad").mkdir(parents=True)
        (root / "lib").mkdir()
        (root / "cfg" / "dlad" / "config.toml").write_text(
            f'library = "{root / "lib"}"\n', encoding="utf-8"
        )
        os.environ["XDG_CONFIG_HOME"] = str(root / "cfg")
        os.environ["XDG_DATA_HOME"] = str(root / "data")
        os.environ["XDG_CACHE_HOME"] = str(root / "cache")
        print(f"Temporary folder: {root} (removed at the end)")
        return asyncio.run(bench(args.urls or DEFAULT_LINKS, args.repeat, args.timeout))


if __name__ == "__main__":
    sys.exit(main())
