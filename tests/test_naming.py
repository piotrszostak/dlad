"""T03: file naming (app/naming.py)."""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path
from typing import Any

import pytest

from app import naming
from app.models import (
    TEMPLATE_DEFAULT,
    TEMPLATE_FLAT,
    TEMPLATE_WITH_YEAR,
    LayoutMode,
    PathResult,
    ReleaseMeta,
    TrackMeta,
    from_dict,
)

FIXTURES = Path(__file__).parent / "fixtures" / "naming"


def load(name: str) -> Any:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def release(name: str) -> ReleaseMeta:
    return from_dict(ReleaseMeta, load(name))


def track(
    title: str = "Tytuł", artist: str = "Wykonawca", n: int | None = 1, **kw: Any
) -> TrackMeta:
    return TrackMeta(
        key=kw.pop("key", "k1"),
        video_id="vid",
        chapter_index=None,
        title=title,
        artist=artist,
        duration_s=None,
        track_number=n,
        disc_number=kw.pop("disc_number", None),
        **kw,
    )


def make_release(tracks: list[TrackMeta], **kw: Any) -> ReleaseMeta:
    data: dict[str, Any] = {
        "album": "Album",
        "album_artist": "Wykonawca",
        "release_year": 2020,
        "total_tracks": len(tracks),
        "total_discs": 1,
        "compilation": False,
        "mb_release_id": None,
        "mb_release_group_id": None,
        "tracks": tracks,
    }
    data.update(kw)
    return ReleaseMeta(**data)


def album_paths(
    rel: ReleaseMeta,
    template: str = TEMPLATE_DEFAULT,
    *,
    tracks: list[TrackMeta] | None = None,
    existing: set[str] | None = None,
    policy: str = "skip",
    folder_override: str | None = None,
    existing_folder: str | None = None,
    ext: str = "opus",
) -> dict[str, PathResult]:
    return naming.build_paths(
        layout=LayoutMode.ALBUM,
        release=rel,
        tracks=rel.tracks if tracks is None else tracks,
        template=template,
        ext=ext,
        playlist_name=None,
        folder_override=folder_override,
        existing_folder=existing_folder,
        existing=existing or set(),
        collision_policy=policy,  # type: ignore[arg-type]
    )


def test_existing_folder_is_used_exactly() -> None:
    rel = make_release([track("Airbag")], album="OK Computer: OKNOTOK")
    folder = "Radiohead/OK Computer: OKNOTOK..."  # not a name dlad would create
    result = album_paths(rel, existing_folder=folder)
    path = next(iter(result.values()))
    assert path.rel_path == f"{folder}/01 - Airbag.opus" and not path.problems
    clash = album_paths(rel, existing_folder=folder, existing={path.rel_path})
    assert next(iter(clash.values())).collision
    # A folder typed by the user wins.
    typed = album_paths(rel, existing_folder=folder, folder_override="A/B")
    assert next(iter(typed.values())).rel_path == "A/B/01 - Airbag.opus"


def test_existing_folder_counts_towards_the_length_limit() -> None:
    folder = "A" * 80 + "/" + "B" * 80
    result = album_paths(make_release([track("T" * 120)]), existing_folder=folder)
    path = next(iter(result.values())).rel_path
    assert path.startswith(folder + "/01 - T")
    check_limits(path)


def single_path(t: TrackMeta, *, existing: set[str] | None = None) -> PathResult:
    result = naming.build_paths(
        layout=LayoutMode.SINGLE,
        release=None,
        tracks=[t],
        template=TEMPLATE_DEFAULT,
        ext="m4a",
        playlist_name=None,
        folder_override=None,
        existing=existing or set(),
    )
    return result[t.key]


def check_limits(path: str) -> None:
    assert len(path) <= naming.MAX_REL_PATH_CHARS
    for part in path.split("/"):
        assert 0 < len(part.encode("utf-8")) <= naming.MAX_COMPONENT_BYTES
        assert part not in (".", "..")
        assert not part.endswith((".", " "))


# ---------------------------------------------------------------- templates


