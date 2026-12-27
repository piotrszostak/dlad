"""yt-dlp download options and running (T09; SponsorBlock/chapters for T19). Worker only.

yt-dlp options used here were checked on 2026-12-09 in the yt-dlp 2026.12.06
source (.venv): YoutubeDL.py class docstring (format, paths, outtmpl,
postprocessors, progress_hooks, postprocessor_hooks, retries, fragment_retries,
extractor_retries, retry_sleep_functions, ratelimit, cookiefile, js_runtimes,
final_ext, noplaylist, socket_timeout, logger), yt_dlp/__init__.py (how the CLI
maps --retry-sleep / --js-runtimes / -x to these keys) and
postprocessor/ffmpeg.py (FFmpegExtractAudioPP: `preferredcodec` equal to the
source codec -> "-acodec copy", aac -> m4a is a copy too; `preferredquality`
<= 10 is a VBR quality, for libmp3lame "0" -> "-q:a 0" = V0).
EJS / Deno: https://github.com/yt-dlp/yt-dlp/wiki/EJS (checked 2026-12-09) and
YoutubeDL.py `js_runtimes` = {"deno": {"path": ...}}; deno is the default runtime.
"""

from __future__ import annotations

import contextlib
import json
import math
import os
import re
import shutil
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from app import paths, ydl_options
from app.i18n import N_, tr
from app.redact import redact_secrets

# Format selectors (PROMPT.md -> Format)
FORMAT_SELECTORS: dict[str, str] = {
    "opus": "bestaudio[acodec=opus]/bestaudio",
    "m4a": "bestaudio[ext=m4a]/bestaudio[acodec^=mp4a]/bestaudio",
    "mp3": "bestaudio",
}

# FFmpegExtractAudio settings per target format. opus/m4a: only a remux when the
# source codec matches; mp3: LAME VBR quality 0 (V0), the only encoding case.
_EXTRACT_AUDIO: dict[str, dict[str, str | None]] = {
    "opus": {"preferredcodec": "opus", "preferredquality": None},
    "m4a": {"preferredcodec": "m4a", "preferredquality": None},
    "mp3": {"preferredcodec": "mp3", "preferredquality": "0"},
}

# Source codec prefixes that need no encoding for a target format.
_MATCHING_CODECS: dict[str, tuple[str, ...]] = {
    "opus": ("opus",),
    "m4a": ("mp4a", "aac"),
    "mp3": ("mp3",),
}

INFO_MAX_AGE_S = 4 * 3600  # stream URLs expire; older info is extracted again
RETRY_SLEEP_MAX_S = 60.0
SOCKET_TIMEOUT_S = 30

_PP_MESSAGES: dict[str, str] = {
    "ExtractAudio": N_("Przetwarzanie dźwięku"),
    "FixupM4a": N_("Poprawianie kontenera m4a"),
    "MoveFiles": N_("Zapisywanie pliku"),
}

_JS_WARNING_MARKERS = (
    "no supported javascript runtime",
    "challenge solving failed",
    "js runtime",
)


class YtdlpError(Exception):
    """yt-dlp failure with an error code from models.ERROR_CODES (read by worker.entry)."""

    def __init__(self, error_code: str, message: str) -> None:
        super().__init__(message)
        self.error_code = error_code


# ---------------------------------------------------------------- redaction


_URL_RE = re.compile(r"https?://[^\s'\"<>()\]]+")
_ID_KEYS = ("v", "id", "list")


def _short_url(match: re.Match[str]) -> str:
    try:
        parts = urlsplit(match.group(0))
    except ValueError:
        return "<url>"
    host = parts.hostname or "<url>"
    query = parse_qs(parts.query)
    for key in _ID_KEYS:
        if query.get(key):
            return f"{host}/{key}={query[key][0][:64]}"
    segment = parts.path.rstrip("/").rsplit("/", 1)[-1]
    if host.endswith("youtu.be") and segment:
        return f"{host}/{segment[:64]}"
    return host


def redact(text: str) -> str:
    """Hide cookie/authorization values; shorten every URL to its domain and ID."""
    return _URL_RE.sub(_short_url, redact_secrets(text))


# ---------------------------------------------------------------- errors

