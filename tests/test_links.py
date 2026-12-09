"""Link classification (T10)."""

from __future__ import annotations

import pytest

from app.links import LinkError, classify
from app.models import LinkKind

VID = "dQw4w9WgXcQ"
PL = "PLrAXtmErZgOeiKm4sgNOknGvNjby9efdf"
OLAK = "OLAK5uy_nMr9h2VlS-2PULNz3M3XVXQj_P3C2bqaY"
UC = "UCedvOgsKFzcK3hA5taf3KoQ"


@pytest.mark.parametrize(
    ("url", "music"),
    [
        (f"https://www.youtube.com/watch?v={VID}", False),
        (f"https://youtube.com/watch?v={VID}", False),
        (f"http://m.youtube.com/watch?v={VID}&feature=share", False),
        (f"www.youtube.com/watch?v={VID}", False),
        (f"https://youtu.be/{VID}", False),
        (f"https://youtu.be/{VID}?si=AbCdEf123&t=42", False),
        (f"https://www.youtube.com/watch?v={VID}&t=1m30s&si=xyz", False),
        (f"https://www.youtube.com/shorts/{VID}", False),
        (f"https://www.youtube.com/live/{VID}?si=abc", False),
        (f"https://www.youtube.com/embed/{VID}", False),
        (f"https://music.youtube.com/watch?v={VID}&si=abc", True),
        (f"  https://WWW.YouTube.com/watch?v={VID}  ", False),
    ],
)
def test_video_links(url: str, music: bool) -> None:
    link = classify(url)
    assert link.kind is LinkKind.VIDEO
    assert link.video_id == VID
    host = "music.youtube.com" if music else "www.youtube.com"
    assert link.url == f"https://{host}/watch?v={VID}"


def test_video_with_playlist_is_video() -> None:
    link = classify(f"https://www.youtube.com/watch?v={VID}&list={PL}&index=3&si=x")
    assert link.kind is LinkKind.VIDEO
    assert link.video_id == VID
    assert link.playlist_id == PL
    assert link.url == f"https://www.youtube.com/watch?v={VID}"


def test_youtu_be_with_list_is_video() -> None:
    link = classify(f"https://youtu.be/{VID}?list={PL}")
    assert (link.kind, link.playlist_id) == (LinkKind.VIDEO, PL)


@pytest.mark.parametrize(
    "url",
    [
        f"https://www.youtube.com/playlist?list={PL}",
        f"https://m.youtube.com/playlist?list={PL}&si=abc",
        f"https://www.youtube.com/watch?list={PL}&index=2",
    ],
)
def test_playlists(url: str) -> None:
    link = classify(url)
    assert link.kind is LinkKind.PLAYLIST
    assert link.playlist_id == PL
    assert link.url == f"https://www.youtube.com/playlist?list={PL}"


def test_mix_and_music_playlists() -> None:
    mix = classify(
        "https://www.youtube.com/playlist?list=RDCLAK5uy_kmPRjHDECIcuVwnKsx2Ng7fyNgFKWNJFs"
    )
    assert mix.kind is LinkKind.PLAYLIST
    music = classify(f"https://music.youtube.com/playlist?list={PL}&si=1")
    assert music.kind is LinkKind.PLAYLIST
    assert music.url == f"https://music.youtube.com/playlist?list={PL}"
    vl = classify(f"https://music.youtube.com/browse/VL{PL}")
    assert (vl.kind, vl.playlist_id) == (LinkKind.PLAYLIST, PL)


@pytest.mark.parametrize(
    "url",
    [
        f"https://music.youtube.com/playlist?list={OLAK}",
        f"https://music.youtube.com/playlist?list={OLAK}&si=abcdef",
        f"https://www.youtube.com/playlist?list={OLAK}",
    ],
)
def test_album_playlist(url: str) -> None:
    link = classify(url)
    assert link.kind is LinkKind.YTM_ALBUM
    assert link.playlist_id == OLAK
    assert link.browse_id is None
    assert link.url == f"https://music.youtube.com/playlist?list={OLAK}"


def test_album_browse() -> None:
    link = classify("https://music.youtube.com/browse/MPREb_4pL8gzRtw1p?si=x")
    assert link.kind is LinkKind.YTM_ALBUM
    assert link.browse_id == "MPREb_4pL8gzRtw1p"
    assert link.url == "https://music.youtube.com/browse/MPREb_4pL8gzRtw1p"


@pytest.mark.parametrize(
    ("url", "channel_id", "normalized"),
    [
        (f"https://www.youtube.com/channel/{UC}", UC, f"https://www.youtube.com/channel/{UC}"),
        (f"https://www.youtube.com/channel/{UC}/videos", UC, None),
        (f"https://music.youtube.com/channel/{UC}", UC, f"https://music.youtube.com/channel/{UC}"),
        (f"https://music.youtube.com/browse/{UC}", UC, None),
        ("https://www.youtube.com/@eminem", "@eminem", "https://www.youtube.com/@eminem"),
        ("https://m.youtube.com/@eminem/releases?si=x", "@eminem", None),
        ("https://www.youtube.com/@Kult%C3%B3wka", "@Kultówka", None),
        ("https://www.youtube.com/c/EminemMusic", "c/EminemMusic", None),
        ("https://www.youtube.com/user/EminemVEVO/videos", "user/EminemVEVO", None),
    ],
)
def test_channels(url: str, channel_id: str, normalized: str | None) -> None:
    link = classify(url)
    assert link.kind is LinkKind.CHANNEL
    assert link.channel_id == channel_id
    if normalized:
        assert link.url == normalized


@pytest.mark.parametrize(
    "url",
    [
        f"https://vimeo.com/{VID}",
        f"https://youtube.com.evil.example/watch?v={VID}",
        f"https://www.youtube.com@evil.example/watch?v={VID}",
        f"https://notyoutube.com/watch?v={VID}",
        f"ftp://www.youtube.com/watch?v={VID}",
        f"https://www.youtube.com:8080/watch?v={VID}",
        "https://soundcloud.com/artist/track",
    ],
)
def test_foreign_domain(url: str) -> None:
    with pytest.raises(LinkError) as err:
        classify(url)
    assert "youtube.com" in err.value.message_pl


@pytest.mark.parametrize(
    "url",
    [
        "https://www.youtube.com/",
        "https://www.youtube.com/watch?v=short",
        "https://www.youtube.com/feed/subscriptions",
        "https://youtu.be/",
        "https://music.youtube.com/browse/FEmusic_home",
        f"https://www.youtube.com/channel/{UC}/videos/extra",
        "https://www.youtube.com/playlist",
    ],
)
def test_unknown_shapes(url: str) -> None:
    with pytest.raises(LinkError) as err:
        classify(url)
    assert err.value.message_pl.startswith("Nie rozpoznano")


def test_empty() -> None:
    with pytest.raises(LinkError):
        classify("   ")
