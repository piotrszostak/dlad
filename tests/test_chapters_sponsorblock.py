"""T19: SponsorBlock options and lookup, chapters as tracks, cutting chapters (no network)."""

from __future__ import annotations

import json
import shutil
import subprocess
from array import array
from pathlib import Path
from typing import Any

import httpx
import pytest

from app import config, db, fetch, paths, settings
from app import preview as pv
from app.models import AudioOrigin, LayoutMode, Source
from app.worker import download
from tests.test_preview import World, _drain, settled, world  # noqa: F401 - fixture

VIDEO_ID = "AAAAAAAAAAA"
VIDEO_URL = f"https://www.youtube.com/watch?v={VIDEO_ID}"


def _payload(tmp_dir: Path, **extra: Any) -> dict:
    payload = {
        "track_key": "k",
        "video_id": VIDEO_ID,
        "url": VIDEO_URL,
        "format": "opus",
        "tmp_dir": str(tmp_dir),
        "sponsorblock": ["music_offtopic", "sponsor"],
        "ydl_extra": {},
    }
    payload.update(extra)
    return payload


@pytest.fixture
def tmp_dir() -> Path:
    path = paths.allowed_roots()[0] / ".dlad-tmp" / "job-t19"
    path.mkdir(parents=True)
    return path


def _keys(opts: dict) -> list[str]:
    return [pp["key"] for pp in opts["postprocessors"]]


# ---------------------------------------------------------------- yt-dlp options


def test_sponsorblock_only_for_videos(tmp_dir: Path) -> None:
    opts = download.build_ydl_opts(_payload(tmp_dir))
    assert _keys(opts) == ["SponsorBlock", "FFmpegExtractAudio"]  # cut_segments cuts
    sb = opts["postprocessors"][0]
    assert sb["when"] == "after_filter" and sb["categories"] == ["music_offtopic", "sponsor"]

    official = _payload(tmp_dir, url=f"https://music.youtube.com/watch?v={VIDEO_ID}")
    assert _keys(download.build_ydl_opts(official)) == ["FFmpegExtractAudio"]
    assert _keys(download.build_ydl_opts(_payload(tmp_dir, sponsorblock=None))) == [
        "FFmpegExtractAudio"
    ]
    assert _keys(download.build_ydl_opts(_payload(tmp_dir, sponsorblock=[]))) == [
        "FFmpegExtractAudio"
    ]


def test_sponsorblock_categories_filtered(tmp_dir: Path) -> None:
    cats = download.sponsorblock_categories(
        _payload(tmp_dir, sponsorblock=["chapter", "poi_highlight", "Bad;rm", 5, "intro"])
    )
    assert cats == ["intro"]


def test_chapters_only_fetch_segments(tmp_dir: Path) -> None:
    payload = _payload(tmp_dir, chapters=[{"track_key": "a", "start_s": 0, "end_s": 10}])
    assert _keys(download.build_ydl_opts(payload)) == ["SponsorBlock", "FFmpegExtractAudio"]


def test_mp3_to_cut_is_not_encoded_by_ytdlp(tmp_dir: Path) -> None:
    chapters = [{"track_key": "a", "start_s": 0, "end_s": 10}]
    assert _keys(download.build_ydl_opts(_payload(tmp_dir, format="mp3"))) == ["SponsorBlock"]
    payload = _payload(tmp_dir, format="mp3", sponsorblock=None, chapters=chapters)
    assert _keys(download.build_ydl_opts(payload)) == []
    payload = _payload(tmp_dir, format="mp3", sponsorblock=None)
    assert _keys(download.build_ydl_opts(payload)) == ["FFmpegExtractAudio"]


# ---------------------------------------------------------------- cut ranges