# Order matters: the first matching rule wins. Patterns are lower-case.
_ERROR_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("no_space", ("no space left on device", "errno 28", "disk quota exceeded")),
    (
        "no_ffmpeg",
        (
            "ffmpeg not found",
            "ffprobe not found",
            "ffprobe and ffmpeg not found",
            "ffmpeg is not installed",
        ),
    ),
    ("no_js_runtime", ("no supported javascript runtime", "challenge solving failed")),
    ("bot_check", ("not a bot",)),
    ("rate_limited", ("http error 429", "too many requests", "rate-limit", "rate limit")),
    (
        "geo",
        (
            "not available in your country",
            "available in your country",
            "geo restrict",
            "geo-restrict",
            "blocked it in your country",
        ),
    ),
    (
        "login_required",
        (
            "confirm your age",
            "age-restricted",
            "private video",
            "members-only",
            "join this channel",
            "login required",
            "requires authentication",
            "sign in",
            "account cookies",
        ),
    ),
    ("http_403", ("http error 403", "403: forbidden", "403 forbidden")),
    (
        "unavailable",
        (
            "video unavailable",
            "this video is unavailable",
            "has been removed",
            "is not available",
            "no longer available",
            "has been terminated",
            "does not exist",
            "http error 404",
        ),
    ),
    (
        "network",
        (
            "unable to download webpage",
            "urlopen error",
            "timed out",
            "connection reset",
            "connection refused",
            "connection aborted",
            "remote end closed",
            "name or service not known",
            "temporary failure in name resolution",
            "network is unreachable",
            "no route to host",
            "unable to connect to proxy",
            "incompleteread",
            "transporterror",
            "ssl:",
            "eof occurred",
        ),
    ),
)


def classify_error(message: str, *, warnings: tuple[str, ...] | list[str] = ()) -> str:
    """Map a yt-dlp error message to an error code from models.ERROR_CODES.

    `warnings` are yt-dlp warnings seen before the error: a missing JS runtime is
    only a warning, the error that follows is then "Requested format is not available".
    """
    text = message.lower()
    if "requested format is not available" in text:
        js_missing = any(marker in w.lower() for w in warnings for marker in _JS_WARNING_MARKERS)
        return "no_js_runtime" if js_missing else "unknown"
    for code, patterns in _ERROR_RULES:
        if any(p in text for p in patterns):
            return code
    return "unknown"


# ---------------------------------------------------------------- options


def retry_sleep(n: int) -> float:
    """Growing pause between retries: 1, 2, 4, 8 … s, at most RETRY_SLEEP_MAX_S.

    yt-dlp passes the attempt by name, `sleep_func(n=…)` (RetryManager.report_retry, checked in
    2026.12.12), so the parameter must be called `n`.
    """
    return float(min(2 ** max(n, 0), RETRY_SLEEP_MAX_S))


def safe_basename(track_key: str) -> str:
    """File name stem for the tmp file: only [A-Za-z0-9_-], never empty, bounded."""
    stem = re.sub(r"[^A-Za-z0-9_-]+", "_", track_key).strip("_")[:80]
    return stem or "track"


def js_runtimes() -> dict[str, dict[str, str]]:
    """Deno for EJS challenge solving; explicit path when it is outside PATH (~/.deno/bin)."""
    deno = shutil.which("deno")
    if deno is None:
        candidate = Path.home() / ".deno" / "bin" / "deno"
        if candidate.is_file() and os.access(candidate, os.X_OK):
            deno = str(candidate)
    return {"deno": {"path": deno}} if deno else {"deno": {}}


def base_opts(payload: dict) -> dict[str, Any]:
    """Options shared by extraction and download (no network, no hooks)."""
    retries = int(payload.get("retries") or 3)
    sleep = retry_sleep
    opts: dict[str, Any] = {
        "quiet": True,
        "no_warnings": False,
        "noprogress": True,
        "color": {"stdout": "never", "stderr": "never"},
        "retries": retries,
        "fragment_retries": retries,
        "extractor_retries": retries,
        "retry_sleep_functions": {"http": sleep, "fragment": sleep, "extractor": sleep},
        "socket_timeout": SOCKET_TIMEOUT_S,
        "js_runtimes": js_runtimes(),
    }
    if payload.get("cookiefile"):
        opts["cookiefile"] = str(payload["cookiefile"])
    return opts


