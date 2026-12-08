"""Unit tests for config loader + normalizer: every scenario of the two specs requirements."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

# CI runs the suite as root inside the container; root ignores POSIX
# permission bits, so permission-based tests cannot fail there (they
# still run as normal user locally). Skip them under root.
requires_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="root bypasses permission bits (CI container)"
)

from drivelinux.config import (
    DEFAULT_DEBOUNCE_SECONDS,
    DEFAULT_THROTTLE_MIN_INTERVAL,
    ConfigError,
    load_config,
    normalize_directories,
    relpath_home,
)


def write_config(tmp_path: Path, body: str, name: str = "config.toml") -> Path:
    p = tmp_path / name
    p.write_text(body)
    return p


@pytest.fixture(autouse=True)
def fake_home_under_tmp(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pin HOME to tmp_path so tmp directories ARE under home (RF7-c keeps
    outside-home entries out of the normalizer; tests use tmp_path roots)."""
    monkeypatch.setenv("HOME", str(tmp_path))
    return tmp_path


VALID = """
[backup]
directories = []

[remote]
root = "/drive-linux-backup"
machine = "host1"
"""


def test_valid_config_parses(tmp_path: Path) -> None:
    cfg = load_config(write_config(tmp_path, VALID))
    assert cfg.remote.root == "/drive-linux-backup"
    assert cfg.remote.machine == "host1"
    assert cfg.debounce_seconds == DEFAULT_DEBOUNCE_SECONDS  # frugalita defaults
    assert cfg.throttle_min_interval == DEFAULT_THROTTLE_MIN_INTERVAL
    assert cfg.throttle_max_concurrent == 1
    assert cfg.directories == ()


def test_config_absent_exits(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_config(tmp_path / "missing.toml")


@requires_permissions
def test_config_unreadable_permission(tmp_path: Path) -> None:
    p = write_config(tmp_path, VALID)
    p.chmod(0o000)
    try:
        with pytest.raises(ConfigError):
            load_config(p)
    finally:
        p.chmod(0o644)


def test_config_invalid_toml(tmp_path: Path) -> None:
    with pytest.raises(ConfigError):
        load_config(write_config(tmp_path, "not [valid toml ==="))


def test_remote_missing_is_fatal(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="remote"):
        load_config(write_config(tmp_path, "[backup]\ndirectories = []\n"))


def test_remote_incomplete_is_fatal(tmp_path: Path) -> None:
    body = '[remote]\nroot = "/drive-linux-backup"\n'
    with pytest.raises(ConfigError, match="remote"):
        load_config(write_config(tmp_path, body))


def test_backup_without_directories_starts_idle(tmp_path: Path) -> None:
    cfg = load_config(write_config(tmp_path, "[remote]\nroot='/r'\nmachine='m'\n"))
    assert cfg.directories == ()


def test_tilde_expansion(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HOME", str(tmp_path))
    target = tmp_path / "Documenti" / "Googles"
    target.mkdir(parents=True)
    body = f'[backup]\ndirectories = ["~/Documenti/Googles"]\n\n[remote]\nroot="/drive-linux-backup"\nmachine="host1"\n'
    cfg = load_config(write_config(tmp_path, body))
    assert cfg.directories == (target.resolve(),)


def test_duplicates_removed(tmp_path: Path) -> None:
    d = tmp_path / "dir"
    d.mkdir()
    kept, rejected = normalize_directories([str(d), str(d)])
    assert len(kept) == 1 and kept[0] == d.resolve()


def test_nested_entries_absorbed(tmp_path: Path) -> None:
    parent = tmp_path / "Documenti"
    child = parent / "Googles"
    child.mkdir(parents=True)
    kept, _ = normalize_directories([str(child), str(parent)])
    assert kept == [parent.resolve()], "nested entry absorbed by parent"


def test_nonexistent_rejected_logged_not_fatal(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    real = tmp_path / "real"
    real.mkdir()
    kept, rejected = normalize_directories([str(real), str(tmp_path / "ghost")])
    assert kept == [real.resolve()]
    assert any("ghost" in r for r in rejected)
    assert any("inesistente" in caplog.text.lower() for _ in [1])


def test_relpath_home_mapping(tmp_path: Path) -> None:
    d = tmp_path / "Documenti" / "Googles"
    assert relpath_home(d) == str(Path("Documenti/Googles"))


# ---- RF7-c: directories outside home are dropped with a warning -------------


def test_directory_outside_home_rejected_with_warning(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    real_under_home = tmp_path / "Documenti"
    real_under_home.mkdir()
    outside = Path("/tmp/dl-outside-home-test")
    outside.mkdir(exist_ok=True)
    try:
        kept, rejected = normalize_directories([str(real_under_home), str(outside)])
        assert kept == [real_under_home.resolve()]
        assert any("outside" in r for r in rejected)
        assert any("fuori da home" in caplog.text.lower() for _ in [1])
    finally:
        outside.rmdir()


def test_home_equivalent_paths_accepted(tmp_path: Path) -> None:
    d = tmp_path / "Sub"
    d.mkdir()
    kept, _rejected = normalize_directories([str(d)])
    assert kept == [d.resolve()]
