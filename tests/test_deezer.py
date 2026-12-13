"""Deezer client on recorded responses (tests/fixtures/deezer, see tests/record/deezer.py)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

import pytest

from app import db, fetch
from app.metadata import deezer
from app.models import Source

FIXTURES = Path(__file__).parent / "fixtures" / "deezer"
SEARCHES = {
    ("Pink Floyd", "The Wall"): "search_the_wall",
    ("Radiohead", "OK Computer"): "search_ok_computer",
    ("Various Artists", "Shrek 2"): "search_shrek_2",
    ("Nobody", "Nothing"): "search_empty",
}
PLAIN_SEARCHES = {("Eminem", "Revival"): "search_plain_eminem_revival"}


def _load(name: str) -> Any:
    return json.loads((FIXTURES / f"{name}.json").read_text("utf-8"))


class FakeDeezer:
    """Stands in for fetch.get_json: answers from fixtures and counts requests."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict | None]] = []
        self.overrides: dict[str, Any] = {}

    async def get_json(self, url: str, *, params=None, kind="metadata", headers=None) -> Any:
        self.calls.append((url, params))
        if url in self.overrides:
            return self.overrides[url]
        if url == deezer.SEARCH_URL:
            for (artist, album), name in SEARCHES.items():
                if params == deezer.search_params(artist, album):
                    return _load(name)
            for (artist, album), name in PLAIN_SEARCHES.items():
                if params == deezer.plain_search_params(artist, album):
                    return _load(name)
            return _load("search_empty")
        prefix = f"{deezer.API}/album/"
        assert url.startswith(prefix), url
        rest = url[len(prefix) :]
        if rest.endswith("/tracks"):
            assert params == deezer.TRACKS_PARAMS
            return _load(f"album_{rest.removesuffix('/tracks')}_tracks")
        return _load(f"album_{rest}")


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeDeezer:
    fake = FakeDeezer()
    monkeypatch.setattr(fetch, "get_json", fake.get_json)
    return fake


def test_two_disc_album(fake: FakeDeezer) -> None:
    release = asyncio.run(deezer.find_album("Pink Floyd", "The Wall", 26))
    assert release is not None
    assert release.album == "The Wall"
    assert release.album_artist == "Pink Floyd"
    assert release.release_year == 1979
    assert release.total_tracks == 26
    assert release.total_discs == 2
    assert not release.compilation
    assert release.cover_url and "1000x1000" in release.cover_url
    assert len(release.tracks) == 26
    first, last = release.tracks[0], release.tracks[-1]
    assert (first.disc_number, first.track_number) == (1, 1)
    assert first.title.startswith("In the Flesh")
    assert first.duration_s == 198.0
    assert first.video_id == "" and first.key.startswith("deezer:")
    assert last.disc_number == 2
    discs = [t.disc_number for t in release.tracks]
    assert discs == sorted(discs) and discs.count(2) == 13
    assert len(fake.calls) <= 3


def test_single_disc_album_has_no_disc_numbers(fake: FakeDeezer) -> None:
    release = asyncio.run(deezer.find_album("Radiohead", "OK Computer"))
    assert release is not None
    assert release.album == "OK Computer"
    assert release.release_year == 1997
    assert release.total_discs == 1
    assert [t.track_number for t in release.tracks] == list(range(1, 13))
    assert all(t.disc_number is None for t in release.tracks)
    assert len(fake.calls) == 3


def test_various_artists_is_compilation(fake: FakeDeezer) -> None:
    found = asyncio.run(deezer.find_best("Various Artists", "Shrek 2", 14))
    assert found is not None
    candidate, release = found
    assert candidate.ref == "15801622"
    assert release.album_artist == "Various Artists"  # Deezer localises it ("Różni wykonawcy")
    assert release.compilation
    assert len({t.artist for t in release.tracks}) > 1
    # Only the "(Original Motion Picture Soundtrack)" suffix differs from what we looked for.
    assert candidate.differences == [
        "inny tytuł albumu: „Shrek 2 (Original Motion Picture Soundtrack)”"
    ]