def build_ydl_opts(payload: dict) -> dict:
    """yt-dlp options dict for download_track (no network)."""
    fmt = str(payload.get("format") or "opus")
    if fmt not in FORMAT_SELECTORS:
        raise YtdlpError("unknown", f"unsupported format: {fmt}")
    tmp_dir = str(payload["tmp_dir"])
    # Defence in depth: the same whitelist as settings.validate_ydl_extra (S-11).
    extra = {
        k: v for k, v in (payload.get("ydl_extra") or {}).items() if k in ydl_options.ALLOWED_KEYS
    }

    opts: dict[str, Any] = {**extra, **base_opts(payload)}
    opts.update(
        {
            "format": FORMAT_SELECTORS[fmt],
            "noplaylist": True,
            # Only a file named after the track key inside the job tmp dir; the app
            # computes the final path and moves the file itself.
            "paths": {"home": tmp_dir, "temp": tmp_dir},
            "outtmpl": {"default": f"{safe_basename(str(payload['track_key']))}.%(ext)s"},
            "overwrites": True,
            "final_ext": fmt,
            "postprocessors": [{"key": "FFmpegExtractAudio", **_EXTRACT_AUDIO[fmt]}],
        }
    )
    if payload.get("rate_limit_bps"):
        opts["ratelimit"] = int(payload["rate_limit_bps"])

    # == T19: sponsorblock ==
    # As in yt-dlp's CLI (yt_dlp/__init__.py, 2026.12.06) SponsorBlock runs "after_filter" and only
    # fetches the segments. cut_pieces cuts them, not yt-dlp's ModifyChapters, which leaves up to
    # 1 s of a segment in opus. Official audio (music.youtube.com) is never cut.
    categories = sponsorblock_categories(payload)
    if categories:
        opts["postprocessors"].insert(
            0, {"key": "SponsorBlock", "categories": categories, "when": "after_filter"}
        )
    if fmt == "mp3" and (categories or payload.get("chapters")):
        # cut_pieces encodes the mp3 itself, from the downloaded audio.
        opts["postprocessors"] = [
            pp for pp in opts["postprocessors"] if pp["key"] != "FFmpegExtractAudio"
        ]
    # == end T19 ==
    return opts


def codec_matches(fmt: str, acodec: str | None) -> bool:
    """True when the source codec can be remuxed into `fmt` without encoding."""
    if not acodec:
        return False
    return acodec.lower().startswith(_MATCHING_CODECS.get(fmt, ()))


# ---------------------------------------------------------------- running


class YtdlpLogger:
    """yt-dlp logger: debug/info dropped, warnings forwarded as redacted log events."""

    def __init__(self, emit: Callable[[dict], None]) -> None:
        self._emit = emit
        self.warnings: list[str] = []

    def debug(self, msg: str) -> None:
        pass

    def info(self, msg: str) -> None:
        pass

    def warning(self, msg: str) -> None:
        text = redact(str(msg))
        self.warnings.append(text)
        self._emit({"type": "log", "message": f"yt-dlp: {text}"})

    def error(self, msg: str) -> None:
        pass  # the exception that follows carries the message


def _ratio(done: Any, total: Any) -> float | None:
    if isinstance(done, (int, float)) and isinstance(total, (int, float)) and total > 0:
        return round(min(100.0, 100.0 * done / total), 1)
    return None


def progress_event(track_key: str, d: dict) -> dict | None:
    """Translate a yt-dlp progress hook dict into a worker progress event."""
    status = d.get("status")
    if status == "downloading":
        total = d.get("total_bytes") or d.get("total_bytes_estimate")
        return {
            "type": "progress",
            "track_key": track_key,
            "stage": "download",
            "percent": _ratio(d.get("downloaded_bytes"), total),
            "speed_bps": d.get("speed"),
            "eta_s": d.get("eta"),
            "message": tr("Pobieranie"),
        }
    if status == "finished":
        return {
            "type": "progress",
            "track_key": track_key,
            "stage": "download",
            "percent": 100.0,
            "speed_bps": d.get("speed"),
            "eta_s": 0,
            "message": tr("Pobrano"),
        }
    return None