def test_removed_ranges_and_pieces() -> None:
    chapters = [
        {"category": "music_offtopic", "start_time": 0.0, "end_time": 12.0},
        {"category": "sponsor", "start_time": 100.0, "end_time": 130.0},
        {"category": "music_offtopic", "start_time": 120.0, "end_time": 140.0},
        {"category": "intro", "start_time": 50.0, "end_time": 60.0},
    ]
    removed = download.removed_ranges(chapters, ["music_offtopic", "sponsor"])
    assert removed == [(0.0, 12.0), (100.0, 140.0)]
    assert download.keep_pieces(0.0, 90.0, removed) == [(12.0, 90.0)]
    assert download.keep_pieces(90.0, 200.0, removed) == [(90.0, 100.0), (140.0, 200.0)]
    assert download.keep_pieces(100.0, 140.0, removed) == []
    assert download.keep_pieces(200.0, 300.0, []) == [(200.0, 300.0)]
    assert pv.cut_within([[0.0, 12.0], [100.0, 140.0]], 90.0, 200.0) == 40.0
    assert pv.merge_ranges([[5, 8], [0, 6], [10, 9]]) == [[0.0, 8.0]]


def _duration(path: Path) -> float:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )
    return float(out.stdout.strip())


def _codec(path: Path) -> str:
    out = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "stream=codec_name", "-of", "csv=p=0",
         str(path)],
        capture_output=True,
        text=True,
        timeout=30,
        check=True,
    )  # fmt: skip
    return out.stdout.strip()


def test_cut_pieces_without_encoding(sine_files: dict[str, Path], tmp_dir: Path) -> None:
    src = Path(shutil.copy2(sine_files["opus"], tmp_dir / "src.opus"))
    target = tmp_dir / "out.opus"
    download.cut_pieces(src, [(0.5, 1.5), (2.0, 2.5)], target)
    assert abs(_duration(target) - 1.5) < 0.15
    assert sorted(p.name for p in tmp_dir.iterdir()) == ["out.opus", "src.opus"]


# Marked audio: 500 Hz is the music, 3 kHz marks the parts that have to go.
MARKED_CUTS = [(3.3, 5.7), (8.4, 9.9)]
MARKED_KEPT = [(0.0, 3.3), (5.7, 8.4), (9.9, 12.0)]


def _marked_file(target: Path, *codec: str) -> Path:
    marked = "+".join(f"between(t,{a},{b})" for a, b in MARKED_CUTS)
    source = f"aevalsrc='0.2*sin(2*PI*t*if({marked},3000,500))':s=48000:d=12"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", source, *codec, str(target)],
        timeout=60,
        check=True,
    )
    return target


def _above_2khz(path: Path) -> list[float]:
    """Peak above 2 kHz (0..1) of every 10 ms of the decoded file."""
    out = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-af", "highpass=f=2000,highpass=f=2000",
         "-ac", "1", "-ar", "48000", "-f", "s16le", "-"],
        capture_output=True,
        timeout=60,
        check=True,
    )  # fmt: skip
    samples = array("h", out.stdout)
    return [max(map(abs, samples[i : i + 480])) / 32768 for i in range(0, len(samples), 480)]


def _marked_left_s(path: Path) -> float:
    return sum(0.01 for peak in _above_2khz(path) if peak > 0.05)


@pytest.mark.parametrize(
    ("ext", "codec"), [("opus", ["-c:a", "libopus"]), ("m4a", ["-c:a", "aac", "-b:a", "128k"])]
)
def test_cut_pieces_leaves_nothing_of_the_cut_parts(
    tmp_dir: Path, ext: str, codec: list[str]
) -> None:
    src = _marked_file(tmp_dir / f"src.{ext}", *codec)
    target = tmp_dir / f"out.{ext}"
    download.cut_pieces(src, MARKED_KEPT, target)
    assert _marked_left_s(target) < 0.1  # was up to 1 s per join in opus (an Ogg page)
    assert abs(_duration(target) - 8.1) < 0.1
    single = tmp_dir / f"single.{ext}"
    download.cut_pieces(src, [MARKED_KEPT[1]], single)
    assert _marked_left_s(single) < 0.1
    assert abs(_duration(single) - 2.7) < 0.1