def test_search_ranks_exact_title_over_first_hit(fake: FakeDeezer) -> None:
    candidates = asyncio.run(deezer.search_albums("Pink Floyd", "The Wall"))
    assert candidates[0].album == "The Dark Side of the Moon"  # Deezer's own order
    assert all(c.source is Source.DEEZER for c in candidates)
    found = asyncio.run(deezer.find_best("Pink Floyd", "The Wall"))
    assert found is not None and found[0].ref == "12114248"


def test_no_results(fake: FakeDeezer) -> None:
    assert asyncio.run(deezer.search_albums("Nobody", "Nothing")) == []
    assert asyncio.run(deezer.find_album("Nobody", "Nothing")) is None
    # search_albums: one search; find_album: filtered + plain search, no album requests
    assert len(fake.calls) == 3


def test_plain_search_when_artist_filter_finds_nothing(fake: FakeDeezer) -> None:
    # Live Deezer: artist:"Eminem" album:"Revival" gives 0 results, "Eminem Revival" finds it.
    found = asyncio.run(deezer.find_best("Eminem", "Revival", 19))
    assert found is not None
    candidate, release = found
    assert candidate.ref == "53227232"
    assert release.album == "Revival" and release.total_tracks == 19
    searches = [params for url, params in fake.calls if url == deezer.SEARCH_URL]
    assert searches == [
        deezer.search_params("Eminem", "Revival"),
        deezer.plain_search_params("Eminem", "Revival"),
    ]
    assert len(fake.calls) == 4


def test_no_plain_search_when_filtered_search_matches(fake: FakeDeezer) -> None:
    asyncio.run(deezer.find_best("Radiohead", "OK Computer", 12))
    searches = [params for url, params in fake.calls if url == deezer.SEARCH_URL]
    assert searches == [deezer.search_params("Radiohead", "OK Computer")]


def test_differences_in_polish(fake: FakeDeezer) -> None:
    found = asyncio.run(deezer.find_best("Pink Floyd", "The Wall", 24))
    assert found is not None
    assert found[0].differences == ["2 utwory więcej"]
    found = asyncio.run(deezer.find_best("Radiohead", "OK Computer", 17))
    assert found is not None
    assert found[0].differences == ["5 utworów mniej"]
    assert found[0].total_discs == 1 and found[0].release_year == 1997


def test_error_answer_raises_and_is_not_cached(
    fake: FakeDeezer, database, monkeypatch: pytest.MonkeyPatch
) -> None:
    url = deezer.album_url("999")
    fake.overrides[url] = {"error": {"type": "DataException", "message": "no data", "code": 800}}
    key = fetch.cache_key("GET", url, None)
    db.execute(
        "INSERT INTO http_cache (key, kind, url, body, fetched_at, expires_at)"
        " VALUES (?, 'metadata', ?, '{}', 0, 9e18)",
        (key, url),
    )
    with pytest.raises(deezer.DeezerError) as info:
        asyncio.run(deezer.get_album("999"))
    assert info.value.status == 404
    assert db.query_one("SELECT 1 FROM http_cache WHERE key = ?", (key,)) is None


def test_bad_album_id_is_rejected(fake: FakeDeezer) -> None:
    with pytest.raises(deezer.DeezerError):
        asyncio.run(deezer.get_album("../user/me"))
    assert fake.calls == []


def _search_hit(album_id: int, title: str, artist: str, nb_tracks: int) -> dict:
    return {"id": album_id, "title": title, "nb_tracks": nb_tracks, "artist": {"name": artist}}


def _serve_album(fake: FakeDeezer, album_id: int, title: str, artist: str, nb_tracks: int) -> None:
    fake.overrides[deezer.album_url(str(album_id))] = {
        "id": album_id,
        "title": title,
        "nb_tracks": nb_tracks,
        "release_date": "2004-01-01",
        "artist": {"name": artist},
    }
    fake.overrides[deezer.tracks_url(str(album_id))] = {
        "data": [
            {"id": album_id * 100 + n, "title": f"T{n}", "track_position": n, "disk_number": 1}
            for n in range(1, nb_tracks + 1)
        ]
    }


