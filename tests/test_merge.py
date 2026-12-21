"""Merging basic fields (T14): source priority, track joining, mismatches."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.metadata import deezer, merge, ytmusic
from app.models import MatchResult, ReleaseMeta, Source, TrackMeta

FIX = Path(__file__).resolve().parent / "fixtures"


def _load(*parts: str) -> dict:
    return json.loads((FIX.joinpath(*parts)).read_text("utf-8"))


def yt_ok_computer() -> ReleaseMeta:
    return ytmusic.parse_album(_load("ytmusic", "get_album__MPREb_yXhSI4FCUo6.json"))


def deezer_ok_computer() -> ReleaseMeta:
    return deezer.parse_album(
        _load("deezer", "album_14879699.json"), _load("deezer", "album_14879699_tracks.json")
    )


def track(key: str, title: str, n: int, dur: float | None, **kw: object) -> TrackMeta:
    return TrackMeta(
        key=key,
        video_id="" if ":" in key else key,
        chapter_index=None,
        title=title,
        artist=str(kw.pop("artist", "Band")),
        duration_s=dur,
        track_number=n,
        disc_number=kw.pop("disc", None),  # type: ignore[arg-type]
        mb_recording_id=kw.pop("rec", None),  # type: ignore[arg-type]
    )


def release(tracks: list[TrackMeta], **kw: object) -> ReleaseMeta:
    return ReleaseMeta(
        album=str(kw.get("album", "Album")),
        album_artist=str(kw.get("album_artist", "Band")),
        release_year=kw.get("year"),  # type: ignore[arg-type]
        total_tracks=int(kw.get("total", len(tracks))),  # type: ignore[call-overload]
        total_discs=int(kw.get("discs", 1)),  # type: ignore[call-overload]
        compilation=False,
        mb_release_id=kw.get("mbid"),  # type: ignore[arg-type]
        mb_release_group_id=kw.get("rgid"),  # type: ignore[arg-type]
        tracks=tracks,
        cover_url=kw.get("cover"),  # type: ignore[arg-type]
    )


def match(chosen: Source, status: str = "confident") -> MatchResult:
    return MatchResult(status=status, chosen=chosen, candidates=[], reasons=[])  # type: ignore[arg-type]


YT = release(
    [track("vid1", "One", 1, 200), track("vid2", "Two (Remastered)", 2, 180)],
    album="Album (Remastered)",
    year=2011,
    cover="https://lh3.googleusercontent.com/x=w3000",
)
DZ = release(
    [track("deezer:1", "One", 1, 201, disc=1), track("deezer:2", "Two", 1, 181, disc=2)],
    album="Album",
    year=2009,
    discs=2,
    cover="https://cdn-images.dzcdn.net/x/1000x1000.jpg",
)
MB = release(
    [
        track("mb:a", "One", 1, 199, disc=1, rec="rec-a"),
        track("mb:b", "Two", 1, 180, disc=2, rec="rec-b"),
    ],
    album="Album",
    year=1997,
    discs=2,
    mbid="mbid-1",
    rgid="rg-1",
)


def test_youtube_music_only_keeps_its_data() -> None:
    merged, mismatches = merge.merge({Source.YTMUSIC: YT}, match(Source.YTMUSIC, "not_found"))
    assert merged is not None
    assert merged.album == "Album (Remastered)" and merged.release_year == 2011
    assert [t.key for t in merged.tracks] == ["vid1", "vid2"]
    assert mismatches == []


def test_no_sources() -> None:
    assert merge.merge({}, match(Source.YTMUSIC, "pending")) == (None, [])


def test_musicbrainz_wins_when_chosen() -> None:
    merged, mismatches = merge.merge(
        {Source.YTMUSIC: YT, Source.DEEZER: DZ, Source.MUSICBRAINZ: MB}, match(Source.MUSICBRAINZ)
    )
    assert merged is not None
    assert (merged.album, merged.release_year, merged.total_discs) == ("Album", 1997, 2)
    assert merged.mb_release_id == "mbid-1" and merged.mb_release_group_id == "rg-1"
    # Keys stay the YouTube video ids, titles/numbers/discs/recordings come from MusicBrainz.
    t1, t2 = merged.tracks
    assert (t1.key, t1.video_id, t1.title, t1.disc_number, t1.mb_recording_id) == (
        "vid1",
        "vid1",
        "One",
        1,
        "rec-a",
    )
    assert (t2.key, t2.title, t2.track_number, t2.disc_number) == ("vid2", "Two", 1, 2)
    assert t2.duration_s == 180  # duration of the YouTube audio
    assert merged.cover_url == DZ.cover_url
    fields = {m["field"]: m for m in mismatches if m["track_key"] is None}
    assert fields["album"]["chosen"] == "musicbrainz"
    assert fields["album"]["values"] == {
        "musicbrainz": "Album",
        "deezer": "Album",
        "ytmusic": "Album (Remastered)",
    }
    assert fields["release_year"]["values"]["deezer"] == 2009
    titles = [m for m in mismatches if m["field"] == "title"]
    assert [m["track_key"] for m in titles] == ["vid2"]
    # MusicBrainz has the earliest year (first release): a reissue year is not worth asking.
    assert {m["field"] for m in merge.important(mismatches)} == {"album"}


def test_uncertain_musicbrainz_is_ignored_deezer_wins() -> None:
    merged, mismatches = merge.merge(
        {Source.YTMUSIC: YT, Source.DEEZER: DZ, Source.MUSICBRAINZ: MB},
        match(Source.YTMUSIC, "uncertain"),
    )
    assert merged is not None
    assert (merged.album, merged.release_year, merged.total_discs) == ("Album", 2009, 2)
    assert merged.mb_release_id is None
    # Titles: YT Music (Deezer titles are not used); numbers and discs from Deezer.
    assert [(t.title, t.track_number, t.disc_number) for t in merged.tracks] == [
        ("One", 1, 1),
        ("Two (Remastered)", 1, 2),
    ]
    assert all(t.mb_recording_id is None for t in merged.tracks)
    assert all("musicbrainz" not in m["values"] for m in mismatches)


def test_youtube_track_without_counterpart_is_kept() -> None:
    yt = release(
        [track("v1", "One", 1, 200), track("v2", "Bonus", 2, 300), track("v3", "Two", 3, 180)]
    )
    mb = release(
        [track("mb:a", "One", 1, 200, rec="a"), track("mb:b", "Two", 2, 180, rec="b")], mbid="m"
    )
    merged, _ = merge.merge({Source.YTMUSIC: yt, Source.MUSICBRAINZ: mb}, match(Source.MUSICBRAINZ))
    assert merged is not None
    assert [(t.key, t.title, t.mb_recording_id) for t in merged.tracks] == [
        ("v1", "One", "a"),
        ("v2", "Bonus", None),
        ("v3", "Two", "b"),
    ]


def test_join_by_duration_rejects_wrong_position() -> None:
    yt = release([track("v1", "Intro", 1, 30), track("v2", "Song", 2, 240)])
    other = release(
        [track("deezer:9", "Song", 1, 241), track("deezer:8", "Intro", 2, 31)], album="Album"
    )
    joined = merge.align(yt, other)
    assert joined["v1"].key == "deezer:8" and joined["v2"].key == "deezer:9"


def test_real_fixtures_ok_computer() -> None:
    yt, dz = yt_ok_computer(), deezer_ok_computer()
    merged, mismatches = merge.merge(
        {Source.YTMUSIC: yt, Source.DEEZER: dz}, match(Source.YTMUSIC, "not_found")
    )
    assert merged is not None
    assert merged.album == "OK Computer" and merged.release_year == 1997
    assert len(merged.tracks) == 12
    assert [t.key for t in merged.tracks] == [t.video_id for t in yt.tracks]
    assert [t.track_number for t in merged.tracks] == list(range(1, 13))
    assert all(t.disc_number is None for t in merged.tracks)
    assert merge.important(mismatches) == []


def test_normalize() -> None:
    assert merge.normalize("Łódź – “Live”!") == merge.normalize("łódź live")
    assert merge.normalize(None) == ""


@pytest.mark.parametrize(("mb_year", "asks"), [(1997, False), (2017, False), (2018, True)])
def test_year_issue_only_when_another_source_is_earlier(mb_year: int, asks: bool) -> None:
    mismatch = {
        "field": "release_year",
        "track_key": None,
        "values": {"musicbrainz": mb_year, "deezer": 2017, "ytmusic": None},
        "chosen": "musicbrainz",
    }
    assert bool(merge.important([mismatch])) is asks
    without_mb = {**mismatch, "values": {"deezer": 1997, "ytmusic": 2017}, "chosen": "deezer"}
    assert merge.important([without_mb]) == [without_mb]