def test_one_disc_album_default_template() -> None:
    paths = album_paths(release("album_1disc.json"))
    rels = [p.rel_path for p in paths.values()]
    assert rels[0] == "Kult/Kalambur/01 - Gdy nie ma dzieci.opus"
    assert rels[1] == "Kult/Kalambur/02 - Arahja ⧸ Wersja 2.opus"
    assert all(not p.collision for p in paths.values())


def test_two_disc_album_has_disc_prefix_and_no_collisions() -> None:
    paths = album_paths(release("album_2disc.json"))
    rels = [p.rel_path for p in paths.values()]
    assert rels == [
        "Pink Floyd/The Wall/1-01 - In the Flesh？.opus",
        "Pink Floyd/The Wall/1-02 - The Thin Ice.opus",
        "Pink Floyd/The Wall/2-01 - Hey You.opus",
        "Pink Floyd/The Wall/2-02 - Is There Anybody Out There？.opus",
    ]


def test_disc_number_ignored_for_single_disc_release() -> None:
    t = track(disc_number=1)
    paths = album_paths(make_release([t], total_discs=1))
    assert paths["k1"].rel_path == "Wykonawca/Album/01 - Tytuł.opus"


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        (TEMPLATE_DEFAULT, "Pink Floyd/The Wall/2-01 - Hey You.mp3"),
        (TEMPLATE_WITH_YEAR, "Pink Floyd/The Wall (1979)/2-01 - Hey You.mp3"),
        (TEMPLATE_FLAT, "Pink Floyd - The Wall/2-01 Hey You.mp3"),
    ],
)
def test_builtin_templates(template: str, expected: str) -> None:
    rel = release("album_2disc.json")
    paths = album_paths(rel, template, ext="mp3")
    assert paths["vid00000021"].rel_path == expected


def test_with_year_template_without_year_has_no_brackets() -> None:
    t = track()
    paths = album_paths(make_release([t], release_year=None), TEMPLATE_WITH_YEAR)
    assert paths["k1"].rel_path == "Wykonawca/Album/01 - Tytuł.opus"


def test_preview_template_examples() -> None:
    assert naming.preview_template(TEMPLATE_WITH_YEAR) == [
        "Wykonawca/Album (2024)/01 - Tytuł utworu",
        "Wykonawca/Album (2024)/2-01 - Tytuł utworu",
        "Wykonawca/Album/01 - Tytuł utworu",
    ]
    assert naming.preview_template(TEMPLATE_FLAT)[1] == "Wykonawca - Album/2-01 Tytuł utworu"


def test_preview_template_invalid_raises_value_error() -> None:
    with pytest.raises(ValueError, match="Błędny szablon"):
        naming.preview_template("%(title)s %(track_number)Q")


def test_unknown_field_renders_empty() -> None:
    t = track()
    paths = album_paths(make_release([t]), "%(album_artist)s/%(genre)s/%(title)s")
    assert paths["k1"].rel_path == "Wykonawca/Tytuł.opus"


# ---------------------------------------------------------------- artists


def test_guest_in_title_and_artist_stays_in_album_artist_folder() -> None:
    paths = album_paths(release("album_1disc.json"))
    assert paths["vid00000003"].rel_path == "Kult/Kalambur/03 - Piosenka (feat. Gość).opus"
    assert paths["vid00000004"].rel_path.startswith("Kult/Kalambur/04 - ")


def test_artist_field_available_in_template() -> None:
    rel = release("album_1disc.json")
    paths = album_paths(rel, "%(album_artist)s/%(track_number)02d %(artist)s - %(title)s")
    assert paths["vid00000003"].rel_path == "Kult/03 Kult feat. Gość - Piosenka (feat. Gość).opus"


@pytest.mark.parametrize(
    ("artist", "first"),
    [
        ("A feat. B", "A"),
        ("A, B", "A"),
        ("A ft. B", "A"),
        ("A (feat. B)", "A"),
        ("A featuring B, C", "A"),
        ("Simon & Garfunkel", "Simon & Garfunkel"),
    ],
)
def test_first_artist(artist: str, first: str) -> None:
    assert naming.first_artist(artist) == first


def test_unmatched_single_fixed_layout() -> None:
    result = single_path(track("Nowa piosenka", "Kult feat. Gość", n=5))
    assert result.rel_path == "Kult/Single/Nowa piosenka.m4a"


def test_matched_single_uses_album_template() -> None:
    t = track("Hit", "A, B", n=3)
    rel = make_release([t], album="Płyta", album_artist="A")
    paths = album_paths(rel, tracks=[t])
    assert paths["k1"].rel_path == "A/Płyta/03 - Hit.opus"


def test_album_layout_without_release_falls_back_to_single() -> None:
    t = track("Hit", "A feat. B")
    result = naming.build_paths(
        layout=LayoutMode.ALBUM,
        release=None,
        tracks=[t],
        template=TEMPLATE_DEFAULT,
        ext="opus",
        playlist_name=None,
        folder_override=None,
        existing=set(),
    )["k1"]
    assert result.rel_path == "A/Single/Hit.opus"
    assert result.problems


def test_playlist_fixed_layout() -> None:
    data = load("playlist.json")
    tracks = [from_dict(TrackMeta, t) for t in data["tracks"]]
    paths = naming.build_paths(
        layout=LayoutMode.PLAYLIST,
        release=None,
        tracks=tracks,
        template=TEMPLATE_FLAT,
        ext="opus",
        playlist_name=data["playlist_name"],
        folder_override=None,
        existing=set(),
    )
    rels = [p.rel_path for p in paths.values()]
    folder = "Playlisty/Moja składanka： lato⧸2024"
    assert rels == [
        f"{folder}/01 - Artist A feat. B - Song A.opus",
        f"{folder}/02 - Artist C - Song B.opus",
        f"{folder}/03 - Artist D - Song C 🎵.opus",
    ]


# ---------------------------------------------------------------- cleaning


def test_slash_in_values_never_creates_folders() -> None:
    t = track("AC/DC: Live", "x")
    rel = make_release([t], album="Back/Black", album_artist="AC/DC")
    path = album_paths(rel)["k1"]
    assert path.rel_path == "AC⧸DC/Back⧸Black/01 - AC⧸DC： Live.opus"
    assert "zamieniono niedozwolone znaki" in path.problems


FILE_CHARS = "zamieniono niedozwolone znaki"
FOLDER_CHARS = "zamieniono niedozwolone znaki w nazwie folderu"


@pytest.mark.parametrize(
    ("album", "title", "expected"),
    [
        ("Bach: Goldberg", "Aria", [FOLDER_CHARS]),
        ("Goldberg", "Aria: da capo", [FILE_CHARS]),
        ("Bach: Goldberg", "Aria: da capo", [FILE_CHARS, FOLDER_CHARS]),
        ("Goldberg", "Aria", []),
    ],
)
def test_replaced_characters_say_folder_or_file(album: str, title: str, expected: list) -> None:
    rel = make_release([track(title, "Kimiko")], album=album, album_artist="Kimiko")
    assert album_paths(rel)["k1"].problems == expected


def test_replaced_characters_outside_the_path_are_not_reported() -> None:
    # The default template has no track artist, so its slash never reaches the disk.
    rel = make_release([track("Aria", "AC/DC")], album="Goldberg", album_artist="Kimiko")
    assert album_paths(rel)["k1"].problems == []


@pytest.mark.parametrize("name", ["CON", "nul", "COM1", "LPT9", "aux.txt", "CON "])
def test_reserved_windows_names(name: str) -> None:
    clean = naming.sanitize_component(name)
    assert clean.split(".")[0].upper() not in {"CON", "NUL", "COM1", "LPT9", "AUX"}


def test_reserved_name_as_album_folder() -> None:
    rel = release("album_no_year.json")
    rel = replace(rel, album="CON")
    path = album_paths(rel)["vid00000031"]
    assert path.rel_path == "Zespół/CON_/01 - CON.opus"
    assert "zmieniono nazwę zarezerwowaną w Windows" in path.problems


def test_dot_dot_and_trailing_dots() -> None:
    assert naming.sanitize_component("..") == "_"
    assert naming.sanitize_component(".") == "_"
    assert naming.sanitize_component("Demo..") == "Demo"
    t = track("..", "x")
    rel = make_release([t], album="..", album_artist="..")
    path = album_paths(rel)["k1"].rel_path
    assert ".." not in path.split("/")
    check_limits(path)
    no_year = album_paths(release("album_no_year.json"))["vid00000031"].rel_path
    assert no_year == "Zespół/Demo…/01 - CON.opus"


# User decision 2026-12-13 (docs/decyzje.md): a run of 3+ dots in a file or
# folder name becomes "…" (U+2026) before the Windows trailing-dot strip.
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("...", "…"),
        ("... (Indios bravos remix)", "… (Indios bravos remix)"),
        ("Wait....", "Wait…"),
        ("...And Justice for All", "…And Justice for All"),
        ("Demo...", "Demo…"),
        ("A...B", "A…B"),
        ("Demo..", "Demo"),
    ],
)
def test_three_dots_become_ellipsis(text: str, expected: str) -> None:
    assert naming.sanitize_component(text) == expected


def test_ellipsis_title_in_track_file_name() -> None:
    tracks = [
        track("...", "Abradab", 13, key="t13"),
        track("... (Indios bravos remix)", "Abradab", 8, key="t8"),
    ]
    rel = make_release(tracks, album="Czerwony album", album_artist="Abradab")
    paths = album_paths(rel)
    assert paths["t13"].rel_path == "Abradab/Czerwony album/13 - ….opus"
    assert paths["t8"].rel_path == "Abradab/Czerwony album/08 - … (Indios bravos remix).opus"
    assert "zamieniono niedozwolone znaki" not in paths["t13"].problems
    assert tracks[0].title == "..."  # tags keep the original title


def test_ellipsis_in_album_folder_and_template_literal() -> None:
    rel = make_release([track()], album="...And Justice for All", album_artist="Metallica")
    assert album_paths(rel)["k1"].rel_path == "Metallica/…And Justice for All/01 - Tytuł.opus"
    literal = album_paths(make_release([track()]), "%(album)s.../%(title)s")["k1"].rel_path
    assert literal == "Album…/Tytuł.opus"


def test_preview_template_uses_ellipsis() -> None:
    assert naming.preview_template("%(title)s...")[0] == "Tytuł utworu…"


def test_hard_titles_are_safe() -> None:
    for title in load("hard_titles.json")["titles"]:
        clean = naming.sanitize_component(title)
        assert clean
        assert not set(clean) & set('/\\:*?"<>|\0\n\t')
        assert not clean.endswith((".", " "))
        assert not clean.startswith((".", " "))
        assert naming.sanitize_component(clean) == clean  # idempotent
        t = track(title, title)
        check_limits(album_paths(make_release([t], album=title, album_artist=title))["k1"].rel_path)


def test_emoji_kept() -> None:
    t = track("Fire 🔥🎸", "x")
    assert album_paths(make_release([t]))["k1"].rel_path == "Wykonawca/Album/01 - Fire 🔥🎸.opus"


# ---------------------------------------------------------------- length limits


def test_polish_letters_component_byte_limit() -> None:
    title = "ż" * 200  # 400 bytes in UTF-8
    t = track(title, "x")
    rel = make_release([t], album="A", album_artist="B")
    path = album_paths(rel)["k1"]
    check_limits(path.rel_path)
    name = path.rel_path.split("/")[-1]
    assert name.startswith("01 - ż") and name.endswith(".opus")
    assert "skrócono tytuł" in path.problems
    assert len(name.encode("utf-8")) <= 255


def test_sanitize_component_byte_limit() -> None:
    clean = naming.sanitize_component("ą" * 300)
    assert len(clean.encode("utf-8")) <= 255
    assert clean == "ą" * 127


