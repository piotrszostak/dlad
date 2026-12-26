"""FastAPI application: assembles routers from app/api/, static files, lifecycle.

Never imports yt_dlp (checked by tests/test_isolation.py).
Run: uvicorn app.main:app --host 127.0.0.1 --port 8765
"""

from __future__ import annotations

import asyncio
import importlib
import logging
import mimetypes
import os
import pkgutil
import signal
import threading
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from types import ModuleType

from fastapi import FastAPI
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles
from starlette.types import Scope

from app import api, db, events, fetch, i18n, pool, security, settings
from app.config import APP_VERSION

log = logging.getLogger("dlad")
STATIC_DIR = Path(__file__).parent / "static"
# JS modules are imported by unversioned relative URLs, so the browser must revalidate them
# (ETag / Last-Modified -> 304) on every load or it keeps old code after an update.
STATIC_CACHE_CONTROL = "no-cache"


class _RevalidatedStaticFiles(StaticFiles):
    def file_response(
        self,
        full_path: os.PathLike[str] | str,
        stat_result: os.stat_result,
        scope: Scope,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        response.headers["Cache-Control"] = STATIC_CACHE_CONTROL
        return response


# ES modules require a JavaScript MIME type; some systems map .js differently.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
mimetypes.add_type("image/svg+xml", ".svg")
mimetypes.add_type("image/webp", ".webp")
mimetypes.add_type("font/woff2", ".woff2")


def api_modules() -> list[ModuleType]:
    """All modules in app/api/ with a `router` attribute, in name order."""
    modules: list[ModuleType] = []
    for info in sorted(pkgutil.iter_modules(api.__path__), key=lambda i: i.name):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"app.api.{info.name}")
        if hasattr(module, "router"):
            modules.append(module)
    return modules


def _end_event_streams_on_exit_signal() -> Callable[[], None]:
    """Chains onto the server's SIGINT/SIGTERM handlers; returns the undo.

    uvicorn runs the lifespan shutdown only after every open response has
    finished, and an SSE response (a browser tab on /api/events) never finishes
    by itself, so without this the server never stops and skips its cleanup.
    """
    if threading.current_thread() is not threading.main_thread():
        return lambda: None  # e.g. TestClient: no signals to watch
    loop = asyncio.get_running_loop()
    previous: dict[int, Callable] = {}

    def handler(sig: int, frame: object) -> None:
        loop.call_soon_threadsafe(events.get_bus().close_all)
        previous[sig](sig, frame)

    for sig in (signal.SIGINT, signal.SIGTERM):
        current = signal.getsignal(sig)
        # Only a server with its own graceful-shutdown handler; never swallow SIG_DFL.
        if callable(current):
            previous[sig] = current
            signal.signal(sig, handler)

    def restore() -> None:
        for sig, prev in previous.items():
            if signal.getsignal(sig) is handler:
                signal.signal(sig, prev)

    return restore


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    restore_signals = _end_event_streams_on_exit_signal()
    db.init()
    i18n.startup(settings.get_settings()["language"])
    await pool.startup()
    started: list[ModuleType] = []
    for module in app.state.api_modules:
        hook = getattr(module, "startup", None)
        if hook is not None:
            try:
                await hook()
            except Exception:  # one broken module must not take the app down
                log.exception("Startup of %s failed", module.__name__)
        started.append(module)
    try:
        yield
    finally:
        for module in reversed(started):
            hook = getattr(module, "shutdown", None)
            if hook is not None:
                try:
                    await hook()
                except Exception:
                    log.exception("Shutdown of %s failed", module.__name__)
        await pool.shutdown()
        try:
            await fetch.aclose()
        except Exception:
            log.exception("Closing HTTP client failed")
        restore_signals()


def create_app() -> FastAPI:
    app = FastAPI(
        title="dlad",
        version=APP_VERSION,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )
    app.state.api_modules = api_modules()
    for module in app.state.api_modules:
        app.include_router(module.router, prefix="/api")

    # Gzip static files and JSON; SSE (text/event-stream) is excluded by Starlette.
    app.add_middleware(GZipMiddleware, minimum_size=1024)
    security.install(app)

    @app.get("/", include_in_schema=False)
    async def index() -> HTMLResponse:
        # static/js/i18n.js takes the language from <html lang>.
        html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
        return HTMLResponse(
            html.replace('<html lang="pl">', f'<html lang="{i18n.current()}">', 1),
            headers={"Cache-Control": STATIC_CACHE_CONTROL, "Vary": "Accept-Language"},
        )

    app.mount("/static", _RevalidatedStaticFiles(directory=STATIC_DIR), name="static")
    return app


app = create_app()
