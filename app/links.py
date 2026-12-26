"""Recognizing YouTube / YouTube Music links (T10).

Decision: a link with `v=` is always a VIDEO, also when it carries `list=`
(watch?v=X&list=PL... plays one video of a playlist; the playlist id is kept in
`ParsedLink.playlist_id` for information only). Tracking parameters
(si=, t=, index=, pp=, feature=...) are dropped from the normalized URL.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import parse_qs, unquote, urlsplit

from app.i18n import N_, tr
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
    channel_id: str | None = None  # UC... or @handle (also "c/<name>", "user/<name>")


YOUTUBE_HOSTS = frozenset({"youtube.com", "www.youtube.com", "m.youtube.com"})
MUSIC_HOST = "music.youtube.com"
SHORT_HOSTS = frozenset({"youtu.be", "www.youtu.be"})

_VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
_LIST_ID = re.compile(r"[A-Za-z0-9_-]{2,64}")
_BROWSE_ALBUM = re.compile(r"MPREb_[A-Za-z0-9_-]+")
_CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")
_HANDLE = re.compile(r"@[\w.·-]{1,100}")
_LEGACY_NAME = re.compile(r"[\w.-]{1,100}")
_VIDEO_PATH_PREFIXES = ("shorts", "live", "embed", "v", "e")
_CHANNEL_SUBPAGES = frozenset(
    {"", "featured", "videos", "shorts", "streams", "playlists", "releases", "community", "about"}
)
ALBUM_PLAYLIST_PREFIX = "OLAK5uy_"

ERR_EMPTY = N_("Wklej link do YouTube albo YouTube Music.")
ERR_FOREIGN = N_(
    "Obsługiwane są tylko linki z YouTube i YouTube Music "
    "(youtube.com, music.youtube.com, youtu.be)."
)
ERR_UNKNOWN = N_(
    "Nie rozpoznano tego linku. Wklej link do albumu, playlisty, filmu albo kanału "
    "z YouTube lub YouTube Music."
)


def classify(url: str) -> ParsedLink:
    """Classify a link; raises LinkError for foreign domains or unknown shapes."""
    text = (url or "").strip()
    if not text:
        raise LinkError(tr(ERR_EMPTY))
    if "://" not in text:
        text = "https://" + text
    try:
        parts = urlsplit(text)
        host = (parts.hostname or "").lower().rstrip(".")
        port = parts.port
    except ValueError as exc:
        raise LinkError(tr(ERR_UNKNOWN)) from exc
    if parts.scheme.lower() not in ("http", "https") or parts.username or parts.password:
        raise LinkError(tr(ERR_FOREIGN))
    if port not in (None, 80, 443):
        raise LinkError(tr(ERR_FOREIGN))
    query = parse_qs(parts.query)
    segments = [unquote(s) for s in parts.path.split("/") if s]

    if host in SHORT_HOSTS:
        if segments and _VIDEO_ID.fullmatch(segments[0]):
            return _video(segments[0], music=False, playlist_id=_param(query, "list", _LIST_ID))
        raise LinkError(tr(ERR_UNKNOWN))
    if host == MUSIC_HOST:
        return _classify_path(segments, query, music=True)
    if host in YOUTUBE_HOSTS:
        return _classify_path(segments, query, music=False)
    raise LinkError(tr(ERR_FOREIGN))


def _param(query: dict[str, list[str]], name: str, pattern: re.Pattern[str]) -> str | None:
    values = query.get(name)
    if not values:
        return None
    value = values[0].strip()
    return value if pattern.fullmatch(value) else None


def _base(music: bool) -> str:
    return f"https://{MUSIC_HOST}" if music else "https://www.youtube.com"


def _video(video_id: str, *, music: bool, playlist_id: str | None = None) -> ParsedLink:
    return ParsedLink(
        kind=LinkKind.VIDEO,
        url=f"{_base(music)}/watch?v={video_id}",
        video_id=video_id,
        playlist_id=playlist_id,
    )


def _playlist(list_id: str, *, music: bool) -> ParsedLink:
    if list_id.startswith(ALBUM_PLAYLIST_PREFIX):
        return ParsedLink(
            kind=LinkKind.YTM_ALBUM,
            url=f"https://{MUSIC_HOST}/playlist?list={list_id}",
            playlist_id=list_id,
        )
    return ParsedLink(
        kind=LinkKind.PLAYLIST,
        url=f"{_base(music)}/playlist?list={list_id}",
        playlist_id=list_id,
    )


def _channel(channel_id: str, path: str, *, music: bool) -> ParsedLink:
    return ParsedLink(kind=LinkKind.CHANNEL, url=f"{_base(music)}/{path}", channel_id=channel_id)


def _classify_path(segments: list[str], query: dict[str, list[str]], *, music: bool) -> ParsedLink:
    head = segments[0] if segments else ""
    rest = segments[1:]
    video_id = _param(query, "v", _VIDEO_ID)
    list_id = _param(query, "list", _LIST_ID)

    if head in ("watch", ""):
        if video_id:
            return _video(video_id, music=music, playlist_id=list_id)
        if list_id:
            return _playlist(list_id, music=music)
        raise LinkError(tr(ERR_UNKNOWN))
    if head == "playlist" and list_id:
        return _playlist(list_id, music=music)
    if head in _VIDEO_PATH_PREFIXES and rest and _VIDEO_ID.fullmatch(rest[0]):
        return _video(rest[0], music=music, playlist_id=list_id)
    if head == "browse" and rest:
        browse_id = rest[0]
        if _BROWSE_ALBUM.fullmatch(browse_id):
            return ParsedLink(
                kind=LinkKind.YTM_ALBUM,
                url=f"https://{MUSIC_HOST}/browse/{browse_id}",
                browse_id=browse_id,
            )
        if browse_id.startswith("VL") and _LIST_ID.fullmatch(browse_id[2:]):
            return _playlist(browse_id[2:], music=music)
        if _CHANNEL_ID.fullmatch(browse_id):
            return _channel(browse_id, f"channel/{browse_id}", music=music)
        raise LinkError(tr(ERR_UNKNOWN))
    if _is_channel_tail(rest[1:] if head in ("channel", "c", "user") else rest):
        if head == "channel" and rest and _CHANNEL_ID.fullmatch(rest[0]):
            return _channel(rest[0], f"channel/{rest[0]}", music=music)
        if head.startswith("@") and _HANDLE.fullmatch(head):
            return _channel(head, head, music=music)
        if head in ("c", "user") and rest and _LEGACY_NAME.fullmatch(rest[0]):
            return _channel(f"{head}/{rest[0]}", f"{head}/{rest[0]}", music=music)
    raise LinkError(tr(ERR_UNKNOWN))


def _is_channel_tail(tail: list[str]) -> bool:
    """A channel link may end with a tab such as /videos or /releases."""
    return len(tail) <= 1 and (not tail or tail[0].lower() in _CHANNEL_SUBPAGES)
