"""Tests for the `dlad` bash script (native mode) with stub programs in PATH.

The script runs with HOME/XDG folders under tmp_path and a PATH that contains
only stubs and a whitelist of basic tools, so the real system (systemd, pacman,
sudo, Python environments, network) is never touched.
"""

from __future__ import annotations

import os
import shutil
import socket
import stat
import subprocess
import threading
import tomllib
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pytest

from app import config

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "dlad"
BASH = shutil.which("bash") or "/bin/bash"

# Basic tools the script may use; everything else comes from stubs.
SYSTEM_TOOLS = (
    "bash",
    "env",
    "mkdir",
    "rm",
    "mv",
    "mktemp",
    "realpath",
    "readlink",
    "ln",
    "sleep",
    "cat",
)

STUB_HEADER = '#!{bash}\nprintf \'%s\\n\' "$(basename "$0") $*" >>"$DLAD_TEST_LOG"\n'

STUBS: dict[str, str] = {
    "systemctl": 'if [[ " $* " == *" is-active "* ]]; then exit "${FAKE_ACTIVE:-3}"; fi\nexit 0\n',
    "journalctl": "exit 0\n",
    "xdg-open": "exit 0\n",
    "sudo": "exit 0\n",
    "pacman": "exit 0\n",
    "ffmpeg": 'echo "ffmpeg version 7.1.1 Copyright (c) 2000-2025"\n',
    "ffprobe": "exit 0\n",
    "deno": 'echo "deno ${FAKE_DENO:-2.5.4} (stable, release, x86_64-unknown-linux-gnu)"\n',
    "python3": (
        'if [[ $1 == --version ]]; then echo "Python ${FAKE_PYTHON:-3.13.1}"; exit 0; fi\n'
        "if [[ $1 == -m && $2 == venv ]]; then\n"
        '  dir=${@: -1}; mkdir -p "$dir/bin"\n'
        '  cp "$(dirname "$0")/venv-python" "$dir/bin/python"\n'
        "  exit 0\n"
        "fi\n"
        "exit 0\n"
    ),
    # Copied into the fake venv as bin/python by the python3 stub.
    "venv-python": (
        'if [[ $1 == -m && $2 == pip ]]; then exit "${FAKE_PIP_RC:-0}"; fi\n'
        "if [[ $1 == -c ]]; then\n"
        "  case ${@: -1} in yt-dlp) echo 2026.11.30;; yt-dlp-ejs) echo 0.4.0;; ytmusicapi) echo 1.11.2;; *) exit 1;; esac\n"
        "  exit 0\n"
        "fi\n"
        "exit 0\n"
    ),
}


@dataclass
class Env:
    tmp: Path
    home: Path
    data: Path
    config: Path
    fakebin: Path
    log: Path
    vars: dict[str, str]

    @property
    def config_file(self) -> Path:
        return self.config / "dlad" / "config.toml"

    @property
    def unit_file(self) -> Path:
        return self.config / "systemd" / "user" / "dlad.service"

    def calls(self) -> list[str]:
        return self.log.read_text(encoding="utf-8").splitlines() if self.log.exists() else []

    def remove_stub(self, name: str) -> None:
        (self.fakebin / name).unlink()

    def write_config(
        self, library: Path, folders: list[Path] | None = None, extra: str = ""
    ) -> None:
        self.config_file.parent.mkdir(parents=True, exist_ok=True)
        items = ", ".join(f'"{f}"' for f in folders or [])
        self.config_file.write_text(
            f'mode = "native"\nport = 8765\nlibrary = "{library}"\nfolders = [{items}]\n{extra}',
            encoding="utf-8",
        )

    def read_config(self) -> dict:
        return tomllib.loads(self.config_file.read_text(encoding="utf-8"))

    def run(
        self, *args: str, stdin: str = "", **extra_env: str
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [BASH, str(SCRIPT), *args],
            input=stdin,
            capture_output=True,
            text=True,
            env={**self.vars, **extra_env},
            cwd=self.tmp,
            timeout=30,
        )