def test_mp3_joins_do_not_click(tmp_dir: Path) -> None:
    # Pulsing noise below 700 Hz: anything above 2 kHz is a click. Mp3 frames borrow bits from the
    # frames before them, so mp3 frames cut out and joined without encoding peak at about 0.03 here.
    noise = (
        "anoisesrc=d=21:c=pink:r=48000:seed=7:a=0.8," + "lowpass=f=700," * 4 + "tremolo=f=5:d=0.9"
    )
    src = tmp_dir / "src.mp3"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", noise, "-c:a", "libmp3lame", "-q:a", "0",
         str(src)],
        timeout=60,
        check=True,
    )  # fmt: skip
    pieces = [(i * 2 + 0.1, i * 2 + 1.437 + 0.013 * i) for i in range(10)]
    target = tmp_dir / "out.mp3"
    download.cut_pieces(src, pieces, target)
    assert max(_above_2khz(target)[5:-5]) < 0.003
    assert abs(_duration(target) - sum(b - a for a, b in pieces)) < 0.2


class FakeYDL:
    """yt_dlp.YoutubeDL stand-in: 'downloads' a 3 s sine file with SponsorBlock segments."""

    source: Path

    def __init__(self, opts: dict) -> None:
        self.opts = opts

    def __enter__(self) -> FakeYDL:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def extract_info(self, url: str, download: bool = True) -> dict:
        stem = self.opts["outtmpl"]["default"].replace(".%(ext)s", "")
        out = Path(self.opts["paths"]["home"]) / f"{stem}.opus"
        shutil.copy2(self.source, out)
        return {
            "id": VIDEO_ID,
            "acodec": "opus",
            "duration": 3,
            "requested_downloads": [{"filepath": str(out)}],
            "sponsorblock_chapters": [
                {"category": "music_offtopic", "start_time": 0.0, "end_time": 0.5},
                {"category": "music_offtopic", "start_time": 2.0, "end_time": 3.0},
            ],
        }


def test_download_chapters_cuts_each_chapter(
    sine_files: dict[str, Path], tmp_dir: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yt_dlp

    FakeYDL.source = sine_files["opus"]
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeYDL)
    events: list[dict] = []
    chapters = [
        {"track_key": f"{VIDEO_ID}#c1", "index": 1, "title": "A", "start_s": 0.0, "end_s": 1.5},
        {"track_key": f"{VIDEO_ID}#c2", "index": 2, "title": "B", "start_s": 0.8, "end_s": 2.5},
        {"track_key": f"{VIDEO_ID}#c3", "index": 3, "title": "C", "start_s": 2.0, "end_s": 3.0},
    ]
    result = download.download_chapters(_payload(tmp_dir, chapters=chapters), events.append)
    assert result["reencoded"] is False
    assert set(result["paths"]) == {f"{VIDEO_ID}#c1", f"{VIDEO_ID}#c2"}  # c3 is all cut away
    first = Path(result["paths"][f"{VIDEO_ID}#c1"])
    assert first.parent == tmp_dir and first.name == f"{VIDEO_ID}_c1.opus"
    assert abs(_duration(first) - 1.0) < 0.15
    assert not (tmp_dir / f"{VIDEO_ID}-full.opus").exists()  # the whole video is removed
    assert any("w całości" in e.get("message", "") for e in events if e["type"] == "log")


class FakeVideoYDL(FakeYDL):
    """One video with the marked audio; the segments are set per test."""

    segments: list[tuple[float, float]]

    def extract_info(self, url: str, download: bool = True) -> dict:
        info = super().extract_info(url, download)
        cuts = [
            {"category": "music_offtopic", "start_time": a, "end_time": b} for a, b in self.segments
        ]
        return {**info, "duration": 12, "sponsorblock_chapters": cuts}


