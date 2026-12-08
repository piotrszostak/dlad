"""The server process must never import yt_dlp (CLAUDE.md rule 1)."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_importing_main_does_not_load_yt_dlp() -> None:
    # Fresh interpreter: other tests may already have imported yt_dlp in this process.
    code = (
        "import sys, app.main\n"
        "bad = sorted(m for m in sys.modules if m == 'yt_dlp' or m.startswith('yt_dlp.'))\n"
        "print(','.join(bad))\n"
        "sys.exit(1 if bad else 0)\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120
    )
    assert result.returncode == 0, f"yt_dlp imported: {result.stdout} {result.stderr}"


def test_yt_dlp_imported_only_in_worker_and_naming() -> None:
    allowed = {ROOT / "app" / "naming.py"}
    offenders = []
    for path in (ROOT / "app").rglob("*.py"):
        if path in allowed or (ROOT / "app" / "worker") in path.parents:
            continue
        text = path.read_text(encoding="utf-8")
        if "import yt_dlp" in text or "from yt_dlp" in text:
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == []
