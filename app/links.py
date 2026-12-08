"""Recognizing YouTube / YouTube Music links (T10)."""

from __future__ import annotations

from dataclasses import dataclass

from app.models import LinkKind


class LinkError(Exception):
    def __init__(self, message_pl: str) -> None:
        super().__init__(message_pl)
        self.message_pl = message_pl


@dataclass
class ParsedLink:
    kind: LinkKind
    url: str  # normalized URL
    video_id: str | None = None
    playlist_id: str | None = None  # list=... (OLAK5uy_... for YT Music albums)
    browse_id: str | None = None  # MPREb_... album browse id
    channel_id: str | None = None  # UC... or @handle


def classify(url: str) -> ParsedLink:
    """Classify a link; raises LinkError for foreign domains or unknown shapes."""
    raise NotImplementedError