@pytest.fixture
def video(tmp_dir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> type[FakeVideoYDL]:
    import yt_dlp

    FakeVideoYDL.source = _marked_file(tmp_path / "video.opus", "-c:a", "libopus")
    FakeVideoYDL.segments = MARKED_CUTS
    monkeypatch.setattr(yt_dlp, "YoutubeDL", FakeVideoYDL)
    return FakeVideoYDL


def test_download_track_cuts_segments(tmp_dir: Path, video: type[FakeVideoYDL]) -> None:
    result = download.download_track(_payload(tmp_dir), lambda e: None)
    out = Path(result["path"])
    assert out == tmp_dir / "k.opus"
    assert [p.name for p in tmp_dir.iterdir()] == ["k.opus"]  # the uncut file is removed
    assert _marked_left_s(out) < 0.1
    assert abs(_duration(out) - 8.1) < 0.1 and abs(result["duration_s"] - 8.1) < 0.001


def test_download_track_mp3(tmp_dir: Path, video: type[FakeVideoYDL]) -> None:
    for segments, length in ((MARKED_CUTS, 8.1), ([], 12.0), ([(0.0, 12.0)], 12.0)):
        video.segments = segments
        out = Path(download.download_track(_payload(tmp_dir, format="mp3"), lambda e: None)["path"])
        assert [p.name for p in tmp_dir.iterdir()] == ["k.mp3"]
        assert _codec(out) == "mp3"
        assert abs(_duration(out) - length) < 0.1
        if segments == MARKED_CUTS:
            assert _marked_left_s(out) < 0.1


def test_download_chapters_mp3(tmp_dir: Path, video: type[FakeVideoYDL]) -> None:
    chapters = [
        {"track_key": f"{VIDEO_ID}#c1", "index": 1, "title": "A", "start_s": 0.0, "end_s": 7.0},
        {"track_key": f"{VIDEO_ID}#c2", "index": 2, "title": "B", "start_s": 7.0, "end_s": 12.0},
    ]
    payload = _payload(tmp_dir, format="mp3", chapters=chapters)
    result = download.download_chapters(payload, lambda e: None)
    assert sorted(p.name for p in tmp_dir.iterdir()) == [f"{VIDEO_ID}_c1.mp3", f"{VIDEO_ID}_c2.mp3"]
    for key, length in (("c1", 4.6), ("c2", 3.5)):
        out = Path(result["paths"][f"{VIDEO_ID}#{key}"])
        assert _codec(out) == "mp3"
        assert abs(_duration(out) - length) < 0.1 and _marked_left_s(out) < 0.1


def test_download_track_cuts_first_and_last_segment(
    tmp_dir: Path, video: type[FakeVideoYDL]
) -> None:
    video.segments = [(0.0, 3.0), (10.0, 12.0)]
    result = download.download_track(_payload(tmp_dir), lambda e: None)
    assert abs(_duration(Path(result["path"])) - 7.0) < 0.1


def test_download_track_without_or_with_only_segments_stays_whole(
    tmp_dir: Path, video: type[FakeVideoYDL]
) -> None:
    for segments, logs in (([], 0), ([(0.0, 12.0)], 1)):
        video.segments = segments
        events: list[dict] = []
        result = download.download_track(_payload(tmp_dir), events.append)
        assert abs(_duration(Path(result["path"])) - 12.0) < 0.1 and result["duration_s"] == 12
        assert sum("cały film" in e["message"] for e in events if e["type"] == "log") == logs


# ---------------------------------------------------------------- chapter titles


def test_chapter_titles() -> None:
    assert pv.chapter_titles(["01. Airbag", "02. Paranoid Android", "03 - Subterranean"]) == [
        ("", "Airbag"),
        ("", "Paranoid Android"),
        ("", "Subterranean"),
    ]
    # one numbered title alone keeps its number
    assert pv.chapter_titles(["Intro", "99 Problems", "Outro"])[1] == ("", "99 Problems")
    assert pv.chapter_titles(["1) A - X", "2) B - Y", "3) C - Z"]) == [
        ("A", "X"),
        ("B", "Y"),
        ("C", "Z"),
    ]
    assert pv.chapter_titles(["", "Two", "Three"])[0] == ("", "Rozdział 1")
    assert pv.album_title("Radiohead - OK Computer (Full Album)") == "Radiohead - OK Computer"
    assert pv.album_title("Kid A [FULL ALBUM]") == "Kid A"


def _chapters(*titles: str, length: float = 200.0) -> list[dict]:
    return [
        {"start_time": i * length, "end_time": (i + 1) * length, "title": t}
        for i, t in enumerate(titles)
    ]


def test_album_chapters_rules() -> None:
    assert pv.album_chapters({"chapters": _chapters("a", "b", "c")}) is not None
    assert pv.album_chapters({"chapters": _chapters("a", "b")}) is None
    assert pv.album_chapters({"chapters": _chapters("a", "b", "c", length=60)}) is None
    assert pv.album_chapters({"chapters": _chapters(*"abcdefghijkl", length=40)}) is None
    assert pv.album_chapters({"chapters": None}) is None


def test_chapter_release_maps_tracks() -> None:
    info = {"title": "Radiohead - OK Computer (Full Album)", "release_year": 1997}
    chapters = pv.album_chapters({"chapters": _chapters("01. Airbag", "02. Paranoid", "03. Exit")})
    assert chapters is not None
    rel = pv.chapter_release(info, VIDEO_ID, chapters)
    assert (rel.album, rel.album_artist, rel.release_year) == ("OK Computer", "Radiohead", 1997)
    assert rel.total_tracks == 3
    t = rel.tracks[1]
    assert (t.key, t.video_id, t.chapter_index, t.track_number) == (
        f"{VIDEO_ID}#c2",
        VIDEO_ID,
        2,
        2,
    )
    assert (t.title, t.artist, t.origin) == ("Paranoid", "Radiohead", AudioOrigin.CHAPTER)
    assert (t.chapter_start_s, t.chapter_end_s, t.duration_s) == (200.0, 400.0, 200.0)


# ---------------------------------------------------------------- SponsorBlock lookup


def _sb_transport(answer: Any, status: int = 200) -> list[httpx.Request]:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(status, json=answer)

    fetch.set_transport(httpx.MockTransport(handler))
    return seen


async def test_sponsor_segments_lookup(database: Any) -> None:
    answer = [
        {"videoID": "other000000", "segments": [{"segment": [1, 2], "category": "sponsor"}]},
        {
            "videoID": VIDEO_ID,
            "segments": [
                {"segment": [0.4, 10], "category": "music_offtopic", "videoDuration": 600},
                {"segment": [595, 599.5], "category": "music_offtopic", "videoDuration": 600},
                {"segment": [50, 60], "category": "music_offtopic", "videoDuration": 300},
                {"segment": [70, 80], "category": "intro", "videoDuration": 600},
            ],
        },
    ]
    seen = _sb_transport(answer)
    segments = await pv.sponsor_segments(VIDEO_ID, 600.0, ["music_offtopic"])
    assert segments == [[0.0, 10.0], [595.0, 600.0]]
    url = seen[0].url
    assert url.host == "sponsor.ajay.app" and url.path.startswith("/api/skipSegments/")
    assert len(url.path.rsplit("/", 1)[1]) == 4  # hash prefix, never the video id
    assert VIDEO_ID not in str(url)
    assert json.loads(url.params["categories"]) == ["music_offtopic"]


def test_preview_defaults_cut_every_cuttable_category(database: Any) -> None:
    categories, enabled = pv.sponsorblock_defaults()
    assert categories == list(settings.SPONSORBLOCK_CUT_CATEGORIES)
    assert "hook" in categories and "chapter" not in categories
    assert enabled is True
    settings.update_settings({"sponsorblock_categories": []})
    assert pv.sponsorblock_defaults()[0] == list(settings.SPONSORBLOCK_CUT_CATEGORIES)


async def test_sponsor_segments_none_and_error(database: Any) -> None:
    _sb_transport({"message": "Not Found"}, status=404)
    assert await pv.sponsor_segments(VIDEO_ID, 600.0, ["music_offtopic"]) == []
    _sb_transport({}, status=500)
    assert await pv.sponsor_segments("BBBBBBBBBBB", 600.0, ["music_offtopic"]) is None


# ---------------------------------------------------------------- preview


def _chapter_video(**extra: Any) -> dict:
    info = {
        "id": VIDEO_ID,
        "title": "Radiohead - OK Computer (Full Album)",
        "uploader": "Fan Channel",
        "duration": 600,
        "chapters": _chapters("01. Airbag", "02. Paranoid Android", "03. Subterranean"),
        "thumbnail": f"https://i.ytimg.com/vi/{VIDEO_ID}/maxresdefault.jpg",
    }
    info.update(extra)
    return {"info": info, "info_path": "/data/cache/info/x.info.json", "fetched_at": 123.0}


@pytest.fixture
def segments(monkeypatch: pytest.MonkeyPatch) -> list[list[float]]:
    found: list[list[float]] = [[0.0, 20.0], [390.0, 400.0]]

    async def fake(video_id: str, duration: float | None, categories: list[str]) -> Any:
        return [list(s) for s in found]

    monkeypatch.setattr(pv, "sponsor_segments", fake)
    return found


async def test_preview_chapter_album(world: World, segments: list) -> None:  # noqa: F811
    world.pool.results["extract_full"] = _chapter_video()
    world.deezer_found = False
    p = await settled(VIDEO_URL)
    assert world.official_calls == []  # no official audio lookup for a chapter album
    assert p.layout is LayoutMode.ALBUM and len(p.tracks) == 3
    assert Source.YTMUSIC not in p.source_status
    assert p.source_status[Source.MUSICBRAINZ] == "ok"
    t1, t2 = p.tracks[0], p.tracks[1]
    assert (t1.key, t1.origin, t1.chapter_index) == (f"{VIDEO_ID}#c1", AudioOrigin.CHAPTER, 1)
    assert t1.sponsorblock_cut_s == 20.0 and t2.sponsorblock_cut_s == 10.0
    assert world.mb_references[0].tracks[0].sponsorblock_cut_s == 20.0
    sb = p.sources[Source.YOUTUBE]["sponsorblock"]
    assert sb["status"] == "ok" and sb["enabled"] is True and sb["total_s"] == 30.0
    assert sb["cuts"] == {f"{VIDEO_ID}#c1": 20.0, f"{VIDEO_ID}#c2": 10.0, f"{VIDEO_ID}#c3": 0.0}

    # Switch off: cuts stay visible in the summary but no longer apply to the tracks.
    p = await pv.set_sponsorblock(p.id, False)
    assert p.tracks[0].sponsorblock_cut_s == 0.0
    assert p.sources[Source.YOUTUBE]["sponsorblock"]["cuts"][f"{VIDEO_ID}#c1"] == 20.0

    # After a restart the chapter album comes back from the stored preview.
    pv._ctxs.clear()
    p = await pv.patch_preview(p.id, {"selected": {f"{VIDEO_ID}#c3": False}})
    assert p.layout is LayoutMode.ALBUM and len(p.tracks) == 3
    assert p.tracks[1].chapter_start_s == 200.0 and p.tracks[1].origin is AudioOrigin.CHAPTER
    assert p.tracks[2].selected is False
    p = await pv.set_sponsorblock(p.id, True)
    assert p.tracks[0].sponsorblock_cut_s == 20.0


async def test_one_chapter_saved_as_a_single(world: World, segments: list) -> None:  # noqa: F811
    world.pool.results["extract_full"] = _chapter_video()
    world.deezer_found = False
    p = await settled(VIDEO_URL)
    first, second, third = (t.key for t in p.tracks)
    patch = {"selected": {first: False, third: False}, "save_as": "single"}
    p = await pv.patch_preview(p.id, patch)
    assert p.layout is LayoutMode.ALBUM and len(p.tracks) == 3
    assert p.paths[second].rel_path == "Radiohead/Single/Paranoid Android.opus"
    pv._ctxs.clear()
    p = await pv.patch_preview(p.id, {"selected": {first: True}})
    assert p.paths[second].rel_path == "Radiohead/OK Computer/02 - Paranoid Android.opus"


async def test_same_chapter_video_warns_after_names_were_corrected(
    world: World,  # noqa: F811
    segments: list,
) -> None:
    """Names corrected before the first download: the link pasted again has the names from the
    video title, but the album in the library is still recognised by the video."""
    world.pool.results["extract_full"] = _chapter_video()
    world.deezer_found = False
    folder = config.get_config().library / "Own" / "Names"
    assert "duplicate" not in [i.kind for i in (await settled(VIDEO_URL)).issues]
    album_id = db.execute(
        "INSERT INTO library_albums (folder_path, layout, album_artist, album, formats, origin) "
        "VALUES (?, 'album', 'Own', 'Names', '[\"opus\"]', 'dlad')",
        (str(folder),),
    )
    db.execute(
        "INSERT INTO library_tracks (album_id, path, format, title, video_id, chapter_index) "
        "VALUES (?, ?, 'opus', 'Airbag', ?, 1)",
        (album_id, str(folder / "01.opus"), VIDEO_ID),
    )
    p = await settled(VIDEO_URL)
    found = [i.message for i in p.issues if i.kind == "duplicate"]
    assert found == [f"Ten album jest już w bibliotece: {folder}."]
    assert p.auto_ready is False


async def test_preview_plain_video_gets_cut(world: World, segments: list) -> None:  # noqa: F811
    from tests.test_preview import _video_info

    world.pool.results["extract_full"] = _video_info()
    world.official = (None, None, pv.MatchResult("not_found", Source.YTMUSIC, [], ["Brak."]))
    p = await settled(VIDEO_URL)
    assert p.layout is LayoutMode.SINGLE and p.tracks[0].origin is AudioOrigin.VIDEO
    assert p.tracks[0].sponsorblock_cut_s == 30.0
    assert "chapters" not in p.sources[Source.YOUTUBE]
    with pytest.raises(pv.PreviewNotFound):
        await pv.set_sponsorblock("nope", True)


async def test_set_sponsorblock_needs_video(world: World) -> None:  # noqa: F811
    p = await settled()  # YT Music album
    with pytest.raises(pv.PreviewError):
        await pv.set_sponsorblock(p.id, True)


# ---------------------------------------------------------------- album artist (2026-12-11)


def test_chapter_release_album_by_artist_in_title() -> None:
    # Real case: "MIEJSKI BLEND TAPE by MARKSIOBIT" on channel DziadziorTV.
    info = {
        "title": "MIEJSKI BLEND TAPE by MARKSIOBIT",
        "uploader": "DziadziorTV",
        "tags": ["donguralesko", "marksiobit", "blend tape"],
    }
    chapters = pv.album_chapters({"chapters": _chapters("1. RAPNAPAD", "2. POURVILLE", "3. CZAS")})
    assert chapters is not None
    rel = pv.chapter_release(info, VIDEO_ID, chapters)
    assert (rel.album, rel.album_artist) == ("MIEJSKI BLEND TAPE", "MARKSIOBIT")
    assert {t.artist for t in rel.tracks} == {"MARKSIOBIT"}


def test_chapter_release_by_in_title_needs_tag_or_description() -> None:
    # "Stand by Me" must not become album "Stand" by "Me".
    info = {"title": "Stand by Me (Full Album)", "uploader": "Oldies Channel", "tags": ["oldies"]}
    chapters = pv.album_chapters({"chapters": _chapters("a", "b", "c")})
    assert chapters is not None
    rel = pv.chapter_release(info, VIDEO_ID, chapters)
    assert (rel.album, rel.album_artist) == ("Stand by Me", "Oldies Channel")
    described = {**info, "title": "Night Drive by Kavinsky", "tags": [], "description": "@Kavinsky"}
    rel = pv.chapter_release(described, VIDEO_ID, chapters)
    assert (rel.album, rel.album_artist) == ("Night Drive", "Kavinsky")


async def test_album_artist_edit_moves_track_artists(world: World, segments: list) -> None:  # noqa: F811
    world.pool.results["extract_full"] = _chapter_video()
    world.deezer_found = False
    p = await settled(VIDEO_URL)
    old = p.release.album_artist
    assert {t.artist for t in p.tracks} == {old}
    release = {"album": p.release.album, "album_artist": "donGURALesko", "release_year": None}
    p = await pv.patch_preview(p.id, {"release": release})
    assert p.release.album_artist == "donGURALesko"
    assert {t.artist for t in p.tracks} == {"donGURALesko"}