@pytest.fixture
def env(tmp_path: Path) -> Env:
    home = tmp_path / "home"
    data = tmp_path / "data"
    config = tmp_path / "config"
    sysbin = tmp_path / "sysbin"
    fakebin = tmp_path / "fakebin"
    for p in (home, data, config, sysbin, fakebin):
        p.mkdir()
    for tool in SYSTEM_TOOLS:
        found = shutil.which(tool)
        assert found, f"missing basic tool {tool}"
        (sysbin / tool).symlink_to(found)
    # cp, dirname and basename are needed by the stubs only.
    for tool in ("cp", "dirname", "basename"):
        found = shutil.which(tool)
        assert found
        (sysbin / tool).symlink_to(found)
    header = STUB_HEADER.format(bash=BASH)
    for name, body in STUBS.items():
        stub = fakebin / name
        stub.write_text(header + body, encoding="utf-8")
        stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    log = tmp_path / "calls.log"
    variables = {
        "PATH": f"{fakebin}:{sysbin}",
        "HOME": str(home),
        "XDG_DATA_HOME": str(data),
        "XDG_CONFIG_HOME": str(config),
        "LANG": "C.UTF-8",
        "DLAD_LANG": "pl",
        "NO_COLOR": "1",
        "DLAD_START_TIMEOUT": "0",
        "DLAD_TEST_LOG": str(log),
    }
    return Env(tmp_path, home, data, config, fakebin, log, variables)


