"""MusicBrainz matching on hand-made fixtures shaped like real ws/2 responses (no network)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from app import fetch
from app.metadata import musicbrainz as mb
from app.models import VARIOUS_ARTISTS, ReleaseMeta, Source, TrackMeta

FIXTURES = Path(__file__).parent / "fixtures" / "musicbrainz"
STD_LEN_S = [215, 187, 243, 201, 199, 312, 176, 228, 205, 264]


def _load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


class FakeMusicBrainz:
    """Stands in for fetch.get_json and counts requests."""

    def __init__(self, search_fixture: str) -> None:
        self.search_fixture = search_fixture
        self.calls: list[tuple[str, dict, str]] = []

    async def __call__(self, url: str, *, params: dict | None = None, kind: str = "metadata"):
        params = dict(params or {})
        self.calls.append((url, params, kind))
        assert params.get("fmt") == "json"
        assert url.startswith(mb.API_ROOT)
        if url == f"{mb.API_ROOT}/release" and "query" in params:
            assert kind == "search"
            return _load(self.search_fixture)
        if url == f"{mb.API_ROOT}/release" and "release-group" in params:
            assert params["inc"] == "media"
            return _load(f"browse_{params['release-group']}.json")
        mbid = url.rsplit("/", 1)[1]
        assert params["inc"] == "recordings artist-credits release-groups media"
        assert kind == "metadata"
        return _load(f"release_{mbid}.json")

    @property
    def kinds(self) -> list[str]:
        out = []
        for url, params, _ in self.calls:
            if "query" in params:
                out.append("search")
            elif "release-group" in params:
                out.append("browse")
            else:
                out.append("lookup:" + url.rsplit("/", 1)[1])
        return out


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch):
    def install(search_fixture: str) -> FakeMusicBrainz:
        f = FakeMusicBrainz(search_fixture)
        monkeypatch.setattr(fetch, "get_json", f)
        return f

    return install


def _ids(search_fixture: str) -> list[str]:
    return [r["id"] for r in _load(search_fixture)["releases"]]


def _browse_ids() -> dict[int, str]:
    (path,) = FIXTURES.glob("browse_*.json")
    data = json.loads(path.read_text(encoding="utf-8"))
    return {r["media"][0]["track-count"]: r["id"] for r in data["releases"]}


def make_ref(
    album: str,
    artist: str,
    lengths: list[float],
    *,
    year: int | None = 2019,
    cuts: dict[int, float] | None = None,
) -> ReleaseMeta:
    tracks = [
        TrackMeta(
            key=f"vid{i}",
            video_id=f"vid{i}",
            chapter_index=None,
            title=f"Song {i}",
            artist=artist,
            duration_s=length,
            track_number=i,
            disc_number=None,
            sponsorblock_cut_s=(cuts or {}).get(i, 0.0),
        )
        for i, length in enumerate(lengths, start=1)
    ]
    return ReleaseMeta(
        album=album,
        album_artist=artist,
        release_year=year,
        total_tracks=len(tracks),
        total_discs=1,
        compilation=False,
        mb_release_id=None,
        mb_release_group_id=None,
        tracks=tracks,
    )


# ------------------------------------------------------------------ match_release


async def test_confident_album_uses_two_requests(fake) -> None:
    f = fake("search_northern.json")
    ref = make_ref("Northern Lights", "aurora vale", [x + 1.5 for x in STD_LEN_S])
    match, release = await mb.match_release(ref)
    assert match.status == "confident"
    assert match.chosen == Source.MUSICBRAINZ
    assert len(f.calls) == 2
    std_id = _ids("search_northern.json")[0]
    assert f.kinds == ["search", f"lookup:{std_id}"]
    query = f.calls[0][1]["query"]
    assert query == 'release:"Northern Lights" AND artist:"aurora vale"'
    assert release is not None
    assert release.album == "Northern Lights"
    assert release.album_artist == "Aurora Vale"
    assert release.release_year == 2019
    assert release.total_tracks == 10 and release.total_discs == 1
    assert release.mb_release_id == std_id
    assert release.mb_release_group_id
    assert not release.compilation
    first = release.tracks[0]
    assert first.key == f"mb:{first.mb_recording_id}" and first.video_id == ""
    assert first.duration_s == 215.0 and first.track_number == 1 and first.disc_number is None


async def test_length_difference_over_tolerance_is_uncertain(fake) -> None:
    f = fake("search_northern.json")
    lengths = list(map(float, STD_LEN_S))
    lengths[3] += 5.0  # 201 s track: tolerance is max(3 s, 2 % = 4.02 s)
    match, release = await mb.match_release(make_ref("Northern Lights", "Aurora Vale", lengths))
    assert match.status == "uncertain"
    assert match.chosen == Source.YTMUSIC
    assert len(f.calls) == 2
    std_id, jp_id = _ids("search_northern.json")
    by_ref = {c.ref: c for c in match.candidates}
    assert by_ref[std_id].differences == ["inna długość: 1 utwór (ponad 3 s lub 2%)"]
    assert "1 utwór więcej" in by_ref[jp_id].differences
    assert match.candidates[0].ref == std_id
    assert release is not None and release.mb_release_id == std_id


async def test_length_difference_within_two_percent_is_confident(fake) -> None:
    # YouTube audio is often a few seconds longer than the CD (OK Computer: +4 s on 284 s).
    fake("search_northern.json")
    lengths = list(map(float, STD_LEN_S))
    lengths[3] += 4.0  # 201 s → 2 % = 4.02 s
    lengths[5] -= 6.0  # 312 s → 2 % = 6.24 s
    match, _ = await mb.match_release(make_ref("Northern Lights", "Aurora Vale", lengths))
    assert match.status == "confident"


@pytest.mark.parametrize(
    ("expected", "actual", "ok"),
    [
        (100.0, 103.0, True),  # 3 s floor for short tracks
        (100.0, 103.5, False),
        (284.0, 288.0, True),
        (300.0, 306.0, True),
        (300.0, 306.5, False),
        (None, 10.0, True),
    ],
)
def test_lengths_match(expected: float | None, actual: float | None, ok: bool) -> None:
    assert mb.lengths_match(expected, actual) is ok


async def test_sponsorblock_cut_is_subtracted(fake) -> None:
    fake("search_northern.json")
    lengths = list(map(float, STD_LEN_S))
    lengths[3] += 6.0
    ref = make_ref("Northern Lights", "Aurora Vale", lengths, cuts={4: 5.0})
    match, _ = await mb.match_release(ref, fallback_source=Source.DEEZER)
    assert match.status == "confident"


async def test_deluxe_found_in_search_results(fake) -> None:
    f = fake("search_northern.json")
    ref = make_ref("Northern Lights (Deluxe)", "Aurora Vale", [*STD_LEN_S, 198])
    match, release = await mb.match_release(ref)
    assert match.status == "confident"
    jp_id = _ids("search_northern.json")[1]
    assert f.kinds == ["search", f"lookup:{jp_id}"]
    assert f.calls[0][1]["query"].startswith('release:"Northern Lights" AND')
    assert release is not None and release.total_tracks == 11


@pytest.mark.parametrize(
    ("first", "year"), [("2000-10-02", 2000), ("2000", 2000), ("", 2007), (None, 2007)]
)
def test_year_is_the_first_release_of_the_album(first: str | None, year: int) -> None:
    # A matched reissue (Kid A, 2007) must not hide the year the album came out (2000).
    data = {
        "id": "x",
        "title": "Kid A",
        "date": "2007-01-01",
        "release-group": {"id": "g", "first-release-date": first},
    }
    assert mb.release_from_json(data).release_year == year


def _kid_a(rid: str, date: str, discs: list[int]) -> dict:
    numbers = iter(range(1, sum(discs) + 1))
    return {
        "id": rid,
        "title": "Kid A",
        "date": date,
        "score": 100,
        "track-count": sum(discs),
        "artist-credit": [{"name": "Radiohead", "artist": {"id": "a", "name": "Radiohead"}}],
        "release-group": {"id": "g", "first-release-date": "2000-10-02"},
        "media": [
            {
                "position": d,
                "track-count": count,
                "tracks": [
                    {"position": i, "title": f"T{next(numbers)}", "length": 200000}
                    for i in range(1, count + 1)
                ],
            }
            for d, count in enumerate(discs, start=1)
        ],
    }


@pytest.mark.parametrize(("multi", "discs"), [(False, 1), (True, 2)])
async def test_equal_editions_differ_only_in_discs(monkeypatch, multi: bool, discs: int) -> None:
    # Kid A: the double vinyl even has the "right" year, the one-disc edition is a reissue.
    vinyl = _kid_a("fbf7f1b6-427f-4035-be1d-1b88064d8a62", "2000-08-03", [2, 2])
    digital = _kid_a("94ccfe26-223a-4591-8aaa-e985c146e4f2", "2007-09-25", [4])

    async def get_json(url: str, **kw: Any) -> dict:
        found = [r for r in (vinyl, digital) if url.endswith(r["id"])]
        return found[0] if found else {"releases": [vinyl, digital]}

    monkeypatch.setattr(mb.fetch, "get_json", get_json)
    ref = make_ref("Kid A", "Radiohead", [200.0] * 4, year=2000)
    match, release = await mb.match_release(ref, prefer_multi_disc=multi)
    assert match.status == "confident" and release is not None
    assert release.total_discs == discs and release.release_year == 2000


async def test_deluxe_found_through_release_group(fake) -> None:
    f = fake("search_northern.json")
    ref = make_ref("Northern Lights (Deluxe Edition)", "Aurora Vale", [*STD_LEN_S, 198, 221, 240])
    match, release = await mb.match_release(ref)
    assert match.status == "confident"
    deluxe_id = _browse_ids()[13]
    assert f.kinds == ["search", "browse", f"lookup:{deluxe_id}"]
    assert release is not None and release.album == "Northern Lights (Deluxe Edition)"
    assert release.release_year == 2020


async def test_deluxe_with_bonus_tracks_lists_group_candidates(fake) -> None:
    f = fake("search_northern.json")
    ref = make_ref("Northern Lights (Deluxe)", "Aurora Vale", [*STD_LEN_S, 198, 221])
    match, release = await mb.match_release(ref)
    assert match.status == "uncertain"
    assert len(f.calls) <= mb.MAX_REQUESTS_PER_ALBUM
    assert f.kinds[:2] == ["search", "browse"]
    diffs = {c.total_tracks: c.differences for c in match.candidates}
    assert set(diffs) == {10, 11, 13}
    assert "2 utwory mniej" in diffs[10]
    assert "1 utwór mniej" in diffs[11]
    assert "1 utwór więcej" in diffs[13]
    assert "inny rok (2020)" in diffs[13]
    assert "MusicBrainz nie ma wydania z tą samą liczbą utworów." in match.reasons
    assert release is not None


async def test_other_artist_same_title(fake) -> None:
    f = fake("search_other_artist.json")
    ref = make_ref("Northern Lights", "Aurora Vale", list(map(float, STD_LEN_S)))
    match, release = await mb.match_release(ref)
    assert match.status == "uncertain"
    assert len(f.calls) == 1
    assert release is None
    (cand,) = match.candidates
    assert cand.album_artist == "Borealis Choir"
    assert cand.differences == ["inny wykonawca", "2 utwory więcej", "inny rok (2011)"]


async def test_compilation(fake) -> None:
    fake("search_compilation.json")
    ref = make_ref("Summer Hits 2020", VARIOUS_ARTISTS, [190, 205, 178], year=2020)
    match, release = await mb.match_release(ref)
    assert match.status == "confident"
    assert release is not None
    assert release.compilation is True
    assert release.album_artist == VARIOUS_ARTISTS
    assert [t.artist for t in release.tracks] == [
        "Mara Lind",
        "Kai Ostrowski & Lena Port",
        "The Tides",
    ]


async def test_two_disc_album_and_first_album_artist(fake) -> None:
    fake("search_double.json")
    ref = make_ref("Two Rooms", "Nora Bright", [201, 187, 240, 222, 199, 260], year=2018)
    match, release = await mb.match_release(ref)
    assert match.status == "confident"
    assert release is not None
    assert release.album_artist == "Nora Bright"
    assert release.total_discs == 2 and release.total_tracks == 6
    assert [(t.disc_number, t.track_number) for t in release.tracks] == [
        (1, 1),
        (1, 2),
        (1, 3),
        (2, 1),
        (2, 2),
        (2, 3),
    ]


async def test_not_found(fake) -> None:
    f = fake("search_empty.json")
    match, release = await mb.match_release(make_ref("Nothing", "Nobody", [100]))
    assert match.status == "not_found"
    assert release is None
    assert len(f.calls) == 1


async def test_budget_never_exceeds_four(fake) -> None:
    f = fake("search_many.json")
    ref = make_ref("Northern Lights", "Aurora Vale", list(map(float, STD_LEN_S)))
    match, _ = await mb.match_release(ref)
    assert match.status == "uncertain"
    assert len(f.calls) == mb.MAX_REQUESTS_PER_ALBUM
    assert f.kinds.count("search") == 1


@pytest.mark.parametrize(
    "album,lengths",
    [
        ("Northern Lights", STD_LEN_S),
        ("Northern Lights", [x + 10 for x in STD_LEN_S]),
        ("Northern Lights (Deluxe)", [*STD_LEN_S, 1, 2]),
        ("Northern Lights (Deluxe)", [*STD_LEN_S, 1, 2, 3, 4, 5]),
        ("Northern Lights", STD_LEN_S[:3]),
    ],
)
@pytest.mark.parametrize("search", ["search_northern.json", "search_many.json"])
async def test_request_count_bounded(fake, search: str, album: str, lengths: list[float]) -> None:
    f = fake(search)
    await mb.match_release(make_ref(album, "Aurora Vale", list(map(float, lengths))))
    assert 1 <= len(f.calls) <= mb.MAX_REQUESTS_PER_ALBUM


async def test_budget_guard_raises() -> None:
    budget = mb.RequestBudget(limit=0)
    with pytest.raises(mb.BudgetExceeded):
        await budget.get(f"{mb.API_ROOT}/release", {}, kind="search")


async def test_missing_album_makes_no_request(fake) -> None:
    f = fake("search_empty.json")
    match, _ = await mb.match_release(make_ref("  ", "Aurora Vale", [100]))
    assert match.status == "not_found"
    assert f.calls == []


# ------------------------------------------------------------------ fetch_release and helpers


async def test_fetch_release_is_one_request(fake) -> None:
    f = fake("search_double.json")
    (mbid,) = _ids("search_double.json")
    release = await mb.fetch_release(mbid)
    assert len(f.calls) == 1
    assert release.mb_release_id == mbid and release.total_discs == 2


async def test_fetch_release_rejects_bad_id(fake) -> None:
    f = fake("search_empty.json")
    with pytest.raises(ValueError):
        await mb.fetch_release("../artist/x")
    assert f.calls == []


@pytest.mark.parametrize(
    "title,expected",
    [
        ("Northern Lights (Deluxe Edition)", "Northern Lights"),
        ("Northern Lights [2011 Remaster] (Deluxe)", "Northern Lights"),
        ("Northern Lights - Expanded Edition", "Northern Lights"),
        ("Live (at Wembley)", "Live (at Wembley)"),
        ("(What's the Story) Morning Glory?", "(What's the Story) Morning Glory?"),
    ],
)
def test_base_title(title: str, expected: str) -> None:
    assert mb.base_title(title) == expected


def test_normalize() -> None:
    assert mb.normalize("Beyoncé & Jay-Z") == mb.normalize("beyonce and jay z")


def test_query_escapes_quotes(fake) -> None:
    assert mb._escape_phrase('Say "Hi" \\o/') == 'Say \\"Hi\\" \\\\o/'


# ------------------------------------------------------------------ albums of unknown size


def _hints(at_least: int) -> mb.DiscHints:
    return mb.DiscHints(discs=1, discs_known=False, totals={}, at_least={1: at_least})


async def test_unknown_size_accepts_files_that_are_a_whole_edition(fake) -> None:
    """Ten files without a total and editions of 10, 11 and 13 tracks: nothing to ask about."""
    f = fake("search_northern.json")
    raw = _load("release_5e6dbe18-107e-5ec1-964d-c9396f6bf3e7.json")

    found = await mb.match_unknown_size(mb.release_from_json(raw), _hints(10))

    assert found.release is not None and found.release.mb_release_id == raw["id"]
    assert len(f.calls) <= mb.MAX_REQUESTS_PER_ALBUM


async def test_unknown_size_says_when_no_edition_is_big_enough(fake) -> None:
    fake("search_northern.json")
    raw = _load("release_5e6dbe18-107e-5ec1-964d-c9396f6bf3e7.json")

    found = await mb.match_unknown_size(mb.release_from_json(raw), _hints(14))

    assert found.release is None and not found.choices
    assert found.reasons == ["MusicBrainz nie ma wydania, do którego pasują numery tych utworów."]


def _edition(rid: str, group: str, date: str | None, *discs: int) -> dict:
    return {
        "id": rid,
        "title": "Kid A",
        "artist-credit": [{"name": "Radiohead", "artist": {"id": "x", "name": "Radiohead"}}],
        "release-group": {"id": group},
        "date": date,
        "media": [
            {
                "position": d,
                "track-count": n,
                "tracks": [_edition_track(i) for i in range(1, n + 1)],
            }
            for d, n in enumerate(discs, start=1)
        ],
    }


def _edition_track(number: int) -> dict:
    return {"position": number, "title": f"T{number}", "length": 200_000}


@pytest.fixture
def editions(monkeypatch: pytest.MonkeyPatch):
    def install(*releases: dict) -> None:
        async def get_json(url: str, *, params: dict, **_kw: Any) -> dict:
            if "query" in params:
                return {"releases": list(releases)}
            if group := params.get("release-group"):
                return {"releases": [r for r in releases if r["release-group"]["id"] == group]}
            return next(r for r in releases if url.endswith(r["id"]))

        monkeypatch.setattr(fetch, "get_json", get_json)

    return install


def _first_track() -> Any:
    return mb.release_from_json(_edition(_rid(0), "x", None, 1))


def _rid(n: int) -> str:
    return f"{n:08d}-0000-0000-0000-000000000000"


async def test_unknown_size_does_not_take_a_track_for_the_single_of_the_same_title(
    editions,
) -> None:
    """Only the title track is on disk: the one-track single must not make it "complete"."""
    editions(
        _edition(_rid(1), "single", "2000", 1),
        _edition(_rid(2), "album", "2000", 10),
        _edition(_rid(3), "album", "2001", 10),
    )
    found = await mb.match_unknown_size(_first_track(), _hints(1))

    assert found.release is None
    assert [c.total_tracks for c in found.choices] == [1, 10]


async def test_unknown_size_choices_differ_and_show_the_first_year(editions) -> None:
    editions(
        _edition(_rid(1), "album", None, 10),
        _edition(_rid(2), "album", "2000", 10),
        _edition(_rid(3), "album", "2003", 6, 6),
        _edition(_rid(4), "album", "2004", 7, 5),
    )
    hints = mb.DiscHints(discs=1, discs_known=False, totals={}, at_least={1: 1})
    found = await mb.match_unknown_size(_first_track(), hints)
    assert found.release is not None and found.release.total_tracks == 10

    hints = mb.DiscHints(discs=2, discs_known=True, totals={}, at_least={1: 1})
    found = await mb.match_unknown_size(_first_track(), hints)
    assert found.release is not None and found.release.total_discs == 2

    editions(
        _edition(_rid(1), "album", None, 10),
        _edition(_rid(2), "album", "2000", 10),
        _edition(_rid(5), "album", "2005", 12),
    )
    found = await mb.match_unknown_size(_first_track(), _hints(1))
    assert [(c.total_tracks, c.release_year) for c in found.choices] == [(10, 2000), (12, 2005)]


# ------------------------------------------------------------------ change edition


def _sizes(found: mb.IncompleteMatch) -> list[tuple[str, int, int, int | None]]:
    return [(c.ref, c.total_tracks, c.total_discs, c.release_year) for c in found.choices]


NORTHERN_GROUP = "4c75e77d-9959-5307-a607-194725e54a1d"


async def test_editions_of_a_known_group_need_no_search(fake) -> None:
    f = fake("search_northern.json")
    found = await mb.editions(_first_track(), _hints(4), group_id=NORTHERN_GROUP)

    assert [c.total_tracks for c in found.choices] == [10, 11, 13]
    assert f.kinds == ["browse"]


async def test_editions_without_a_group_search_by_title(fake) -> None:
    f = fake("search_northern.json")
    reference = make_ref("Northern Lights", "Aurora Vale", [201.0])
    found = await mb.editions(reference, _hints(4))

    assert [c.total_tracks for c in found.choices] == [10, 11, 13]
    assert f.kinds == ["search", "browse"]


async def test_editions_ignore_the_size_in_the_tags(editions) -> None:
    """Twelve files tagged "x of 12", "disc 1 of 1" may come from the double album."""
    editions(
        _edition(_rid(1), "album", "1997", 12),
        _edition(_rid(2), "album", "2017", 12, 11),
        _edition(_rid(3), "album", "1998", 11),
    )
    hints = mb.DiscHints(discs=1, discs_known=True, totals={1: 12}, at_least={1: 12})
    found = await mb.editions(_first_track(), hints, group_id="album", current_id=_rid(1))

    assert _sizes(found) == [(_rid(1), 12, 1, 1997), (_rid(2), 23, 2, 2017)]


async def test_editions_need_every_disc_with_files(editions) -> None:
    editions(
        _edition(_rid(1), "album", "1997", 12),
        _edition(_rid(2), "album", "2017", 12, 11),
        _edition(_rid(3), "album", "2018", 12, 3),
    )
    # The tags claim three discs; only the discs that have files count.
    hints = mb.DiscHints(discs=3, discs_known=True, totals={}, at_least={2: 5})
    found = await mb.editions(_first_track(), hints, group_id="album")

    assert _sizes(found) == [(_rid(2), 23, 2, 2017)]


async def test_editions_show_the_oldest_of_a_size_or_the_stored_one(editions) -> None:
    editions(
        _edition(_rid(1), "album", None, 10),
        _edition(_rid(2), "album", "2000", 10),
        _edition(_rid(3), "album", "2003", 10),
        _edition(_rid(4), "album", "2005", 12),
    )
    reference = _first_track()
    reference.release_year = 2003  # the year in the tags does not matter here
    found = await mb.editions(reference, _hints(1), group_id="album")
    assert _sizes(found) == [(_rid(2), 10, 1, 2000), (_rid(4), 12, 1, 2005)]

    found = await mb.editions(reference, _hints(1), group_id="album", current_id=_rid(3))
    assert _sizes(found) == [(_rid(3), 10, 1, 2003), (_rid(4), 12, 1, 2005)]


@pytest.mark.parametrize("group", ["album", None])
async def test_editions_ask_for_the_stored_one_missing_from_the_answers(
    editions, monkeypatch, group: str | None
) -> None:
    editions(
        _edition(_rid(1), "album", "2000", 10),
        _edition(_rid(2), "other", "2001", 3),
    )
    inner, calls = fetch.get_json, []

    async def get_json(url: str, *, params: dict, **kw: Any) -> dict:
        calls.append(url)
        data = await inner(url, params=params, **kw)
        if "query" in params:
            return {"releases": data["releases"][:1]}
        return data

    monkeypatch.setattr(fetch, "get_json", get_json)
    found = await mb.editions(_first_track(), _hints(5), group_id=group, current_id=_rid(2))

    assert _sizes(found) == [(_rid(2), 3, 1, 2001), (_rid(1), 10, 1, 2000)]
    assert len(calls) <= mb.MAX_REQUESTS_PER_ALBUM


async def test_editions_leave_out_a_stored_one_deleted_from_musicbrainz(
    editions, monkeypatch
) -> None:
    editions(_edition(_rid(1), "album", "2000", 10))
    inner = fetch.get_json

    async def get_json(url: str, **kw: Any) -> dict:
        if url.endswith(_rid(9)):
            raise fetch.FetchError("404", status=404)
        return await inner(url, **kw)

    monkeypatch.setattr(fetch, "get_json", get_json)
    found = await mb.editions(_first_track(), _hints(1), group_id="album", current_id=_rid(9))

    assert _sizes(found) == [(_rid(1), 10, 1, 2000)]