def postprocess_event(track_key: str, d: dict) -> dict | None:
    """Translate a yt-dlp postprocessor hook dict into a worker progress event."""
    status = d.get("status")
    if status not in ("started", "processing", "finished"):
        return None
    name = str(d.get("postprocessor") or "")
    return {
        "type": "progress",
        "track_key": track_key,
        "stage": "postprocess",
        "percent": 100.0 if status == "finished" else None,
        "speed_bps": None,
        "eta_s": None,
        "message": tr(_PP_MESSAGES.get(name, N_("Przetwarzanie"))),
    }


@contextlib.contextmanager
def ytdlp_errors(logger: YtdlpLogger | None = None) -> Iterator[None]:
    """Turn any yt-dlp / OS failure into YtdlpError with a code and a redacted message."""
    try:
        yield
    except YtdlpError:
        raise
    except paths.PathError as exc:
        raise YtdlpError("folder_denied", f"{exc.message_pl} {exc.detail or ''}".strip()) from None
    except OSError as exc:
        code = "no_space" if exc.errno == 28 else classify_error(str(exc))
        raise YtdlpError(code, redact(str(exc))) from None
    except Exception as exc:
        message = redact(str(exc))
        warnings = logger.warnings if logger is not None else ()
        raise YtdlpError(classify_error(message, warnings=warnings), message) from None


def load_fresh_info(info_path: str | None, max_age_s: float = INFO_MAX_AGE_S) -> dict | None:
    """Info JSON from extract_full when it exists and is younger than max_age_s."""
    if not info_path:
        return None
    try:
        path = paths.ensure_allowed(info_path)
        if time.time() - path.stat().st_mtime >= max_age_s:
            return None
        with path.open(encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError, paths.PathError):
        return None
    return data if isinstance(data, dict) else None


def _require_ffmpeg() -> None:
    missing = [name for name in ("ffmpeg", "ffprobe") if shutil.which(name) is None]
    if missing:
        raise YtdlpError("no_ffmpeg", f"{' and '.join(missing)} not found")


def _output_path(info: dict, tmp_dir: Path, stem: str, fmt: str) -> Path:
    """The finished audio file: from requested_downloads, else <stem>.<fmt> in tmp_dir."""
    candidates: list[str] = []
    for item in info.get("requested_downloads") or []:
        if isinstance(item, dict) and item.get("filepath"):
            candidates.append(str(item["filepath"]))
    candidates.append(str(tmp_dir / f"{stem}.{fmt}"))
    for raw in candidates:
        path = Path(raw).resolve()
        if path.is_file() and path.is_relative_to(tmp_dir):
            return path
    raise YtdlpError("unknown", "yt-dlp finished without an output file in the job folder")


def download_track(payload: dict, emit: Callable[[dict], None]) -> dict:
    import yt_dlp  # worker process only

    fmt = str(payload.get("format") or "opus")
    track_key = str(payload["track_key"])
    logger = YtdlpLogger(emit)
    with ytdlp_errors(logger):
        tmp_dir = paths.ensure_allowed(payload["tmp_dir"])
        tmp_dir.mkdir(parents=True, exist_ok=True)
        categories = sponsorblock_categories(payload)
        stem = safe_basename(f"{track_key}-full" if categories else track_key)
        payload = {**payload, "tmp_dir": str(tmp_dir), "track_key": stem}
        _require_ffmpeg()
        opts = build_ydl_opts(payload)
        opts["logger"] = logger
        opts["progress_hooks"] = [lambda d: _emit_if(emit, progress_event(track_key, d))]
        opts["postprocessor_hooks"] = [lambda d: _emit_if(emit, postprocess_event(track_key, d))]

        cached = load_fresh_info(payload.get("info_path"))
        with yt_dlp.YoutubeDL(opts) as ydl:
            info: dict | None = None
            if cached is not None:
                try:
                    info = ydl.process_ie_result(ydl.sanitize_info(cached, True), download=True)
                except yt_dlp.utils.DownloadError as exc:
                    emit(
                        {
                            "type": "log",
                            "message": tr(
                                "Zapisane dane filmu nie zadziałały, pobieram je od nowa: "
                            )
                            + redact(str(exc)),
                        }
                    )
                    info = None
            if info is None:
                info = ydl.extract_info(str(payload["url"]), download=True)
        if not isinstance(info, dict):
            raise YtdlpError("unknown", "yt-dlp returned no info")
        out = _output_path(info, tmp_dir, stem, fmt)
        duration = info.get("duration")
        duration = float(duration) if isinstance(duration, (int, float)) else None
        if categories:
            target = tmp_dir / f"{safe_basename(track_key)}.{fmt}"
            out, duration = cut_segments(out, target, info, categories, track_key, emit)

    acodec = info.get("acodec")
    acodec = str(acodec) if acodec and acodec != "none" else None
    reencoded = not codec_matches(fmt, acodec)
    if reencoded and fmt != "mp3":
        emit(
            {
                "type": "log",
                "message": tr(
                    "Źródło ma kodek {acodec}, plik zakodowano do {fmt}.",
                    acodec=acodec or tr("nieznany"),
                    fmt=fmt,
                ),
            }
        )
    return {
        "path": str(out),
        "reencoded": reencoded,
        "duration_s": duration,
        "acodec": acodec,
    }


