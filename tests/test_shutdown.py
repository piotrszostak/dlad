"""A real uvicorn stops on SIGTERM even while a browser tab holds /api/events open."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals")


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def _connect(port: int, deadline: float) -> socket.socket:
    while True:
        try:
            return socket.create_connection(("127.0.0.1", port), timeout=1)
        except OSError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.1)


def test_sigterm_with_open_event_stream_runs_lifespan_cleanup(app_env) -> None:
    port = _free_port()
    env = {**os.environ, "DLAD_PORT": str(port)}
    proc = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ],
        cwd=ROOT,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    try:
        conn = _connect(port, time.monotonic() + 20)
        with conn:
            conn.sendall(
                f"GET /api/events?topics=queue HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\n\r\n".encode()
            )
            conn.settimeout(10)
            first = conn.recv(4096).decode(errors="replace")
            assert "200" in first.split("\r\n", 1)[0], first
            assert "text/event-stream" in first

            proc.send_signal(signal.SIGTERM)
            try:
                out, _ = proc.communicate(timeout=8)
            except subprocess.TimeoutExpired:
                pytest.fail("server still running 8 s after SIGTERM with an open event stream")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.communicate()
    # uvicorn re-raises the captured signal after a graceful shutdown.
    assert proc.returncode in (0, -signal.SIGTERM), out
    assert "Application shutdown complete" in out, out
