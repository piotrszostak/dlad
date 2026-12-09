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
import os
import re
import shutil
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

from app import paths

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

# Options the app never passes to yt-dlp (PROMPT.md: "Podział pracy",
# "Wydajność", "Bezpieczeństwo -> yt-dlp i polecenia"). ydl_extra keys from this
# set are dropped.
FORBIDDEN_OPTS: frozenset[str] = frozenset(
    {
        "exec",
        "exec_cmd",
        "postprocessor_args",
        "external_downloader",
        "external_downloader_args",
        "outtmpl",
        "paths",
        "cookiefile",
        "cookiesfrombrowser",
        "load_info_filename",
        "plugin_dirs",
        "parse_metadata",
        "embedthumbnail",
        "embed_thumbnail",
        "embedmetadata",
        "addmetadata",
        "download_archive",
        "concurrent_fragment_downloads",
        "writethumbnail",
        "write_all_thumbnails",
        "writesubtitles",
        "writeautomaticsub",
        "writedescription",
        "writeinfojson",
        "writeannotations",
        "writelink",
        "writeurllink",
        "postprocessors",
        "progress_hooks",
        "postprocessor_hooks",
        "logger",
        "enable_file_urls",
        "remote_components",
        "js_runtimes",
        "format",
        "final_ext",
        "keepvideo",
    }
)

INFO_MAX_AGE_S = 4 * 3600  # stream URLs expire; older info is extracted again
RETRY_SLEEP_MAX_S = 60.0
SOCKET_TIMEOUT_S = 30

_PP_MESSAGES: dict[str, str] = {
    "ExtractAudio": "Przetwarzanie dźwięku",
    "FixupM4a": "Poprawianie kontenera m4a",
    "MoveFiles": "Zapisywanie pliku",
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
    """Shorten every URL to its domain and ID (no stream parameters, no signatures)."""
    return _URL_RE.sub(_short_url, text)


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


def retry_sleep(attempt: int) -> float:
    """Growing pause between retries: 1, 2, 4, 8 … s, at most RETRY_SLEEP_MAX_S."""
    return float(min(2 ** max(attempt, 0), RETRY_SLEEP_MAX_S))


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
    extra = {k: v for k, v in (payload.get("ydl_extra") or {}).items() if k not in FORBIDDEN_OPTS}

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
    # T19 adds the SponsorBlock + ModifyChapters postprocessors here (before
    # FFmpegExtractAudio) when payload["sponsorblock"] is a non-empty list.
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
            "message": "Pobieranie",
        }
    if status == "finished":
        return {
            "type": "progress",
            "track_key": track_key,
            "stage": "download",
            "percent": 100.0,
            "speed_bps": d.get("speed"),
            "eta_s": 0,
            "message": "Pobrano",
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
        "message": _PP_MESSAGES.get(name, "Przetwarzanie"),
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
        payload = {**payload, "tmp_dir": str(tmp_dir)}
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
                            "message": "Zapisane dane filmu nie zadziałały, pobieram je od nowa: "
                            + redact(str(exc)),
                        }
                    )
                    info = None
            if info is None:
                info = ydl.extract_info(str(payload["url"]), download=True)
        if not isinstance(info, dict):
            raise YtdlpError("unknown", "yt-dlp returned no info")
        out = _output_path(info, tmp_dir, safe_basename(track_key), fmt)

    acodec = info.get("acodec")
    acodec = str(acodec) if acodec and acodec != "none" else None
    reencoded = not codec_matches(fmt, acodec)
    if reencoded and fmt != "mp3":
        emit(
            {
                "type": "log",
                "message": f"Źródło ma kodek {acodec or 'nieznany'}, plik zakodowano do {fmt}.",
            }
        )
    duration = info.get("duration")
    return {
        "path": str(out),
        "reencoded": reencoded,
        "duration_s": float(duration) if isinstance(duration, (int, float)) else None,
        "acodec": acodec,
    }


def _emit_if(emit: Callable[[dict], None], event: dict | None) -> None:
    if event is not None:
        emit(event)


# == T19: chapters ==
def download_chapters(payload: dict, emit: Callable[[dict], None]) -> dict:
    raise NotImplementedError
