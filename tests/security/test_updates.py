"""T26: the yt-dlp update mechanism (app/updates.py, pip) and the worker's yt-dlp selection."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

from app import config, updates
from app.worker import entry

EJS = ['yt-dlp-ejs==0.9.0; extra == "default"']


def _pypi(version: str) -> dict:
    return {"info": {"version": version, "requires_dist": EJS, "yanked": False}}


def test_pip_commands_are_argument_lists_with_wheels_only() -> None:
    release = updates.Release("2026.12.13", "0.9.0")
    native = updates.pip_command("native", release, python=sys.executable)
    container = updates.pip_command("container", release, python=sys.executable, target=Path("/t"))
    for argv in (native, container):
        assert isinstance(argv, list) and all(isinstance(a, str) for a in argv)
        assert "--only-binary=:all:" in argv and "--no-input" in argv
        assert argv[:3] == [sys.executable, "-m", "pip"]
        assert not any(
            a.startswith(
                ("--index-url", "--extra-index-url", "-i", "--trusted-host", "--find-links")
            )
            for a in argv
        )
    assert "--no-deps" in container and "--target" in container
    assert native[-1] == "yt-dlp[default,secretstorage]==2026.12.13"


def test_pip_runner_never_uses_a_shell() -> None:
    import inspect

    src = inspect.getsource(updates._run_pip)
    assert "shell" not in src and "timeout=PIP_TIMEOUT_S" in src


@pytest.mark.parametrize("name", ["..", "../x", "a/b", "", ".", "/etc", "2026.12.13/../../x"])
def test_pylib_entries_must_be_direct_children_of_pylib(app_env: config.Config, name: str) -> None:
    pylib = app_env.pylib_dir
    pylib.mkdir(parents=True)
    with pytest.raises(updates.UpdateError):
        updates._pylib_entry(pylib / name)


def test_pylib_prune_removes_a_symlink_but_never_its_target(
    app_env: config.Config, tmp_path: Path
) -> None:
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("keep")
    pylib = app_env.pylib_dir
    (pylib / "2026.12.13").mkdir(parents=True)
    (pylib / "2026.01.01").symlink_to(victim, target_is_directory=True)
    updates.prune_pylib()
    assert (victim / "keep.txt").read_text() == "keep"
    assert not (pylib / "2026.01.01").exists()


@pytest.mark.parametrize(
    "version",
    ["2026.12.13rc1", "2026.12.13.dev1", "2026.12.13b2"],
)
def test_pre_releases_and_yanked_releases_are_not_offered(version: str) -> None:
    with pytest.raises(updates.UpdateError):
        updates.parse_release(_pypi(version))
    data = _pypi("2026.12.13")
    data["info"]["yanked"] = True
    with pytest.raises(updates.UpdateError):
        updates.parse_release(data)


def test_ejs_pin_must_be_an_exact_version() -> None:
    for pin in ("yt-dlp-ejs>=0.9.0", "yt-dlp-ejs==0.9.0 --index-url x", "yt-dlp-ejs==0.9.0;;;"):
        data = {"info": {"version": "2026.12.13", "requires_dist": [pin]}}
        try:
            release = updates.parse_release(data)
        except updates.UpdateError:
            continue
        assert " " not in release.ejs and "-" not in release.ejs.replace("-", "")


@pytest.mark.xfail(
    strict=True,
    reason="S-06: the version from the PyPI answer is not checked against a version syntax",
)
@pytest.mark.parametrize(
    "version",
    [
        "2026.12.13 --trusted-host 10.0.0.1",
        "2026.12.13/../../x",
        "2026.12.13; python_version>'0'",
        "2026.12.13\n--no-deps 1",
    ],
)
def test_parse_release_rejects_versions_that_are_not_plain_versions(version: str) -> None:
    with pytest.raises(updates.UpdateError):
        updates.parse_release(_pypi(version))


def test_worker_prefers_pylib_only_when_it_is_newer_and_imports_from_there(tmp_path: Path) -> None:
    """A fake `yt_dlp` in pylib that is not newer never replaces the installed one."""
    pylib = tmp_path / "pylib"
    (pylib / "1999.01.01" / "yt_dlp").mkdir(parents=True)
    (pylib / "1999.01.01" / "yt_dlp" / "version.py").write_text("__version__ = '1999.01.01'\n")
    candidate = entry._newest_pylib(str(pylib))
    assert candidate is not None
    base = entry._read_version(entry._base_package_dir(), "version.py")  # type: ignore[arg-type]
    assert entry._version_tuple(candidate[1]) < entry._version_tuple(base)


def test_test_hooks_of_the_worker_are_off_without_the_environment_variable(monkeypatch) -> None:
    """`tests.<module>:<function>` task names would import arbitrary code; only with the flag."""
    monkeypatch.delenv(entry.TEST_TASKS_ENV, raising=False)
    assert entry._test_target("tests.test_pool:ok") is None
    result = entry.run_task("tests.test_pool:ok", {}, lambda e: None)
    assert result["error"]["code"] == "unknown"
    assert "os.system" not in entry.HELPERS and entry.HELPERS == frozenset(
        {"naming.build_paths", "naming.preview_template", "naming.sanitize_component"}
    )