def test_same_title_by_another_artist_is_not_a_match(fake: FakeDeezer) -> None:
    # Live case: YouTube Music "Czerwony album" by Abradab; Deezer only has Coma's (2011).
    fake.overrides[deezer.SEARCH_URL] = {"data": [_search_hit(1, "Czerwony album", "Coma", 12)]}
    assert asyncio.run(deezer.find_best("Abradab", "Czerwony album", 13)) is None
    assert all(url == deezer.SEARCH_URL for url, _ in fake.calls)  # no album was fetched


def test_same_title_picks_the_right_artist(fake: FakeDeezer) -> None:
    fake.overrides[deezer.SEARCH_URL] = {
        "data": [
            _search_hit(1, "Czerwony album", "Coma", 13),
            _search_hit(2, "Czerwony Album", "ABRADAB", 12),
        ]
    }
    _serve_album(fake, 2, "Czerwony Album", "ABRADAB", 12)
    found = asyncio.run(deezer.find_best("Abradab", "Czerwony album", 13))
    assert found is not None and found[0].ref == "2"


def test_other_artist_with_another_track_count_is_not_offered(fake: FakeDeezer) -> None:
    # Abradab's "Czerwony album" has 13 tracks; Coma's has 12: not the same album.
    fake.overrides[deezer.SEARCH_URL] = {"data": [_search_hit(1, "Czerwony album", "Coma", 12)]}
    assert asyncio.run(deezer.find_other_artist("Abradab", "Czerwony album", 13)) is None


def test_other_artist_with_same_title_and_track_count_is_offered(fake: FakeDeezer) -> None:
    # A compilation credited on YouTube Music to its compiler, on Deezer to Various Artists.
    fake.overrides[deezer.SEARCH_URL] = {
        "data": [
            _search_hit(1, "Hity lata", "Różni wykonawcy", 15),
            _search_hit(2, "Hity lata 2", "Różni wykonawcy", 18),
        ]
    }
    found = asyncio.run(deezer.find_other_artist("Jan Kowalski", "Hity lata", 15))
    assert found is not None
    assert (found.ref, found.album_artist, found.album) == ("1", "Various Artists", "Hity lata")
    assert all(url == deezer.SEARCH_URL for url, _ in fake.calls)  # nothing fetched yet


def test_other_artist_needs_a_known_track_count(fake: FakeDeezer) -> None:
    fake.overrides[deezer.SEARCH_URL] = {"data": [_search_hit(1, "Czerwony album", "Coma", 12)]}
    assert asyncio.run(deezer.find_other_artist("Abradab", "Czerwony album", None)) is None


def test_other_artist_ignores_the_same_artist(fake: FakeDeezer) -> None:
    # Same artist but rejected for another reason: no "another artist" question.
    fake.overrides[deezer.SEARCH_URL] = {"data": [_search_hit(1, "Czerwony album", "Abradab", 13)]}
    assert asyncio.run(deezer.find_other_artist("Abradab", "Czerwony album", 13)) is None


def test_empty_artist_does_not_reject_candidates(fake: FakeDeezer) -> None:
    fake.overrides[deezer.SEARCH_URL] = {"data": [_search_hit(1, "Czerwony album", "Coma", 12)]}
    _serve_album(fake, 1, "Czerwony album", "Coma", 12)
    found = asyncio.run(deezer.find_best("", "Czerwony album", 12))
    assert found is not None and found[0].ref == "1"


@pytest.mark.parametrize(
    ("a", "b", "same"),
    [
        ("Abradab", "ABRADAB", True),
        ("Abradab", "Abradab feat. Fokus", True),
        ("Taco Hemingway ft. Dawid Podsiadło", "Taco Hemingway", True),
        ("Simon & Garfunkel", "Simon and Garfunkel", True),
        ("Kali, Peja", "Kali", True),
        ("Abradab", "Coma", False),
        ("Coma", "Comatose", False),
        ("Simon & Garfunkel", "Paul Simon", False),
    ],
)
def test_same_artist_tolerates_featured_and_joined_names(a: str, b: str, same: bool) -> None:
    assert deezer._same_artist(a, b) is same
