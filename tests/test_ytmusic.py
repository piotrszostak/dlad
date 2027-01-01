"""YouTube Music metadata (T10). No network: a fake client reads tests/fixtures/ytmusic."""

from __future__ import annotations

import asyncio
import copy
import json
import re
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import pytest
from ytmusicapi.mixins.browsing import BrowsingMixin

from app import config
from app.links import classify
from app.metadata import ytmusic
from app.models import AudioOrigin, LinkKind

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ytmusic"

OK_COMPUTER = "MPREb_yXhSI4FCUo6"
OK_COMPUTER_OLAK = "OLAK5uy_nc6afxSnmK8OFML8dF9q_0D1MBMXsGnL4"
REVIVAL = "MPREb_4pL8gzRtw1p"
COMPILATION = "MPREb_vpcKDWEsVjw"
SHADE = "MPREb_NLW2nn1u20j"


def _fixture_name(method: str, arg: str) -> str:
    # Same naming as tests/record/ytmusic.py.
    return f"{method}__{re.sub(r'[^A-Za-z0-9_-]+', '_', arg).strip('_')}.json"


class FakeYTMusic:
    """Stands in for ytmusicapi.YTMusic; missing fixtures behave like network errors.

    Fixture lookup ignores case, like YouTube Music search does.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, str]] = []

    def _load(self, method: str, arg: str) -> Any:
        self.calls.append((method, arg))
        name = _fixture_name(method, arg).lower()
        path = next((p for p in FIXTURES.iterdir() if p.name.lower() == name), None)
        if path is None:
            raise ConnectionError(f"no fixture {name}")
        return json.loads(path.read_text("utf-8"))

    def get_album(self, browseId: str) -> dict[str, Any]:  # noqa: N803 (ytmusicapi name)
        return self._load("get_album", browseId)

    def get_album_browse_id(self, audioPlaylistId: str) -> str | None:  # noqa: N803
        return self._load("get_album_browse_id", audioPlaylistId)

    def search(self, query: str, filter: str | None = None, limit: int = 20) -> list[dict]:
        try:
            return self._load(f"search_{filter}", query)
        except ConnectionError:
            return []

    def get_watch_playlist(self, videoId: str, limit: int = 25) -> dict[str, Any]:  # noqa: N803
        try:
            return self._load("get_watch_playlist", videoId)
        except ConnectionError:
            return {"tracks": [], "playlistId": None}


@pytest.fixture
def fake(database: config.Config) -> Iterator[FakeYTMusic]:
    client = FakeYTMusic()
    ytmusic.set_client(client)
    yield client
    ytmusic.set_client(None)


def run(coro: Any) -> Any:
    return asyncio.run(coro)


# ------------------------------------------------------------------ album


def test_single_disc_album_from_browse_link(fake: FakeYTMusic) -> None:
    rel = run(ytmusic.album(classify(f"https://music.youtube.com/browse/{OK_COMPUTER}")))
    assert rel.album == "OK Computer"
    assert rel.album_artist == "Radiohead"
    assert rel.release_year == 1997
    assert (rel.total_tracks, rel.total_discs, rel.compilation) == (12, 1, False)
    assert [t.track_number for t in rel.tracks] == list(range(1, 13))
    first = rel.tracks[0]
    assert (first.key, first.video_id, first.title, first.artist) == (
        "jNY_wLukVW0",
        "jNY_wLukVW0",
        "Airbag",
        "Radiohead",
    )
    assert first.duration_s == 288
    assert first.disc_number is None
    assert first.origin is AudioOrigin.OFFICIAL
    assert rel.cover_url is not None
    assert rel.cover_url.startswith("https://yt3.googleusercontent.com/")
    assert rel.cover_url.endswith("=w3000-h3000-l90-rj")


def test_album_music_video_tracks_are_not_official_audio() -> None:
    data = json.loads((FIXTURES / _fixture_name("get_album", OK_COMPUTER)).read_text("utf-8"))
    rel = ytmusic.parse_album(data)
    videos = [(t.track_number, t.title) for t in rel.tracks if t.origin is AudioOrigin.VIDEO]
    assert videos == [(2, "Paranoid Android"), (6, "Karma Police"), (10, "No Surprises")]
    paranoid = rel.tracks[1]
    assert (paranoid.key, paranoid.video_id) == ("fHiGbolFFGw", "fHiGbolFFGw")
    # A user video counts as a video too; no videoType at all keeps the official audio.
    data["tracks"][0]["videoType"] = "MUSIC_VIDEO_TYPE_UGC"
    data["tracks"][2].pop("videoType")
    rel = ytmusic.parse_album(data)
    assert rel.tracks[0].origin is AudioOrigin.VIDEO
    assert rel.tracks[2].origin is AudioOrigin.OFFICIAL


def _shade(kind: str) -> dict[str, Any]:
    return json.loads((FIXTURES / _fixture_name(kind, SHADE)).read_text("utf-8"))


def test_topic_channel_tracks_are_official_audio() -> None:
    # Recorded 2027-01-01: now and then YouTube Music describes 10 tracks of an album as user
    # videos of the "<artist> - Topic" channel, which only holds official audio.
    rel = ytmusic.parse_album(_shade("get_album_reduced"))
    assert [t.track_number for t in rel.tracks] == list(range(1, 13))
    assert {t.artist for t in rel.tracks} == {"Josh Woodward"}
    videos = [(t.track_number, t.title) for t in rel.tracks if t.origin is AudioOrigin.VIDEO]
    assert videos == [(7, "The Rival Within")]  # a real music video stays a video


def _album_answers(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch, *answers: dict[str, Any] | Exception
) -> list[str]:
    """Make get_album give `answers` in turn (then fail the test); returns the asked ids."""
    asked: list[str] = []

    def get_album(browse_id: str) -> dict[str, Any]:
        asked.append(browse_id)
        answer = answers[len(asked) - 1]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr(fake, "get_album", get_album)
    return asked


def test_reduced_album_answer_is_asked_again(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch
) -> None:
    full = _shade("get_album")
    asked = _album_answers(fake, monkeypatch, _shade("get_album_reduced"), full)
    link = classify(f"https://music.youtube.com/browse/{SHADE}")
    assert run(ytmusic.album(link)) == ytmusic.parse_album(full)
    # The full answer is the cached one.
    assert run(ytmusic.album(link)) == ytmusic.parse_album(full)
    assert asked == [SHADE, SHADE]


@pytest.mark.parametrize("second", ["reduced", "error"])
def test_reduced_album_answer_is_used_when_the_second_is_no_better(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch, second: str
) -> None:
    reduced = _shade("get_album_reduced")
    again = reduced if second == "reduced" else ConnectionError("offline")
    asked = _album_answers(fake, monkeypatch, reduced, again)
    rel = run(ytmusic.album(classify(f"https://music.youtube.com/browse/{SHADE}")))
    assert rel == ytmusic.parse_album(reduced)
    assert asked == [SHADE, SHADE]


def _empty_answer_error() -> Exception:
    """What ytmusicapi raises for an empty answer recorded 2027-01-01 (no "contents" in it)."""
    path = FIXTURES / f"browse_empty__{OK_COMPUTER}.json"
    empty = json.loads(path.read_text("utf-8"))
    client = SimpleNamespace(_send_request=lambda endpoint, body: empty)
    with pytest.raises(LookupError, match="contents") as err:
        BrowsingMixin.get_album(cast(Any, client), OK_COMPUTER)
    return err.value


def test_empty_album_answer_is_asked_again(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch
) -> None:
    full = fake.get_album(OK_COMPUTER)
    asked = _album_answers(fake, monkeypatch, _empty_answer_error(), full)
    link = classify(f"https://music.youtube.com/browse/{OK_COMPUTER}")
    assert run(ytmusic.album(link)) == ytmusic.parse_album(full)
    # The full answer is the cached one.
    assert run(ytmusic.album(link)) == ytmusic.parse_album(full)
    assert asked == [OK_COMPUTER, OK_COMPUTER]


@pytest.mark.parametrize("second", ["empty", "offline"])
def test_empty_album_answer_is_asked_again_only_once(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch, second: str
) -> None:
    again = _empty_answer_error() if second == "empty" else ConnectionError("offline")
    asked = _album_answers(fake, monkeypatch, _empty_answer_error(), again)
    with pytest.raises(ytmusic.YTMusicError) as err:
        run(ytmusic.album(classify(f"https://music.youtube.com/browse/{OK_COMPUTER}")))
    assert err.value.message_pl == "YouTube Music nie odpowiedział poprawnie."
    assert asked == [OK_COMPUTER, OK_COMPUTER]


def test_album_is_not_asked_again_without_network(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked = _album_answers(fake, monkeypatch, ConnectionError("offline"))
    with pytest.raises(ytmusic.YTMusicError):
        run(ytmusic.album(classify(f"https://music.youtube.com/browse/{OK_COMPUTER}")))
    assert asked == [OK_COMPUTER]


def test_album_from_olak_playlist_link(fake: FakeYTMusic) -> None:
    link = classify(f"https://music.youtube.com/playlist?list={OK_COMPUTER_OLAK}&si=x")
    assert link.kind is LinkKind.YTM_ALBUM
    rel = run(ytmusic.album(link))
    assert rel.album == "OK Computer"
    assert fake.calls[0] == ("get_album_browse_id", OK_COMPUTER_OLAK)


def test_album_with_guests_keeps_album_artist(fake: FakeYTMusic) -> None:
    rel = run(ytmusic.album(classify(f"https://music.youtube.com/browse/{REVIVAL}")))
    assert rel.album_artist == "Eminem"
    assert rel.compilation is False
    assert rel.tracks[0].title == "Walk On Water (feat. Beyoncé)"
    assert rel.total_tracks == 19


def test_compilation_gets_various_artists(fake: FakeYTMusic) -> None:
    rel = run(ytmusic.album(classify(f"https://music.youtube.com/browse/{COMPILATION}")))
    assert rel.album_artist == "Various Artists"
    assert rel.compilation is True
    assert rel.tracks[0].artist == "Destiny's Child"
    assert rel.total_tracks == len(rel.tracks) == 84


def test_album_first_of_several_artists_and_missing_tracks() -> None:
    data = json.loads((FIXTURES / _fixture_name("get_album", OK_COMPUTER)).read_text("utf-8"))
    data["artists"] = [{"name": "A", "id": None}, {"name": "B", "id": None}]
    data["tracks"][1]["videoId"] = None  # unavailable in the region
    data["tracks"][1]["trackNumber"] = None
    rel = ytmusic.parse_album(data)
    assert rel.album_artist == "A"
    assert rel.total_tracks == 12
    assert len(rel.tracks) == 11
    assert rel.tracks[1].track_number == 3


def test_album_without_artists_detects_compilation() -> None:
    data = json.loads((FIXTURES / _fixture_name("get_album", COMPILATION)).read_text("utf-8"))
    data["artists"] = None
    assert ytmusic.parse_album(data).compilation is True


def test_album_error_is_polish(fake: FakeYTMusic) -> None:
    with pytest.raises(ytmusic.YTMusicError) as err:
        run(ytmusic.album(classify("https://music.youtube.com/browse/MPREb_missing")))
    assert "YouTube Music" in err.value.message_pl


def test_album_results_are_cached(fake: FakeYTMusic) -> None:
    link = classify(f"https://music.youtube.com/browse/{OK_COMPUTER}")
    run(ytmusic.album(link))
    run(ytmusic.album(link))
    assert fake.calls.count(("get_album", OK_COMPUTER)) == 1


# ------------------------------------------------------------------ thumbnails


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        (
            "https://lh3.googleusercontent.com/abc=w544-h544-l90-rj",
            "https://lh3.googleusercontent.com/abc=w3000-h3000-l90-rj",
        ),
        (
            "https://lh3.googleusercontent.com/abc=w60-h60-l90-rj",
            "https://lh3.googleusercontent.com/abc=w3000-h3000-l90-rj",
        ),
        ("https://yt3.ggpht.com/xyz=s88-c-k", "https://yt3.ggpht.com/xyz=w3000-h3000-c-k"),
        ("https://i.ytimg.com/vi/abc/hqdefault.jpg", "https://i.ytimg.com/vi/abc/hqdefault.jpg"),
        ("https://lh3.googleusercontent.com/abc", "https://lh3.googleusercontent.com/abc"),
    ],
)
def test_max_thumbnail_url(url: str, expected: str) -> None:
    assert ytmusic.max_thumbnail_url(url) == expected


# ------------------------------------------------------------------ text helpers


def test_normalize_and_title_core() -> None:
    assert ytmusic.normalize("Beyoncé & Łódź") == "beyonce and lodz"
    assert ytmusic.title_core("Walk On Water (feat. Beyoncé)") == "walk on water"
    assert ytmusic.title_core("Lucky - 2017 Remastered") == "lucky"
    assert ytmusic.title_core("Song feat. Guest") == "song"
    assert ytmusic.primary_artist("Eminem feat. Beyoncé") == "Eminem"
    assert ytmusic.primary_artist("A, B & C") == "A"


# ------------------------------------------------------------------ find_official


def test_find_official_studio_version(fake: FakeYTMusic) -> None:
    track, rel, match = run(
        ytmusic.find_official(
            "Nirvana",
            "Come As You Are",
            225,
            original_title="Nirvana - Come As You Are (Official Music Video)",
        )
    )
    # The music video is 225 s, the album track 219 s: outside ±3 s, so not confident.
    assert match.status == "uncertain"
    assert track is not None and track.video_id == "ZEMBDKMtHqM"
    assert any("różni się o 6 s" in r for r in match.reasons)
    assert rel is None  # album "Nevermind" not in fixtures -> unknown, track still returned


def test_find_official_confident_with_guest(fake: FakeYTMusic) -> None:
    track, rel, match = run(ytmusic.find_official("Eminem feat. Beyoncé", "Walk On Water", 303))
    assert match.status == "confident"
    assert match.chosen.value == "ytmusic"
    assert track is not None
    assert (track.video_id, track.key) == ("ryr75N0nki0", "ryr75N0nki0")
    assert track.artist == "Eminem, Beyoncé"
    assert track.origin is AudioOrigin.OFFICIAL
    assert track.track_number == 1
    assert rel is not None and rel.album == "Revival" and rel.album_artist == "Eminem"
    assert any("Pominięto" in r and "live" in r for r in match.reasons)


def test_find_official_guest_in_title(fake: FakeYTMusic) -> None:
    track, _, match = run(ytmusic.find_official("EMINEM", "Walk on Water (feat. Beyonce)", 305))
    assert match.status == "confident"
    assert track is not None and track.video_id == "ryr75N0nki0"


def test_find_official_keeps_live_when_original_is_live(fake: FakeYTMusic) -> None:
    track, _, match = run(
        ytmusic.find_official(
            "Eminem",
            "Walk On Water",
            297,
            original_title="Eminem - Walk On Water (Live at the Grammys)",
        )
    )
    assert match.status == "confident"
    assert track is not None and track.video_id == "LiveWOW0001"


def test_find_official_rejects_other_artists(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Search results without any song by the wanted artist (only Eminem and a cover band).
    results = fake._load("search_songs", "Eminem Walk On Water")
    monkeypatch.setattr(fake, "search", lambda *a, **k: results)
    track, rel, match = run(ytmusic.find_official("Kult", "Walk On Water", 301))
    assert track is None and rel is None
    assert match.status == "not_found"
    assert match.reasons[0].startswith("Nie znaleziono")


def test_find_official_sped_up_requested(fake: FakeYTMusic) -> None:
    track, _, match = run(ytmusic.find_official("Eminem", "Walk On Water (Sped Up)", 250))
    assert match.status == "confident"
    assert track is not None and track.video_id == "SpedWOW0001"


def test_find_official_no_duration_is_uncertain(fake: FakeYTMusic) -> None:
    track, _, match = run(ytmusic.find_official("Eminem", "Walk On Water", None))
    assert match.status == "uncertain"
    assert track is not None and track.video_id == "ryr75N0nki0"
    assert "Brak długości do porównania." in match.reasons


def test_find_official_nothing_found(fake: FakeYTMusic) -> None:
    track, rel, match = run(ytmusic.find_official("Nobody", "Unknown Song", 200))
    assert (track, rel, match.status) == (None, None, "not_found")


def _song(video_id: str, title: str, seconds: int, artist: str = "Kimiko Ishizaka") -> dict:
    return {
        "resultType": "song",
        "videoId": video_id,
        "title": title,
        "artists": [{"name": artist, "id": None}],
        "duration_seconds": seconds,
    }


@pytest.mark.parametrize(
    ("wanted", "other"),
    [
        ("Variatio 1. a 1 Clav.", "Variatio 19. a 1 Clav."),
        ("Variatio 2. a 1 Clav.", "Variatio 26. a 2 Clav."),
        ("Shine On You Crazy Diamond, Pt. 1", "Shine On You Crazy Diamond, Pt. 2"),
        ("Another Brick in the Wall, Part II", "Another Brick in the Wall, Part III"),
        ("Another Brick in the Wall, Part I", "Another Brick in the Wall, Part II"),
    ],
)
def test_find_official_other_number_is_another_track(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch, wanted: str, other: str
) -> None:
    monkeypatch.setattr(fake, "search", lambda *a, **k: [_song("otherNumber", other, 120)])
    track, _, match = run(ytmusic.find_official("Kimiko Ishizaka", wanted, 120))
    assert (track, match.status) == (None, "not_found")


def test_find_official_same_number_written_differently_is_offered(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch
) -> None:
    song = _song("samePart002", "Another Brick in the Wall, Part 2", 239)
    monkeypatch.setattr(fake, "search", lambda *a, **k: [song])
    track, _, match = run(
        ytmusic.find_official("Kimiko Ishizaka", "Another Brick in the Wall, Part II", 239)
    )
    assert match.status == "uncertain"
    assert track is not None and track.video_id == "samePart002"


@pytest.mark.parametrize(
    ("wanted", "other"),
    [("I'm Only Sleeping", "Im Only Sleeping"), ("Part I: The Arrival", "Part 1: The Arrivall")],
)
def test_find_official_the_word_i_is_not_a_number(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch, wanted: str, other: str
) -> None:
    monkeypatch.setattr(fake, "search", lambda *a, **k: [_song("sameSong001", other, 180)])
    track, _, match = run(ytmusic.find_official("Kimiko Ishizaka", wanted, 180))
    assert match.status == "uncertain"
    assert track is not None and track.video_id == "sameSong001"


def test_find_official_lyric_video_original_still_wants_song(fake: FakeYTMusic) -> None:
    track, _, match = run(
        ytmusic.find_official(
            "Eminem", "Walk On Water", 304, original_title="Eminem - Walk On Water (Lyrics)"
        )
    )
    assert match.status == "confident"
    assert track is not None and track.video_id == "ryr75N0nki0"


def test_search_is_cached(fake: FakeYTMusic) -> None:
    run(ytmusic.find_official("Eminem", "Walk On Water", 304))
    run(ytmusic.find_official("Eminem", "Walk On Water", 304))
    assert fake.calls.count(("search_songs", "Eminem Walk On Water")) == 1


# ------------------------------------------------------------------ pasted_official


def test_pasted_official_audio_is_kept_with_its_album(fake: FakeYTMusic) -> None:
    found = run(ytmusic.pasted_official("JrIoKNaM-8w"))
    assert found is not None
    track, rel, match = found
    assert (track.video_id, track.track_number) == ("JrIoKNaM-8w", 2)
    assert track.origin is AudioOrigin.OFFICIAL and track.artist.startswith("Eminem")
    assert rel is not None and rel.album == "Revival" and len(rel.tracks) == 19
    assert match.status == "confident"
    assert not any(method.startswith("search") for method, _arg in fake.calls)


def test_pasted_official_audio_is_kept_without_album_data(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(browseId: str) -> dict:  # noqa: N803 (ytmusicapi name)
        raise ConnectionError("offline")

    monkeypatch.setattr(fake, "get_album", broken)
    found = run(ytmusic.pasted_official("JrIoKNaM-8w"))
    assert found is not None and found[0].video_id == "JrIoKNaM-8w" and found[1] is None


def test_pasted_official_audio_survives_a_reduced_answer(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Shape seen on real data 2027-01-01: a user video of the "- Topic" channel, no album.
    full = fake.get_watch_playlist("JrIoKNaM-8w")
    reduced = copy.deepcopy(full)
    raw = next(t for t in reduced["tracks"] if t["videoId"] == "JrIoKNaM-8w")
    raw.update(
        videoType="MUSIC_VIDEO_TYPE_UGC",
        artists=[{"name": "Eminem - Topic", "id": None}],
        album=None,
    )
    answers = [reduced, full]
    monkeypatch.setattr(fake, "get_watch_playlist", lambda videoId, limit: answers.pop(0))
    found = run(ytmusic.pasted_official("JrIoKNaM-8w"))
    assert found is not None and found[1] is not None and found[1].album == "Revival"
    assert answers == []


def test_pasted_music_video_is_not_official_audio(fake: FakeYTMusic) -> None:
    assert run(ytmusic.pasted_official("vabnZ9-ex7o")) is None
    assert run(ytmusic.pasted_official("xxxxxxxxxxx")) is None


# ------------------------------------------------------------------ track_release


def test_track_release_from_watch_album(fake: FakeYTMusic) -> None:
    rel = run(ytmusic.track_release("JrIoKNaM-8w"))
    assert rel is not None
    assert (rel.album, rel.album_artist, rel.release_year) == ("Revival", "Eminem", 2017)
    assert [(t.video_id, t.track_number) for t in rel.tracks] == [("JrIoKNaM-8w", 2)]
    assert rel.total_tracks == 19


def test_track_release_music_video_without_album(fake: FakeYTMusic) -> None:
    # Real data: an official music video has no album in the watch playlist; the
    # fallback song search finds "Nevermind", which is not in the fixtures -> None.
    assert run(ytmusic.track_release("vabnZ9-ex7o")) is None
    assert ("search_songs", "Nirvana Come As You Are") in fake.calls
    assert ("get_album", "MPREb_jPOYfjGgApr") in fake.calls


def test_track_release_unknown(fake: FakeYTMusic) -> None:
    assert run(ytmusic.track_release("xxxxxxxxxxx")) is None


def test_track_album_id(fake: FakeYTMusic) -> None:
    album_id = run(ytmusic.track_album_id("JrIoKNaM-8w"))
    assert run(ytmusic.album(classify(f"https://music.youtube.com/browse/{album_id}"))).album == (
        "Revival"
    )
    assert run(ytmusic.track_album_id("xxxxxxxxxxx")) is None


# Paranoid Android: YT Music lists the song on the 1997 single (388 s) and on the album
# "OK Computer OKNOTOK 1997 2017" (384 s); the music video is about 389 s.
PA_ALBUM_TRACK = "DExBeFCx3mQ"
PA_SINGLE_TRACK = "Lt8AfIeJOxw"


def test_find_official_prefers_studio_album_over_single(fake: FakeYTMusic) -> None:
    track, rel, match = run(ytmusic.find_official("Radiohead", "Paranoid Android", 389))
    # Single is 1 s closer, but the album version is the same song (user decision).
    assert track is not None and track.video_id == PA_ALBUM_TRACK
    assert rel is not None and rel.album.startswith("OK Computer")
    assert track.track_number == 2
    assert match.status == "confident"
    assert any("zamiast singla" in r for r in match.reasons)


def test_find_official_album_version_compared_with_single_not_video(fake: FakeYTMusic) -> None:
    # Real case: the video is 393 s (intro, credits), single 388 s (5 s off, within 7.9 s),
    # album 384 s (9 s off the video, but only 4 s off the single): album, still confident.
    track, rel, match = run(ytmusic.find_official("Radiohead", "Paranoid Android", 393))
    assert track is not None and track.video_id == PA_ALBUM_TRACK
    assert rel is not None and rel.album.startswith("OK Computer")
    assert match.status == "confident"


def test_find_official_keeps_single_when_album_version_differs(
    fake: FakeYTMusic, monkeypatch: pytest.MonkeyPatch
) -> None:
    results = fake._load("search_songs", "Radiohead Paranoid Android")
    for r in results:
        if r.get("videoId") == PA_ALBUM_TRACK:
            r["duration_seconds"] = 370  # e.g. an edit: 18 s shorter than the single
    monkeypatch.setattr(fake, "search", lambda *a, **k: results)
    track, rel, match = run(ytmusic.find_official("Radiohead", "Paranoid Android", 389))
    assert track is not None and track.video_id == PA_SINGLE_TRACK
    assert rel is not None and rel.album == "Paranoid Android"
    assert match.status == "confident"


def test_duration_tolerance_is_3s_or_2_percent() -> None:
    assert ytmusic.duration_tolerance(100) == 3.0
    assert ytmusic.duration_tolerance(400) == 8.0
    assert ytmusic.duration_tolerance(None) == 3.0