def _emit_if(emit: Callable[[dict], None], event: dict | None) -> None:
    if event is not None:
        emit(event)


# == T19: chapters ==
# Album in one video: the whole audio is downloaded once (FFmpegExtractAudio as for a track,
# SponsorBlock only fetches the segments), then every requested chapter is cut out with
# ffmpeg (cut_pieces). SponsorBlock segments inside a chapter are left out of its
# pieces, so the chapter times from the preview stay valid. Checked on 2026-12-10 in
# yt-dlp 2026.12.06 (postprocessor/modify_chapters.py, sponsorblock.py: info key
# "sponsorblock_chapters" with start_time/end_time/category) and
# https://ffmpeg.org/ffmpeg-formats.html#concat-1 (ffconcat file).

FFMPEG_CUT_TIMEOUT_S = 600
FFMPEG_ENCODE_TIMEOUT_S = 3600  # a whole video of several hours on a slow computer
MP3_CROSSFADE_S = 0.01  # shorter than half of MIN_PIECE_S
MIN_PIECE_S = 0.05
MIN_CHAPTER_S = 1.0
_CATEGORY_RE = re.compile(r"^[a-z_]{1,32}$")
_NOT_CUT = frozenset({"chapter", "poi_highlight"})  # yt-dlp never removes these


def sponsorblock_categories(payload: dict) -> list[str]:
    """Categories to cut for this download: none for official audio (music.youtube.com)."""
    raw = payload.get("sponsorblock")
    if not isinstance(raw, list) or not raw:
        return []
    host = (urlsplit(str(payload.get("url") or "")).hostname or "").lower()
    if host == "music.youtube.com":
        return []
    return sorted(
        {c for c in raw if isinstance(c, str) and _CATEGORY_RE.match(c) and c not in _NOT_CUT}
    )


def removed_ranges(sponsor_chapters: Any, categories: list[str]) -> list[tuple[float, float]]:
    """Merged [start, end] ranges of the SponsorBlock segments in `categories`."""
    spans: list[tuple[float, float]] = []
    for ch in sponsor_chapters if isinstance(sponsor_chapters, list) else []:
        if not isinstance(ch, dict) or ch.get("category") not in categories:
            continue
        start, end = ch.get("start_time"), ch.get("end_time")
        if isinstance(start, int | float) and isinstance(end, int | float) and end > start:
            spans.append((float(start), float(end)))
    merged: list[list[float]] = []
    for start, end in sorted(spans):
        if merged and start <= merged[-1][1]:
            merged[-1][1] = max(merged[-1][1], end)
        else:
            merged.append([start, end])
    return [(s, e) for s, e in merged]


def keep_pieces(
    start: float, end: float, removed: list[tuple[float, float]]
) -> list[tuple[float, float]]:
    """Parts of [start, end] outside the removed ranges (tiny leftovers dropped)."""
    pieces: list[tuple[float, float]] = []
    pos = start
    for r_start, r_end in removed:
        if r_end <= pos or r_start >= end:
            continue
        if r_start - pos >= MIN_PIECE_S:
            pieces.append((pos, r_start))
        pos = max(pos, r_end)
    if end - pos >= MIN_PIECE_S:
        pieces.append((pos, end))
    return pieces


def _concat_quote(path: str) -> str:
    return "'" + path.replace("'", "'\\''") + "'"