def test_long_title_shortened_first() -> None:
    t = track("T" * 300, "x")
    rel = make_release([t], album="Album" * 10, album_artist="Artist")
    path = album_paths(rel)["k1"]
    parts = path.rel_path.split("/")
    check_limits(path.rel_path)
    assert parts[0] == "Artist" and parts[1] == "Album" * 10
    assert parts[2].startswith("01 - TTT") and parts[2].endswith(".opus")
    assert len(path.rel_path) == 200
    assert path.problems == ["skrócono tytuł"]


def test_album_shortened_after_title_then_artist() -> None:
    t = track("T" * 300, "x")
    rel = make_release([t], album="A" * 300, album_artist="R" * 300)
    path = album_paths(rel)["k1"]
    check_limits(path.rel_path)
    artist, album, name = path.rel_path.split("/")
    assert name.startswith("01 - ") and name.endswith(".opus")
    assert "skrócono tytuł" in path.problems
    assert "skrócono nazwę albumu" in path.problems
    assert "skrócono nazwę wykonawcy" in path.problems
    assert len(album) >= 20 and len(artist) >= 20


def test_very_long_artist_name() -> None:
    t = track("Krótki", "x")
    rel = make_release([t], album="Płyta", album_artist="Wykonawca" * 40)
    path = album_paths(rel)["k1"]
    check_limits(path.rel_path)
    artist, album, name = path.rel_path.split("/")
    assert album == "Płyta"
    assert name == "01 - Krótki.opus"
    assert "skrócono nazwę wykonawcy" in path.problems


# ---------------------------------------------------------------- overrides


def test_folder_and_name_override_are_cleaned() -> None:
    t = track(name_override="Mój: plik.opus")
    rel = make_release([t])
    path = album_paths(rel, folder_override="../Kult/ Kalambur.. /")["k1"]
    assert path.rel_path == "Kult/Kalambur/Mój： plik.opus"


def test_long_folder_override_shortened() -> None:
    t = track("Tytuł")
    path = album_paths(make_release([t]), folder_override="W" * 300 + "/" + "A" * 300)["k1"]
    check_limits(path.rel_path)
    assert path.rel_path.endswith("/01 - Tytuł.opus")


# ---------------------------------------------------------------- collisions


def test_collision_skip_is_case_insensitive() -> None:
    t = track()
    existing = {"wykonawca/album/01 - tytuł.opus"}
    path = album_paths(make_release([t]), existing=existing)["k1"]
    assert path.collision
    assert path.rel_path == "Wykonawca/Album/01 - Tytuł.opus"
    assert "plik już istnieje" in path.problems


def test_collision_overwrite_keeps_name() -> None:
    t = track()
    existing = {"Wykonawca/Album/01 - Tytuł.opus"}
    path = album_paths(make_release([t]), existing=existing, policy="overwrite")["k1"]
    assert path.collision
    assert path.rel_path == "Wykonawca/Album/01 - Tytuł.opus"


def test_collision_number_picks_free_name() -> None:
    t = track()
    existing = {"Wykonawca/Album/01 - Tytuł.opus", "Wykonawca/Album/01 - Tytuł (2).opus"}
    path = album_paths(make_release([t]), existing=existing, policy="number")["k1"]
    assert not path.collision
    assert path.rel_path == "Wykonawca/Album/01 - Tytuł (3).opus"


def test_collision_number_at_length_limit() -> None:
    t = track("T" * 300)
    rel = make_release([t])
    first = album_paths(rel)["k1"].rel_path
    assert len(first) == 200
    path = album_paths(rel, existing={first}, policy="number")["k1"]
    check_limits(path.rel_path)
    assert path.rel_path.endswith("T (2).opus")
    assert len(path.rel_path) == 200


def test_collision_within_batch() -> None:
    a = track("Same", key="a")
    b = track("Same", key="b")
    rel = make_release([a, b])
    skip = album_paths(rel)
    assert not skip["a"].collision and skip["b"].collision
    numbered = album_paths(rel, policy="number")
    assert numbered["b"].rel_path == "Wykonawca/Album/01 - Same (2).opus"


def test_existing_paths_with_backslashes() -> None:
    t = track()
    path = album_paths(make_release([t]), existing={"Wykonawca\\Album\\01 - Tytuł.opus"})["k1"]
    assert path.collision