def test_shellcheck_clean() -> None:
    shellcheck = shutil.which("shellcheck")
    if not shellcheck:
        pytest.skip("shellcheck not installed")
    result = subprocess.run([shellcheck, str(SCRIPT)], capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr


def test_missing_packages_shows_pacman_command_without_running_it(env: Env) -> None:
    for name in ("python3", "ffmpeg", "deno"):
        env.remove_stub(name)
    result = env.run("install", "native")
    assert result.returncode == 1
    assert "sudo pacman -S --needed python ffmpeg deno" in result.stderr
    assert not any(c.split()[0] in ("sudo", "pacman") for c in env.calls())
    assert not env.config_file.exists()


def test_old_python_counts_as_missing(env: Env) -> None:
    result = env.run("install", "native", FAKE_PYTHON="3.11.9")
    assert result.returncode == 1
    assert "sudo pacman -S --needed python\n" in result.stderr
    assert not any(c.split()[0] in ("sudo", "pacman") for c in env.calls())


def test_install_native_writes_config_venv_and_unit(env: Env) -> None:
    library = env.tmp / "music lib"
    result = env.run("install", "native", stdin=f"{library}\n")
    assert result.returncode == 0, result.stderr
    cfg = env.read_config()
    assert cfg == {
        "mode": "native",
        "port": 8765,
        "library": str(library),
        "folders": [],
    }
    assert library.is_dir()
    assert (env.data / "dlad" / "venv" / "bin" / "python").exists()
    pip_calls = [c for c in env.calls() if c.startswith("python -m pip install")]
    deps_call = next(c for c in pip_calls if "ytmusicapi" in c)
    assert "--only-binary=:all:" in deps_call
    assert "yt-dlp[default,secretstorage]" in deps_call
    unit = env.unit_file.read_text(encoding="utf-8")
    assert f"WorkingDirectory={ROOT}" in unit
    assert "--host 127.0.0.1 --port 8765" in unit
    assert f'"{env.data}/dlad/venv/bin/python" -m uvicorn app.main:app' in unit
    assert f'Environment="XDG_DATA_HOME={env.data}"' in unit
    assert "@" not in unit.split("[Unit]", 1)[1]
    assert "systemctl --user daemon-reload" in env.calls()
    assert (env.home / ".local" / "bin" / "dlad").resolve() == SCRIPT


def test_install_asks_only_for_the_library_and_keeps_an_old_contact(env: Env) -> None:
    library = env.tmp / "lib"
    env.write_config(library, extra='mb_contact = "me@example.com"\n')
    library.mkdir()
    result = env.run("install", "native", stdin="\n")
    assert result.returncode == 0, result.stderr
    cfg = env.read_config()
    assert cfg["library"] == str(library)
    assert cfg["mb_contact"] == "me@example.com"
    assert "MusicBrainz" not in result.stdout + result.stderr


def _write_unchosen(env: Env, extra: str = "") -> None:
    env.config_file.parent.mkdir(parents=True, exist_ok=True)
    env.config_file.write_text(
        f'mode = "native"\nport = 8765\nfolders = []\n{extra}', encoding="utf-8"
    )


def _browser_chooses(env: Env, folder: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """What the running app does when the folder is chosen in the browser."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(env.config))
    monkeypatch.setenv("XDG_DATA_HOME", str(env.data))
    config.reset_config_cache()
    try:
        config.save_library(folder)
    finally:
        config.reset_config_cache()


@pytest.mark.parametrize("music_dir", [None, "muzyka"])
def test_install_enter_leaves_the_choice_to_the_browser(env: Env, music_dir: str | None) -> None:
    extra = {"XDG_MUSIC_DIR": str(env.tmp / music_dir)} if music_dir else {}
    result = env.run("install", "native", stdin="\n", **extra)
    assert result.returncode == 0, result.stderr
    assert "library" not in env.read_config()
    assert not (env.home / "Music").exists()
    assert not (env.tmp / "muzyka").exists()
    assert "Folder biblioteki muzyki (Enter = wybiorę w przeglądarce): " in result.stderr
    assert "wybierzesz w przeglądarce" in result.stdout


def test_install_enter_prompt_in_english(env: Env) -> None:
    result = env.run("install", "native", stdin="\n", DLAD_LANG="en")
    assert result.returncode == 0, result.stderr
    assert "Music library folder (Enter = I will choose it in the browser): " in result.stderr


def test_reinstall_enter_shows_and_keeps_the_library(env: Env) -> None:
    library = env.tmp / "lib"
    env.write_config(library)
    result = env.run("install", "native", stdin="\n")
    assert result.returncode == 0, result.stderr
    assert f"[{library}]" in result.stderr
    assert env.read_config()["library"] == str(library)


def test_reinstall_with_a_path_sets_the_library(env: Env) -> None:
    _write_unchosen(env)
    library = env.tmp / "lib"
    result = env.run("install", "native", stdin=f"{library}\n")
    assert result.returncode == 0, result.stderr
    assert env.read_config()["library"] == str(library)
    assert library.is_dir()


@pytest.mark.parametrize("before", ["unchosen", "chosen"])
def test_reinstall_keeps_what_the_browser_chose_during_the_questions(
    env: Env, monkeypatch: pytest.MonkeyPatch, before: str
) -> None:
    if before == "chosen":
        env.write_config(env.tmp / "old")
    else:
        _write_unchosen(env)
    chosen = env.tmp / 'from "browser" \\ ąę'
    process = subprocess.Popen(
        [BASH, str(SCRIPT), "install", "native"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        env=env.vars,
        cwd=env.tmp,
    )
    assert process.stdin and process.stderr
    try:
        seen = b""
        while b"Folder biblioteki" not in seen:  # the question is on the screen
            chunk = os.read(process.stderr.fileno(), 4096)
            assert chunk, seen.decode(errors="replace")
            seen += chunk
        _browser_chooses(env, chosen, monkeypatch)
        _, errors = process.communicate(b"\n", timeout=30)
    finally:
        process.kill()
    assert process.returncode == 0, errors.decode(errors="replace")
    assert env.read_config()["library"] == str(chosen)


def test_folder_commands_do_not_choose_the_library(env: Env) -> None:
    _write_unchosen(env)
    usb = env.tmp / "usb"
    usb.mkdir()
    listing = env.run("folder", "list")
    assert listing.returncode == 0, listing.stderr
    assert "Biblioteka: jeszcze nie wybrana (wybierzesz w przeglądarce)" in listing.stdout
    assert str(env.home / "Music") not in listing.stdout
    assert env.run("folder", "add", str(usb)).returncode == 0
    assert env.read_config() == {
        "mode": "native",
        "port": 8765,
        "folders": [str(usb)],
    }
    assert env.run("folder", "remove", str(usb)).returncode == 0
    assert "library" not in env.read_config()


def test_folder_commands_keep_the_library_chosen_in_the_browser(
    env: Env, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert env.run("install", "native", stdin="\n").returncode == 0
    chosen = env.tmp / "chosen"
    usb = env.tmp / "usb"
    usb.mkdir()
    _browser_chooses(env, chosen, monkeypatch)
    assert env.run("folder", "add", str(usb)).returncode == 0
    assert env.read_config()["library"] == str(chosen)
    assert env.run("folder", "remove", str(usb)).returncode == 0
    assert env.read_config()["library"] == str(chosen)


def test_folder_remove_of_the_library(env: Env) -> None:
    library = env.tmp / "lib"
    env.write_config(library)
    result = env.run("folder", "remove", str(library))
    assert result.returncode == 1
    assert "w Ustawieniach aplikacji albo przez dlad install native" in result.stderr


def test_doctor_says_the_folder_is_not_chosen_yet(env: Env) -> None:
    assert env.run("install", "native", stdin="\n").returncode == 0
    result = env.run("doctor")
    assert result.returncode == 0, result.stdout
    assert "folder muzyki: jeszcze nie wybrany (wybierzesz w przeglądarce)" in result.stdout
    assert "[BŁĄD]" not in result.stdout
    assert str(env.home / "Music") not in result.stdout


ENGINE_OK = """case " $* " in
*" --version "*) echo "Docker version 29.0.0" ;;
*" info "*) echo '["name=rootless"]' ;;
*" inspect "*) exit 1 ;;
esac
exit 0
"""


@pytest.mark.parametrize("before", ["nothing", "unchosen"])
def test_install_container_enter_writes_the_default_folder(env: Env, before: str) -> None:
    if before == "unchosen":
        _write_unchosen(env)
    stub = env.fakebin / "docker"
    stub.write_text(STUB_HEADER.format(bash=BASH) + ENGINE_OK, encoding="utf-8")
    stub.chmod(stub.stat().st_mode | stat.S_IXUSR)
    found = shutil.which("id")
    assert found
    (env.tmp / "sysbin" / "id").symlink_to(found)
    result = env.run("install", "container", stdin="\n")
    assert result.returncode == 0, result.stderr
    default = env.home / "Music" / "dlad"
    assert f"[{default}]" in result.stderr
    cfg = env.read_config()
    assert cfg["mode"] == "container"
    assert cfg["library"] == str(default)
    assert default.is_dir()


# == T23: container mode implemented; the rest is in tests/test_compose.py ==
def test_install_container_without_engine(env: Env) -> None:
    result = env.run("install", "container")
    assert result.returncode == 1
    assert "Nie znaleziono Dockera ani Podmana" in result.stderr
    assert env.calls() == []
    assert not env.config_file.exists()


def test_folder_add_nonexistent(env: Env) -> None:
    library = env.tmp / "lib"
    library.mkdir()
    env.write_config(library)
    before = env.config_file.read_text(encoding="utf-8")
    result = env.run("folder", "add", str(env.tmp / "nope"))
    assert result.returncode == 1
    assert "nie istnieje" in result.stderr
    assert env.config_file.read_text(encoding="utf-8") == before


@pytest.mark.skipif(os.geteuid() == 0, reason="root can write everywhere")
def test_folder_add_not_writable(env: Env) -> None:
    library = env.tmp / "lib"
    library.mkdir()
    env.write_config(library)
    locked = env.tmp / "locked"
    locked.mkdir()
    locked.chmod(0o555)
    try:
        result = env.run("folder", "add", str(locked))
    finally:
        locked.chmod(0o755)
    assert result.returncode == 1
    assert "Brak prawa zapisu" in result.stderr
    assert env.read_config()["folders"] == []


def test_folder_add_list_remove(env: Env) -> None:
    library = env.tmp / "lib"
    library.mkdir()
    existing = env.tmp / "existing"
    existing.mkdir()
    env.write_config(library, [existing], extra='pot = true\n\n[future]\nkey = "x"\n')
    tricky = env.tmp / 'USB "auto" \\ ąę'
    tricky.mkdir()

    result = env.run("folder", "add", str(tricky), FAKE_ACTIVE="0")
    assert result.returncode == 0, result.stderr
    cfg = env.read_config()
    assert cfg["folders"] == [str(existing), str(tricky)]
    assert cfg["pot"] is True and cfg["future"] == {"key": "x"}
    assert cfg["library"] == str(library)
    assert "systemctl --user restart dlad.service" in env.calls()

    again = env.run("folder", "add", str(tricky))
    assert again.returncode == 0
    assert "już jest na liście" in again.stdout
    assert env.read_config()["folders"] == [str(existing), str(tricky)]

    listing = env.run("folder", "list")
    assert listing.returncode == 0
    assert f"Biblioteka: {library}" in listing.stdout
    assert str(tricky) in listing.stdout

    env.log.unlink()
    removed = env.run("folder", "remove", str(tricky))  # service inactive
    assert removed.returncode == 0, removed.stderr
    cfg = env.read_config()
    assert cfg["folders"] == [str(existing)]
    assert cfg["pot"] is True
    assert not any("restart" in c for c in env.calls())

    missing = env.run("folder", "remove", str(tricky))
    assert missing.returncode == 1
    assert "nie ma na liście" in missing.stderr


def test_folder_remove_works_for_unplugged_folder(env: Env) -> None:
    library = env.tmp / "lib"
    library.mkdir()
    gone = env.tmp / "pendrive"
    env.write_config(library, [gone])
    result = env.run("folder", "remove", str(gone))
    assert result.returncode == 0, result.stderr
    assert env.read_config()["folders"] == []


def test_folder_requires_config(env: Env) -> None:
    result = env.run("folder", "list")
    assert result.returncode == 1
    assert "dlad install native" in result.stderr


def _install(env: Env) -> Path:
    library = env.tmp / "lib"
    result = env.run("install", "native", stdin=f"{library}\n")
    assert result.returncode == 0, result.stderr
    env.log.unlink()
    return library


def test_uninstall_no_keeps_data(env: Env) -> None:
    _install(env)
    marker = env.data / "dlad" / "dlad.sqlite3"
    marker.write_text("x", encoding="utf-8")
    result = env.run("uninstall", stdin="n\n")
    assert result.returncode == 0, result.stderr
    assert marker.exists()
    assert env.config_file.exists()
    assert not (env.data / "dlad" / "venv").exists()
    assert not env.unit_file.exists()
    assert not (env.home / ".local" / "bin" / "dlad").exists()
    assert "systemctl --user disable --now dlad.service" in env.calls()


def test_uninstall_yes_removes_data_but_not_library(env: Env) -> None:
    library = _install(env)
    song = library / "song.opus"
    song.write_text("x", encoding="utf-8")
    result = env.run("uninstall", stdin="t\n")
    assert result.returncode == 0, result.stderr
    assert not (env.data / "dlad").exists()
    assert not (env.config / "dlad").exists()
    assert song.exists()


def test_doctor_all_ok(env: Env) -> None:
    _install(env)
    result = env.run("doctor")
    assert result.returncode == 0, result.stdout
    for text in (
        "yt-dlp 2026.11.30",
        "yt-dlp-ejs 0.4.0",
        "ytmusicapi 1.11.2",
        "ffmpeg 7.1.1",
        "Deno 2.5.4",
    ):
        assert f"[OK]    {text}" in result.stdout
    assert "[BŁĄD]" not in result.stdout


def test_doctor_reports_old_deno_and_missing_ffmpeg(env: Env) -> None:
    _install(env)
    env.remove_stub("ffmpeg")
    result = env.run("doctor", FAKE_DENO="2.2.9")
    assert result.returncode == 1
    assert "[BŁĄD]  Deno 2.2.9" in result.stdout
    assert "[BŁĄD]  ffmpeg" in result.stdout


def test_doctor_colors_on_terminal_only(env: Env) -> None:
    _install(env)
    result = env.run("doctor")
    assert "\x1b[" not in result.stdout


def test_up_starts_service_and_opens_browser(env: Env) -> None:
    _install(env)
    result = env.run("up")
    assert result.returncode == 0, result.stderr
    calls = env.calls()
    assert "systemctl --user start dlad.service" in calls
    assert "xdg-open http://127.0.0.1:8765/" in calls


@contextmanager
def _docker_like_port(refused: int) -> Iterator[tuple[int, list[bytes]]]:
    """A port that is open before the app is ready, like the one published by Docker.

    The first `refused` connections are closed without an answer; later ones get HTTP 200.
    Yields the port and the requests that were answered.
    """
    answered: list[bytes] = []
    with socket.create_server(("127.0.0.1", 0)) as server:

        def serve() -> None:
            seen = 0
            while True:
                try:
                    conn, _ = server.accept()
                except OSError:
                    return
                with conn:
                    seen += 1
                    if seen <= refused:
                        continue
                    conn.settimeout(5)
                    try:
                        request = b""
                        # bash sends the request line by line
                        while b"\r\n\r\n" not in request and (part := conn.recv(4096)):
                            request += part
                        if request:
                            conn.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
                            answered.append(request)
                    except OSError:
                        continue

        thread = threading.Thread(target=serve, daemon=True)
        thread.start()
        try:
            yield server.getsockname()[1], answered
        finally:
            server.shutdown(socket.SHUT_RDWR)
            thread.join(timeout=6)


def _set_port(env: Env, port: int) -> None:
    text = env.config_file.read_text(encoding="utf-8")
    env.config_file.write_text(text.replace("port = 8765", f"port = {port}"), encoding="utf-8")


def test_up_waits_for_an_answer_not_only_for_an_open_port(env: Env) -> None:
    _install(env)
    with _docker_like_port(refused=2) as (port, answered):
        _set_port(env, port)
        result = env.run("up", DLAD_START_TIMEOUT="10")
        assert result.returncode == 0, result.stderr
        assert answered, "the browser was opened before the app answered"
        assert f"Host: 127.0.0.1:{port}\r\n".encode() in answered[0]
    assert "jeszcze nie odpowiada" not in result.stderr
    assert f"xdg-open http://127.0.0.1:{port}/" in env.calls()


def test_up_warns_when_the_open_port_never_answers(env: Env) -> None:
    _install(env)
    with _docker_like_port(refused=1000) as (port, _):
        _set_port(env, port)
        result = env.run("up", DLAD_START_TIMEOUT="1")
    assert result.returncode == 0, result.stderr
    assert "jeszcze nie odpowiada" in result.stderr


def test_down_logs_autostart(env: Env) -> None:
    _install(env)
    assert env.run("down").returncode == 0
    assert env.run("logs").returncode == 0
    assert env.run("autostart", "on").returncode == 0
    assert env.run("autostart", "off").returncode == 0
    calls = env.calls()
    assert "systemctl --user stop dlad.service" in calls
    assert "journalctl --user -u dlad.service -n 200 -f" in calls
    assert "systemctl --user enable dlad.service" in calls
    assert "systemctl --user disable dlad.service" in calls


def test_update_reinstalls_and_restarts_running_service(env: Env) -> None:
    _install(env)
    result = env.run("update", FAKE_ACTIVE="0")
    assert result.returncode == 0, result.stderr
    calls = env.calls()
    assert any("--only-binary=:all:" in c and "yt-dlp[default,secretstorage]" in c for c in calls)
    assert "systemctl --user restart dlad.service" in calls


# ---------------------------------------------------------------- language


def test_language_of_messages(env: Env) -> None:
    def first_word(**variables: str) -> str:
        return env.run("help", **variables).stdout.split()[0]

    assert first_word(DLAD_LANG="", LANG="pl_PL.UTF-8") == "Użycie:"
    assert first_word(DLAD_LANG="", LANG="de_DE.UTF-8") == "Usage:"
    assert first_word(DLAD_LANG="en", LANG="pl_PL.UTF-8") == "Usage:"
    choice = env.data / "dlad" / "language"
    choice.parent.mkdir(parents=True)
    choice.write_text("en pl\n", encoding="utf-8")  # chosen in the app's Settings
    assert first_word(DLAD_LANG="", LANG="pl_PL.UTF-8") == "Usage:"
    choice.write_text("auto en\n", encoding="utf-8")
    assert first_word(DLAD_LANG="", LANG="pl_PL.UTF-8") == "Użycie:"


def test_english_errors_and_questions(env: Env) -> None:
    result = env.run("folder", "list", DLAD_LANG="en")
    assert result.returncode == 1
    assert result.stderr.startswith("Error: No configuration (")
    env.write_config(env.tmp)
    result = env.run("uninstall", stdin="y\n", DLAD_LANG="en")
    assert result.returncode == 0, result.stderr
    assert "Also delete the app data" in result.stdout and "[y/N]" in result.stdout
    assert "Data and configuration deleted." in result.stdout
