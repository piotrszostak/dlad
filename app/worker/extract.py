"""yt-dlp extraction (T09; chapters/channels hooks for T19). Worker processes only."""

from __future__ import annotations

from collections.abc import Callable


def extract_flat(payload: dict, emit: Callable[[dict], None]) -> dict:
    raise NotImplementedError


def extract_full(payload: dict, emit: Callable[[dict], None]) -> dict:
    raise NotImplementedError


# == T19: channels ==
def channel_list(payload: dict, emit: Callable[[dict], None]) -> dict:
    raise NotImplementedError
