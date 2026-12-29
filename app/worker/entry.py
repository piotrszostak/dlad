"""Worker process entry point (T04). Runs only in spawned processes.

Chooses the yt-dlp version (pylib/<version> or base, newer wins; on import
error falls back to base and logs a warning), disables plugin dirs, then
dispatches the task to app.worker.extract / app.worker.download, or a helper
function to app.naming.

Worker task functions have the signature:
    def task(payload: dict, emit: Callable[[dict], None]) -> dict

Test hooks: when the environment variable DLAD_TEST_TASKS is "1", a task kind
or helper function may also be given as "tests.<module>:<function>". Outside
tests (variable unset) such names are rejected like any unknown kind.
"""

from __future__ import annotations

import importlib
import importlib.util
import os
import re
import sys
import traceback
from collections.abc import Callable
from multiprocessing.connection import Connection
from pathlib import Path
from typing import Any

from app import i18n, models
from app.i18n import tr

# kind -> "module:function"
TASKS: dict[str, str] = {
    "extract_flat": "app.worker.extract:extract_flat",
    "extract_full": "app.worker.extract:extract_full",
    "download_track": "app.worker.download:download_track",
    "download_chapters": "app.worker.download:download_chapters",
    "channel_list": "app.worker.extract:channel_list",
}

HELPERS: frozenset[str] = frozenset(
    {"naming.build_paths", "naming.preview_template", "naming.sanitize_component"}
)

TEST_TASKS_ENV = "DLAD_TEST_TASKS"

# Version chosen by select_ytdlp in this process (reported by the helper).
_selected: dict[str, Any] | None = None


# ---------------------------------------------------------------- yt-dlp version


def _version_tuple(text: str | None) -> tuple[int, ...]:
    if not text:
        return ()
    return tuple(int(p) if p.isdigit() else 0 for p in re.split(r"[.\-+]", text.strip()))


def _read_version(package_dir: Path, filename: str) -> str | None:
    """Read `__version__` / `version` from a package file without importing it."""
    try:
        text = (package_dir / filename).read_text(encoding="utf-8")
    except OSError:
        return None
    match = re.search(
        r"""^(?:__version__|version)\s*(?::\s*str\s*)?=\s*['"]([^'"]+)['"]""", text, re.M
    )
    return match.group(1) if match else None


def _base_package_dir() -> Path | None:
    spec = importlib.util.find_spec("yt_dlp")
    if spec is None or not spec.submodule_search_locations:
        return None
    return Path(next(iter(spec.submodule_search_locations)))


def _newest_pylib(pylib_dir: str | None) -> tuple[Path, str] | None:
    """The pylib/<version> folder with the newest yt-dlp, or None."""
    if not pylib_dir:
        return None
    root = Path(pylib_dir)
    if not root.is_dir():
        return None
    best: tuple[Path, str] | None = None
    for entry in root.iterdir():
        pkg = entry / "yt_dlp"
        if not pkg.is_dir():
            continue
        version = _read_version(pkg, "version.py") or entry.name
        if best is None or _version_tuple(version) > _version_tuple(best[1]):
            best = (entry, version)
    return best


def _forget_modules(*names: str) -> None:
    for mod in list(sys.modules):
        if any(mod == n or mod.startswith(n + ".") for n in names):
            del sys.modules[mod]
    importlib.invalidate_caches()


def _import_pair(expected_root: Path | None) -> tuple[str, str | None]:
    """Import yt_dlp (+ yt_dlp_ejs); with expected_root both must come from there."""
    yt_dlp = importlib.import_module("yt_dlp")
    if expected_root is not None:
        origin = Path(yt_dlp.__file__ or "").resolve()
        if expected_root.resolve() not in origin.parents:
            raise ImportError(f"yt_dlp loaded from {origin}, expected {expected_root}")
    version_mod = importlib.import_module("yt_dlp.version")
    version = str(version_mod.__version__)
    ejs_version: str | None = None
    try:
        ejs = importlib.import_module("yt_dlp_ejs")
        ejs_version = str(getattr(ejs, "version", None) or getattr(ejs, "__version__", ""))
        if expected_root is not None:
            ejs_origin = Path(ejs.__file__ or "").resolve()
            if expected_root.resolve() not in ejs_origin.parents:
                raise ImportError("yt_dlp_ejs from pylib is missing")
    except ImportError:
        if expected_root is not None:
            raise
    return version, ejs_version or None


