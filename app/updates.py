"""yt-dlp update check and install (T22, priority P)."""

from __future__ import annotations


async def check() -> dict:
    raise NotImplementedError


async def install() -> dict:
    raise NotImplementedError
