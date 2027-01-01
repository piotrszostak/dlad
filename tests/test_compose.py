"""Container mode (T23): compose.yaml, Containerfile and the container branch of `dlad`.

No container engine is used: `docker` and `podman` are stubs that print canned
`info` output and log every call. PyYAML is not a dependency, so a small parser
for the block-style YAML subset used by compose.yaml and the generated
compose.override.yaml lives here.
"""

from __future__ import annotations

import os
import re
import shutil
import stat
from pathlib import Path

import pytest

from tests.test_dlad_script import BASH, ROOT, STUB_HEADER, STUBS, SYSTEM_TOOLS, Env

COMPOSE = ROOT / "packaging" / "compose.yaml"
CONTAINERFILE = ROOT / "packaging" / "Containerfile"

# ---------------------------------------------------------------- tiny YAML

_KEY = re.compile(r"^([A-Za-z_][\w.-]*):(?:\s+(.*))?$")


def _strip_comment(line: str) -> str:
    quote = ""
    for i, ch in enumerate(line):
        if quote:
            if ch == "\\" and quote == '"':
                continue
            if ch == quote:
                quote = ""
        elif ch in "\"'":
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] == " "):
            return line[:i].rstrip()
    return line.rstrip()


def _scalar(text: str) -> object:
    text = text.strip()
    if text.startswith('"'):
        assert text.endswith('"') and len(text) >= 2, text
        out, i, body = [], 0, text[1:-1]
        while i < len(body):
            if body[i] == "\\":
                i += 1
                out.append(body[i])
            else:
                assert body[i] != '"', text
                out.append(body[i])
            i += 1
        return "".join(out)
    if text.startswith("'"):
        assert text.endswith("'") and len(text) >= 2, text
        return text[1:-1].replace("''", "'")
    assert not text.startswith(("[", "{", "&", "*", "|", ">")), f"unsupported YAML: {text}"
    if text in ("true", "false"):
        return text == "true"
    return text


def _block(lines: list[tuple[int, str]], i: int, indent: int) -> tuple[object, int]:
    if lines[i][1].startswith("-"):
        items: list[object] = []
        while i < len(lines) and lines[i][0] == indent and lines[i][1].startswith("-"):
            content = lines[i][1][1:].strip()
            j = i + 1
            if _KEY.match(content):
                sub = [(indent + 2, content)]
                while j < len(lines) and lines[j][0] > indent:
                    sub.append(lines[j])
                    j += 1
                value, _ = _block(sub, 0, indent + 2)
            else:
                value = _scalar(content)
            items.append(value)
            i = j
        return items, i
    mapping: dict[str, object] = {}
    while i < len(lines) and lines[i][0] == indent:
        m = _KEY.match(lines[i][1])
        assert m, f"not a mapping line: {lines[i][1]!r}"
        key, rest = m.group(1), m.group(2)
        assert key not in mapping, f"duplicate key {key}"
        if rest:
            mapping[key] = _scalar(rest)
            i += 1
        else:
            assert i + 1 < len(lines) and lines[i + 1][0] > indent, f"empty value for {key}"
            mapping[key], i = _block(lines, i + 1, lines[i + 1][0])
    return mapping, i


def parse_yaml(text: str) -> dict:
    assert "\t" not in text, "tabs in YAML"
    lines = []
    for raw in text.splitlines():
        line = _strip_comment(raw)
        if line.strip():
            lines.append((len(line) - len(line.lstrip(" ")), line.strip()))
    value, end = _block(lines, 0, lines[0][0])
    assert end == len(lines), f"unparsed line: {lines[end]}"
    assert isinstance(value, dict)
    return value


def test_mini_yaml_parser() -> None:
    doc = parse_yaml(
        'a:\n  b: "x # y" # c\n  l:\n    - 1\n    - type: bind\n      source: "\\"q\\""\n  t: true\n'
    )
    assert doc == {"a": {"b": "x # y", "l": ["1", {"type": "bind", "source": '"q"'}], "t": True}}


# ---------------------------------------------------------------- compose.yaml


@pytest.fixture(scope="module")
def service() -> dict:
    doc = parse_yaml(COMPOSE.read_text(encoding="utf-8"))
    assert list(doc["services"]) == ["dlad", "pot"]
    return doc["services"]["dlad"]