def _disable_plugin_dirs() -> None:
    """Equivalent of yt-dlp's --no-plugin-dirs for library use.

    Checked in the yt-dlp source 2026.12.06 on 2026-12-08: `--no-plugin-dirs`
    stores [] in `opts.plugin_dirs`, which yt_dlp/__init__.py copies to
    `yt_dlp.globals.plugin_dirs.value`; yt_dlp/plugins.py `load_plugins` returns
    early when that value is empty and PluginFinder searches only those dirs.
    YoutubeDL() loads plugins lazily on first init, so setting the value right
    after import (before any YoutubeDL) is enough.
    """
    # S-03, fail closed. `YTDLP_NO_PLUGINS` is also read by yt_dlp/plugins.py `load_plugins`
    # (`if os.environ.get('YTDLP_NO_PLUGINS') or not plugin_dirs.value: return`; checked in
    # the installed yt-dlp source 2026-12-20), so it is a second lock that does not depend
    # on the globals API: set it always, and clear it only when the PO token plugin is on.
    os.environ["YTDLP_NO_PLUGINS"] = "1"
    try:
        ytdlp_globals = importlib.import_module("yt_dlp.globals")
    except ImportError:  # versions without the plugin globals (or test stubs)
        return
    plugin_dirs = getattr(ytdlp_globals, "plugin_dirs", None)
    if plugin_dirs is None or not hasattr(plugin_dirs, "value"):
        raise RuntimeError(
            "yt-dlp has no yt_dlp.globals.plugin_dirs: cannot turn plugins off, job aborted"
        )
    plugin_dirs.value = []
    # == T24: PO token plugin ==
    if _enable_pot_plugin(plugin_dirs):
        os.environ.pop("YTDLP_NO_PLUGINS", None)


def _enable_pot_plugin(plugin_dirs: Any) -> bool:
    """When `dlad pot on` is in effect, search plugins only in the checked pot folder.

    An explicit directory replaces "default", so user, system and PYTHONPATH
    plugin folders stay off (yt_dlp/plugins.py `candidate_plugin_paths`, read in
    the 2026.12.12 source on 2026-12-13). app.pot.verify_plugin accepts only the
    pinned bgutil-ytdlp-pot-provider files.
    """
    from app import config, pot

    found = pot.worker_plugin(config.data_dir())
    if found is None:
        return False
    root, base_url = found
    # S-01: no new bytecode in the plugin folder (worker_plugin already purged old one).
    sys.dont_write_bytecode = True
    plugin_dirs.value = [str(root)]
    if base_url != pot.DEFAULT_BASE_URL:
        _default_pot_base_url(pot.PROVIDER_ARG_KEY, base_url)
    return True


def _default_pot_base_url(arg_key: str, base_url: str) -> None:
    """Give every YoutubeDL the token server address unless the options set one.

    The plugin reads it only from extractor args (`youtubepot-bgutilhttp:base_url`);
    the worker modules build their own options, so the default is added here.
    """
    yt_dlp = importlib.import_module("yt_dlp")
    cls = yt_dlp.YoutubeDL
    original = cls.__init__
    if getattr(original, "_dlad_pot", False):
        return

    def init(self: Any, params: dict | None = None, *args: Any, **kwargs: Any) -> None:
        params = dict(params or {})
        extractor_args = {k: dict(v) for k, v in (params.get("extractor_args") or {}).items()}
        extractor_args.setdefault(arg_key, {}).setdefault("base_url", [base_url])
        params["extractor_args"] = extractor_args
        original(self, params, *args, **kwargs)

    init._dlad_pot = True  # type: ignore[attr-defined]
    cls.__init__ = init


def select_ytdlp(pylib_dir: str | None) -> dict:
    """Put the chosen yt-dlp pair on sys.path. Returns {"yt_dlp", "yt_dlp_ejs", "source", "warning"}."""
    global _selected
    base_dir = _base_package_dir()
    base_version = _read_version(base_dir, "version.py") if base_dir else None
    candidate = _newest_pylib(pylib_dir)
    warning: str | None = None

    if candidate is not None and _version_tuple(candidate[1]) > _version_tuple(base_version):
        root = candidate[0]
        sys.path.insert(0, str(root))
        _forget_modules("yt_dlp", "yt_dlp_ejs")
        try:
            version, ejs_version = _import_pair(root)
        except Exception as exc:
            sys.path.remove(str(root))
            _forget_modules("yt_dlp", "yt_dlp_ejs")
            warning = tr(
                "Nie udało się wczytać yt-dlp {candidate} z {root} ({kind}: {exc}); używam wersji bazowej.",
                candidate=candidate[1],
                root=root,
                kind=type(exc).__name__,
                exc=exc,
            )
        else:
            _disable_plugin_dirs()
            _selected = {
                "yt_dlp": version,
                "yt_dlp_ejs": ejs_version,
                "source": "pylib",
                "warning": None,
            }
            return dict(_selected)

    try:
        version, ejs_version = _import_pair(None)
    except Exception as exc:
        version, ejs_version = None, None  # type: ignore[assignment]
        extra = tr("Brak działającego yt-dlp ({kind}: {exc}).", kind=type(exc).__name__, exc=exc)
        warning = f"{warning} {extra}" if warning else extra
    else:
        _disable_plugin_dirs()
    _selected = {
        "yt_dlp": version,
        "yt_dlp_ejs": ejs_version,
        "source": "base",
        "warning": warning,
    }
    return dict(_selected)