def cut_segments(
    source: Path,
    target: Path,
    info: dict,
    categories: list[str],
    track_key: str,
    emit: Callable[[dict], None],
) -> tuple[Path, float | None]:
    """Cut the SponsorBlock segments out of one video: (finished file, its duration)."""
    raw = info.get("duration")
    duration = float(raw) if isinstance(raw, int | float) else None
    end = duration if duration is not None else math.inf
    removed = removed_ranges(info.get("sponsorblock_chapters"), categories)
    pieces = keep_pieces(0.0, end, removed)
    kept = sum(e - s for s, e in pieces)
    if kept < MIN_CHAPTER_S:
        emit(
            {"type": "log", "message": tr("SponsorBlock wycina cały film, więc zostaje bez cięć.")}
        )
        removed = []
    if not removed:
        if target.suffix != ".mp3":
            return source, duration
        pieces, kept = [(0.0, end)], end  # still the downloaded audio: encode all of it
    if pieces[-1][1] == end:  # YouTube rounds the duration: keep the last fraction of a second
        pieces[-1] = (pieces[-1][0], math.inf)
    emit(_postprocess_progress(track_key, tr("Wycinanie fragmentów")))
    cut_pieces(source, pieces, target)
    paths.safe_unlink(source)
    return target, kept if duration is not None else None


def cut_pieces(source: Path, pieces: list[tuple[float, float]], target: Path) -> None:
    """Write the pieces of `source` to `target`; without encoding (stream copy) except to mp3.

    Every piece is cut with input seeking (-ss/-to before -i); several pieces are then joined
    with the concat demuxer (without its inpoint: with Ogg it starts up to a page early). A piece
    that ends at infinity runs to the end of the file.
    """
    if target.suffix == ".mp3":
        _encode_mp3_pieces(source, pieces, target)
        return
    # Ogg can only seek to the start of a page (up to 1 s early) and a stream copy keeps those
    # packets; -copypriorss 0 drops them. The parts are Matroska, which keeps packet times.
    # The option is only in "ffmpeg -h full", not in the online manual (checked 2026-12-27).
    is_ogg = source.suffix == ".opus"
    copy = ["-c", "copy", *(["-copypriorss:a", "0"] if is_ogg else [])]
    if len(pieces) == 1:
        _ffmpeg_cut([*_seek(*pieces[0]), "-i", str(source), "-map", "0:a", *copy], target)
        return
    suffix = ".mka" if is_ogg else target.suffix
    parts = [target.with_name(f".{target.stem}.part{i}{suffix}") for i in range(len(pieces))]
    listfile = target.with_name(f".{target.stem}.ffconcat")
    try:
        for piece, part in zip(pieces, parts, strict=True):
            _ffmpeg_cut([*_seek(*piece), "-i", str(source), "-map", "0:a", *copy], part)
        lines = ["ffconcat version 1.0", *(f"file {_concat_quote(str(p))}" for p in parts)]
        listfile.write_text("\n".join(lines) + "\n", encoding="utf-8")
        concat = ["-f", "concat", "-safe", "0", "-i", str(listfile)]
        _ffmpeg_cut([*concat, "-map", "0:a", "-c", "copy"], target)
    finally:
        for leftover in (*parts, listfile):
            paths.safe_unlink(leftover)


def _encode_mp3_pieces(source: Path, pieces: list[tuple[float, float]], target: Path) -> None:
    """Cut the decoded audio and encode it once, as V0 like FFmpegExtractAudio.

    Mp3 frames use bits stored in earlier frames, so joining cut mp3 frames can click. The pieces
    are joined with a short crossfade, because a hard cut in the waveform clicks as well.
    https://ffmpeg.org/ffmpeg-filters.html#acrossfade (checked 2026-12-27)
    """
    inputs: list[str] = []
    for piece in pieces:
        inputs += [*_seek(*piece), "-i", str(source)]
    joins: list[str] = []
    last = "0:a"
    for i in range(1, len(pieces)):
        joins.append(f"[{last}][{i}:a]acrossfade=d={MP3_CROSSFADE_S}[j{i}]")
        last = f"j{i}"
    graph = ["-filter_complex", ";".join(joins), "-map", f"[{last}]"] if joins else ["-map", "0:a"]
    quality = ["-c:a", "libmp3lame", "-q:a", "0"]
    _ffmpeg_cut([*inputs, *graph, *quality], target, FFMPEG_ENCODE_TIMEOUT_S)


