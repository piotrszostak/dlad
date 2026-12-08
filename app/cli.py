"""Simple command for testing without the UI (T13): python -m app.cli download <url> [--format]."""

from __future__ import annotations

import sys


def main(argv: list[str] | None = None) -> int:
    print("Jeszcze niedostępne (T13).", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