# ---------------------------------------------------------------- dispatch


def _test_hooks_enabled() -> bool:
    return os.environ.get(TEST_TASKS_ENV) == "1"


def _resolve(target: str) -> Callable[..., Any]:
    module_name, _, func_name = target.partition(":")
    module = importlib.import_module(module_name)
    return getattr(module, func_name)


def _test_target(name: str) -> str | None:
    if _test_hooks_enabled() and name.startswith("tests.") and ":" in name:
        return name
    return None


def _error_from_exception(exc: BaseException) -> dict:
    code = getattr(exc, "error_code", None) or "unknown"
    detail = "".join(traceback.format_exception_only(type(exc), exc)).strip()
    return models.error_dict(str(code), detail=detail)


def run_task(kind: str, payload: dict, emit: Callable[[dict], None]) -> dict:
    """Dispatch a task kind to its function; exceptions become models.error_dict."""
    target = TASKS.get(kind) or _test_target(kind)
    if target is None:
        return models.error_dict("unknown", detail=f"unknown task kind: {kind}")
    try:
        result = _resolve(target)(payload, emit)
    except Exception as exc:
        return _error_from_exception(exc)
    if not isinstance(result, dict):
        return models.error_dict("unknown", detail=f"task {kind} returned {type(result).__name__}")
    return result


def _build_paths(payload: dict) -> dict:
    from app import naming  # helper process only (imports yt_dlp)

    release = payload.get("release")
    paths = naming.build_paths(
        layout=models.LayoutMode(payload["layout"]),
        release=models.from_dict(models.ReleaseMeta, release) if release is not None else None,
        tracks=[models.from_dict(models.TrackMeta, t) for t in payload.get("tracks", [])],
        template=payload["template"],
        ext=payload["ext"],
        playlist_name=payload.get("playlist_name"),
        folder_override=payload.get("folder_override"),
        existing=set(payload.get("existing") or []),
        collision_policy=payload.get("collision_policy", "skip"),
        existing_folder=payload.get("existing_folder"),
        playlists_folder=payload.get("playlists_folder"),
        playlist_total=payload.get("playlist_total"),
    )
    return {"paths": models.to_dict(paths)}


def _preview_template(payload: dict) -> dict:
    from app import naming

    return {"examples": list(naming.preview_template(payload["template"]))}


def _sanitize_component(payload: dict) -> dict:
    from app import naming

    return {"text": naming.sanitize_component(payload["text"])}


_HELPER_FUNCS: dict[str, Callable[[dict], dict]] = {
    "naming.build_paths": _build_paths,
    "naming.preview_template": _preview_template,
    "naming.sanitize_component": _sanitize_component,
}


def run_helper(fn: str, payload: dict) -> dict:
    """Dispatch a helper function (naming.*), converting dicts to dataclasses and back."""
    try:
        if fn == "_versions":
            info = _selected or select_ytdlp(None)
            return {k: info.get(k) for k in ("yt_dlp", "yt_dlp_ejs", "source", "warning")}
        func = _HELPER_FUNCS.get(fn)
        if func is not None:
            return func(payload)
        target = _test_target(fn)
        if target is not None:
            return _resolve(target)(payload)
        return models.error_dict("unknown", detail=f"unknown helper function: {fn}")
    except Exception as exc:
        return _error_from_exception(exc)


# ---------------------------------------------------------------- process mains


def _send(conn: Connection, message: tuple) -> None:
    try:
        conn.send(message)
    except (TypeError, ValueError, AttributeError) as exc:  # unpicklable payload
        if message[0] == "result":
            conn.send(("result", models.error_dict("unknown", detail=f"bad result: {exc}")))


def task_main(kind: str, payload: dict, pylib_dir: str | None, conn: Connection) -> None:
    """Body of a task process: own process group, chosen yt-dlp, events over `conn`."""
    os.setsid()

    def emit(event: dict) -> None:
        _send(conn, ("event", event))

    try:
        info = select_ytdlp(pylib_dir)
        if info.get("warning"):
            emit({"type": "log", "message": info["warning"]})
        result = run_task(kind, payload, emit)
    except BaseException as exc:  # never leave the server without an answer
        result = _error_from_exception(exc)
    _send(conn, ("result", result))
    conn.close()


def helper_main(pylib_dir: str | None, conn: Connection) -> None:
    """Body of the persistent helper: answers ("call", fn, payload, lang) until EOF."""
    os.setsid()
    select_ytdlp(pylib_dir)
    # Start-up is over: the pool starts timing calls only after this.
    _send(conn, ("ready", None))
    while True:
        try:
            message = conn.recv()
        except (EOFError, OSError):
            return
        _, fn, payload, lang = message
        i18n.use(lang)
        _send(conn, ("result", run_helper(fn, payload)))