def _seek(start: float, end: float) -> list[str]:
    return ["-ss", f"{start:.3f}", *(["-to", f"{end:.3f}"] if math.isfinite(end) else [])]


def _ffmpeg_cut(args: list[str], target: Path, timeout_s: float = FFMPEG_CUT_TIMEOUT_S) -> None:
    import subprocess

    cmd = ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y", *args, str(target)]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout_s, check=False)
    if result.returncode != 0 or not target.is_file():
        tail = (result.stderr or "").strip().splitlines()[-1:] or ["?"]
        paths.safe_unlink(target)
        raise YtdlpError("unknown", f"ffmpeg could not cut the audio: {redact(tail[0])}")


def _postprocess_progress(track_key: str, message: str) -> dict:
    return {
        "type": "progress",
        "track_key": track_key,
        "stage": "postprocess",
        "percent": None,
        "speed_bps": None,
        "eta_s": None,
        "message": message,
    }


def _chapter_specs(payload: dict) -> list[dict]:
    out: list[dict] = []
    for ch in payload.get("chapters") or []:
        if not isinstance(ch, dict) or not ch.get("track_key"):
            continue
        start, end = ch.get("start_s"), ch.get("end_s")
        if isinstance(start, int | float) and isinstance(end, int | float) and end > start:
            out.append(
                {"track_key": str(ch["track_key"]), "start": float(start), "end": float(end)}
            )
    return out


def download_chapters(payload: dict, emit: Callable[[dict], None]) -> dict:
    import yt_dlp  # worker process only

    fmt = str(payload.get("format") or "opus")
    chapters = _chapter_specs(payload)
    if not chapters:
        raise YtdlpError("unknown", "no chapters to download")
    first_key = chapters[0]["track_key"]
    stem = safe_basename(f"{payload.get('video_id') or first_key}-full")
    logger = YtdlpLogger(emit)
    with ytdlp_errors(logger):
        tmp_dir = paths.ensure_allowed(payload["tmp_dir"])
        tmp_dir.mkdir(parents=True, exist_ok=True)
        payload = {**payload, "tmp_dir": str(tmp_dir), "track_key": stem}
        _require_ffmpeg()
        opts = build_ydl_opts(payload)
        opts["logger"] = logger
        opts["progress_hooks"] = [lambda d: _emit_if(emit, progress_event(first_key, d))]
        opts["postprocessor_hooks"] = [lambda d: _emit_if(emit, postprocess_event(first_key, d))]
        cached = load_fresh_info(payload.get("info_path"))
        with yt_dlp.YoutubeDL(opts) as ydl:
            info: dict | None = None
            if cached is not None:
                try:
                    info = ydl.process_ie_result(ydl.sanitize_info(cached, True), download=True)
                except yt_dlp.utils.DownloadError as exc:
                    emit(
                        {
                            "type": "log",
                            "message": tr(
                                "Zapisane dane filmu nie zadziałały, pobieram je od nowa: "
                            )
                            + redact(str(exc)),
                        }
                    )
                    info = None
            if info is None:
                info = ydl.extract_info(str(payload["url"]), download=True)
        if not isinstance(info, dict):
            raise YtdlpError("unknown", "yt-dlp returned no info")
        source = _output_path(info, tmp_dir, stem, fmt)
        categories = sponsorblock_categories(payload)
        removed = removed_ranges(info.get("sponsorblock_chapters"), categories)
        out: dict[str, str] = {}
        for ch in chapters:
            pieces = keep_pieces(ch["start"], ch["end"], removed)
            if sum(e - s for s, e in pieces) < MIN_CHAPTER_S:
                emit(
                    {
                        "type": "log",
                        "message": tr(
                            "Rozdział {track_key} w całości wycina SponsorBlock.",
                            track_key=ch["track_key"],
                        ),
                    }
                )
                continue
            target = tmp_dir / f"{safe_basename(ch['track_key'])}.{fmt}"
            emit(_postprocess_progress(ch["track_key"], tr("Cięcie rozdziału")))
            cut_pieces(source, pieces, target)
            out[ch["track_key"]] = str(target)
        paths.safe_unlink(source)

    acodec = info.get("acodec")
    acodec = str(acodec) if acodec and acodec != "none" else None
    return {"paths": out, "reencoded": not codec_matches(fmt, acodec)}