def test_compose_pot_profile() -> None:
    """T24: token server only with the pot profile, pinned image, no host port."""
    pot = parse_yaml(COMPOSE.read_text(encoding="utf-8"))["services"]["pot"]
    assert pot["profiles"] == ["pot"]
    assert re.fullmatch(r"docker\.io/[\w/.-]+:\d+\.\d+\.\d+-deno@sha256:[0-9a-f]{64}", pot["image"])
    assert "ports" not in pot and "build" not in pot and "volumes" not in pot
    assert pot["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in pot["security_opt"]
    assert pot["restart"] == "no"
    assert pot["container_name"] == "dlad-pot"


def test_compose_security_keys(service: dict) -> None:
    assert service["user"] == "${PUID}:${PGID}"
    assert service["read_only"] is True
    assert "/tmp" in service["tmpfs"]
    assert service["cap_drop"] == ["ALL"]
    assert "no-new-privileges:true" in service["security_opt"]
    assert service["restart"] == "no"


def test_compose_publishes_only_on_localhost(service: dict) -> None:
    assert service["ports"] == ["127.0.0.1:${DLAD_PORT}:8765"]
    env = service["environment"]
    assert env["DLAD_PORT"] == "${DLAD_PORT}"
    assert env["DLAD_MODE"] == "container"
    assert env["HOME"] == "${DLAD_DATA_DIR}"
    assert env["DENO_DIR"].startswith("${DLAD_DATA_DIR}/")
    assert env["XDG_DATA_HOME"] == "${DLAD_DATA_HOME}"
    assert env["XDG_CONFIG_HOME"] == "${DLAD_CONFIG_HOME}"


def test_compose_mounts_same_paths_only_allowed_folders(service: dict) -> None:
    volumes = service["volumes"]
    assert all(v["type"] == "bind" and v["source"] == v["target"] for v in volumes)
    assert [v["source"] for v in volumes] == [
        "${DLAD_DATA_DIR}",
        "${DLAD_CONFIG_DIR}",
        "${DLAD_LIBRARY}",
    ]
    config = next(v for v in volumes if v["source"] == "${DLAD_CONFIG_DIR}")
    assert config["read_only"] is True
    # An unplugged music disk must not become an empty folder owned by root.
    library = next(v for v in volumes if v["source"] == "${DLAD_LIBRARY}")
    assert library["bind"] == {"create_host_path": False}


def test_compose_has_no_engine_specific_options() -> None:
    text = COMPOSE.read_text(encoding="utf-8")
    body = "\n".join(_strip_comment(line) for line in text.splitlines())
    for forbidden in (
        "userns_mode",
        "keep-id",
        "x-podman",
        "privileged",
        "network_mode",
        "cap_add",
        "pid:",
        ":Z",
        ":z",
        "0.0.0.0",
    ):
        assert forbidden not in body, forbidden


def test_compose_builds_from_project_with_containerfile(service: dict) -> None:
    build = service["build"]
    assert (COMPOSE.parent / build["context"] / build["dockerfile"]).resolve() == CONTAINERFILE
    assert service["container_name"] == "dlad"


# ---------------------------------------------------------------- Containerfile


def test_containerfile() -> None:
    text = CONTAINERFILE.read_text(encoding="utf-8")
    froms = re.findall(r"^FROM\s+(\S+)", text, re.M)
    assert froms == ["docker.io/library/python:3.12-slim"]
    code = "\n".join(line for line in text.splitlines() if not line.startswith("#"))
    assert "alpine" not in code.lower()
    m = re.search(
        r"^COPY --from=docker\.io/denoland/deno:bin-(\d+)\.(\d+)\.(\d+) /deno /usr/local/bin/deno$",
        text,
        re.M,
    )
    assert m, "Deno must come from a pinned denoland/deno:bin-X.Y.Z image"
    assert tuple(int(x) for x in m.groups()) >= (2, 3, 0)
    assert re.search(r"PYTHONDONTWRITEBYTECODE=1", text)
    assert "ffmpeg" in text
    assert '"--host", "0.0.0.0", "--port", "8765"' in text
    assert "--only-binary=:all:" in text


# ---------------------------------------------------------------- dlad script

ENGINE_STUB = r"""
case $1 in
--version) echo "${FAKE_DOCKER_VERSION:-Docker version 28.0.1, build 068a01e}" ;;
info)
  [[ -n ${FAKE_INFO_FAIL-} ]] && exit 1
  if [[ $(basename "$0") == podman ]]; then echo "${FAKE_PODMAN_ROOTLESS:-true}"
  else echo "${FAKE_DOCKER_SECOPTS:-[\"name=apparmor\",\"name=seccomp,profile=builtin\",\"name=cgroupns\"]}"; fi ;;
container) echo "${FAKE_RUNNING:-false}" ;;
image) exit 0 ;;
compose)
  echo "ENV PUID=$PUID PGID=$PGID DLAD_PORT=$DLAD_PORT DLAD_LIBRARY=$DLAD_LIBRARY DLAD_DATA_DIR=$DLAD_DATA_DIR" >>"$DLAD_TEST_LOG"
  exit "${FAKE_COMPOSE_RC:-0}" ;;
exec | run)
  case " $* " in
  *" yt-dlp-ejs "*) echo 0.4.0 ;;
  *" yt-dlp "*) echo 2026.11.30 ;;
  *" ytmusicapi "*) echo 1.11.2 ;;
  *" ffmpeg "*) echo "ffmpeg version 7.1.2-0+deb13u1" ;;
  *" deno "*) echo "deno ${FAKE_DENO:-2.9.9} (stable, release, x86_64-unknown-linux-gnu)" ;;
  esac ;;
esac
exit 0
"""


def _make_env(tmp_path: Path, engines: tuple[str, ...]) -> Env:
    home, data, config = tmp_path / "home", tmp_path / "data", tmp_path / "config"
    sysbin, fakebin = tmp_path / "sysbin", tmp_path / "fakebin"
    for p in (home, data, config, sysbin, fakebin):
        p.mkdir()
    for tool in (*SYSTEM_TOOLS, "cp", "dirname", "basename", "id"):
        found = shutil.which(tool)
        assert found, f"missing basic tool {tool}"
        (sysbin / tool).symlink_to(found)
    header = STUB_HEADER.format(bash=BASH)
    stubs = dict(STUBS)
    for name in engines:
        stubs[name] = ENGINE_STUB
    for name, body in stubs.items():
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


@pytest.fixture
def docker(tmp_path: Path) -> Env:
    return _make_env(tmp_path, ("docker",))


@pytest.fixture
def podman(tmp_path: Path) -> Env:
    return _make_env(tmp_path, ("podman",))


def _override(env: Env) -> dict:
    return parse_yaml((env.config / "dlad" / "compose.override.yaml").read_text(encoding="utf-8"))


def _install(env: Env, **extra: str) -> Path:
    library = env.tmp / "lib"
    result = env.run("install", "container", stdin=f"{library}\n\n", **extra)
    assert result.returncode == 0, result.stderr
    return library


def _compose_calls(env: Env) -> list[str]:
    return [c for c in env.calls() if c.split()[1:2] == ["compose"]]


def _env_line(env: Env) -> str:
    return [c for c in env.calls() if c.startswith("ENV ")][-1]


def test_install_container_rootful_docker(docker: Env) -> None:
    library = _install(docker)
    cfg = docker.read_config()
    assert cfg["mode"] == "container"
    assert cfg["container_engine"] == "docker"
    assert cfg["library"] == str(library)
    assert library.is_dir() and (docker.data / "dlad").is_dir()
    build = next(c for c in _compose_calls(docker) if c.endswith(" build"))
    override = docker.config / "dlad" / "compose.override.yaml"
    assert build == f"docker compose -p dlad -f {COMPOSE} -f {override} build"
    assert f"PUID={os.getuid()} PGID={os.getgid()} DLAD_PORT=8765" in _env_line(docker)
    assert _override(docker) == {"services": {"dlad": {"restart": "no"}}}
    assert (docker.home / ".local" / "bin" / "dlad").resolve() == ROOT / "dlad"


def test_rootless_docker_uses_root_ids(docker: Env) -> None:
    _install(docker, FAKE_DOCKER_SECOPTS='["name=seccomp,profile=builtin","name=rootless"]')
    assert "PUID=0 PGID=0" in _env_line(docker)


def test_rootless_podman_uses_root_ids(podman: Env) -> None:
    _install(podman)
    assert podman.read_config()["container_engine"] == "podman"
    assert "PUID=0 PGID=0" in _env_line(podman)
    assert any(c.startswith("podman compose -p dlad") for c in podman.calls())


def test_rootful_podman_is_refused(podman: Env) -> None:
    result = podman.run("install", "container", stdin="\n\n", FAKE_PODMAN_ROOTLESS="false")
    assert result.returncode == 1
    assert "nie jest obsługiwany" in result.stderr
    assert not _compose_calls(podman)
    assert not podman.config_file.exists()


def test_docker_not_responding(docker: Env) -> None:
    result = docker.run("install", "container", stdin="\n\n", FAKE_INFO_FAIL="1")
    assert result.returncode == 1
    assert "grupy docker" in result.stderr
    assert not _compose_calls(docker)


def test_docker_command_from_podman_docker_means_podman(tmp_path: Path) -> None:
    env = _make_env(tmp_path, ("docker", "podman"))
    _install(env, FAKE_DOCKER_VERSION="podman version 5.7.0")
    assert env.read_config()["container_engine"] == "podman"


def test_engine_kept_with_toml_table(docker: Env) -> None:
    docker.write_config(docker.tmp / "lib", extra='[ui]\ntheme = "dark"\n')
    _install(docker)
    cfg = docker.read_config()
    assert cfg["container_engine"] == "docker"
    assert cfg["ui"] == {"theme": "dark"}


def test_folder_add_generates_override_and_recreates_running_container(docker: Env) -> None:
    _install(docker)
    usb = docker.tmp / 'usb $HOME "x"'
    usb.mkdir()
    result = docker.run("folder", "add", str(usb), FAKE_RUNNING="true")
    assert result.returncode == 0, result.stderr
    volumes = _override(docker)["services"]["dlad"]["volumes"]
    escaped = str(usb).replace("$", "$$")  # compose turns $$ back into $
    assert volumes == [
        {
            "type": "bind",
            "source": escaped,
            "target": escaped,
            "bind": {"create_host_path": False},
        }
    ]
    assert _compose_calls(docker)[-1].endswith(" up -d --force-recreate")


def test_folder_add_with_stopped_container_only_writes_override(docker: Env) -> None:
    _install(docker)
    usb = docker.tmp / "usb"
    usb.mkdir()
    before = len(_compose_calls(docker))
    assert docker.run("folder", "add", str(usb)).returncode == 0
    assert len(_compose_calls(docker)) == before
    assert _override(docker)["services"]["dlad"]["volumes"][0]["source"] == str(usb)
    assert docker.run("folder", "remove", str(usb)).returncode == 0
    assert "volumes" not in _override(docker)["services"]["dlad"]


def test_up_skips_unplugged_folder(docker: Env) -> None:
    _install(docker)
    usb = docker.tmp / "usb"
    usb.mkdir()
    assert docker.run("folder", "add", str(usb)).returncode == 0
    usb.rmdir()
    result = docker.run("up")
    assert result.returncode == 0, result.stderr
    assert "odłączony" in result.stderr
    assert "volumes" not in _override(docker)["services"]["dlad"]
    assert _compose_calls(docker)[-1].endswith(" up -d")
    assert "xdg-open http://127.0.0.1:8765/" in docker.calls()


def test_down_logs_update(docker: Env) -> None:
    _install(docker)
    assert docker.run("down").returncode == 0
    assert docker.run("logs").returncode == 0
    assert docker.run("update", FAKE_RUNNING="true").returncode == 0
    sep = f" -f {docker.config / 'dlad' / 'compose.override.yaml'} "
    tails = [c.split(sep)[1] for c in _compose_calls(docker) if sep in c]
    assert tails[-4:] == [
        "down",
        "logs -f --tail 200",
        "build --no-cache",
        "up -d --force-recreate",
    ]


def test_commands_require_container_install(docker: Env) -> None:
    docker.write_config(docker.tmp / "lib", extra="")
    text = docker.config_file.read_text(encoding="utf-8").replace('"native"', '"container"')
    docker.config_file.write_text(text, encoding="utf-8")
    result = docker.run("up")
    assert result.returncode == 1
    assert "dlad install container" in result.stderr


def test_autostart_podman_enables_podman_restart(podman: Env) -> None:
    _install(podman)
    assert podman.run("autostart", "on").returncode == 0
    assert _override(podman)["services"]["dlad"]["restart"] == "always"
    assert "systemctl --user enable podman-restart.service" in podman.calls()
    assert not any("linger" in c for c in podman.calls())
    assert podman.run("autostart", "off").returncode == 0
    assert _override(podman)["services"]["dlad"]["restart"] == "no"
    assert podman.read_config()["container_restart"] == "no"


def test_autostart_docker_shows_service_command(docker: Env) -> None:
    _install(docker)
    # The systemctl stub exits 0 for everything except is-active, so make
    # is-enabled fail for this test.
    stub = docker.fakebin / "systemctl"
    stub.write_text(
        STUB_HEADER.format(bash=BASH) + '[[ " $* " == *" is-enabled "* ]] && exit 1\nexit 0\n',
        encoding="utf-8",
    )
    result = docker.run("autostart", "on")
    assert result.returncode == 0, result.stderr
    assert "sudo systemctl enable --now docker.service" in result.stderr
    assert not any(c.startswith("sudo") for c in docker.calls())
    assert _override(docker)["services"]["dlad"]["restart"] == "always"


def test_doctor_container(docker: Env) -> None:
    _install(docker)
    result = docker.run("doctor")
    assert result.returncode == 0, result.stdout + result.stderr
    assert "docker z rootem" in result.stdout
    assert "yt-dlp 2026.11.30" in result.stdout
    assert "Deno 2.9.9" in result.stdout
    bad = docker.run("doctor", FAKE_DENO="2.2.0")
    assert bad.returncode == 1
    assert "wymagane co najmniej 2.3.0" in bad.stdout


def test_uninstall_container_keeps_data_on_no(docker: Env) -> None:
    _install(docker)
    result = docker.run("uninstall", stdin="n\n")
    assert result.returncode == 0, result.stderr
    assert any(c.endswith(" down") for c in _compose_calls(docker))
    assert "docker image rm dlad:local" in docker.calls()
    assert not (docker.config / "dlad" / "compose.override.yaml").exists()
    assert docker.config_file.exists()
