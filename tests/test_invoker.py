"""Stub-based unit tests for the CLI invoker (CODING.md: no real CLI in tests, WA-3)."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from drivelinux import invoker
from drivelinux.invoker import UploadResult, build_upload_command, map_remote_root, run_upload


class FakeCompleted:
    def __init__(self, returncode: int, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr


class _FakePopenCtx:
    """Stub Popen usable both directly and as a context manager (subprocess.run)."""

    def __init__(self, returncode: int = 0, stdout: str = "", stderr: str = "") -> None:
        self.returncode = returncode
        self.stdout = stdout
        self.stderr = stderr
        self.args = ["fake"]

    def communicate(self, input=None, timeout=None):  # type: ignore[no-untyped-def]
        return (self.stdout, self.stderr)

    def poll(self):  # type: ignore[no-untyped-def]
        return self.returncode

    def kill(self):  # type: ignore[no-untyped-def]
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):  # type: ignore[no-untyped-def]
        return False


@pytest.fixture()
def fake_cli(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A fake executable standing in for proton-drive, recording its argv."""
    recorded = tmp_path / "argv.txt"
    fake = tmp_path / "fake-proton-drive"
    fake.write_text("#!/bin/sh\nprintf '%s\\n' \"$@\" > " + str(recorded) + "\nexit ${FAKE_EXIT:-0}\n")
    fake.chmod(0o755)
    monkeypatch.setattr(invoker, "CLI_NAME", "fake-proton-drive")
    monkeypatch.setenv("PATH", f"{tmp_path}/:{os.environ['PATH']}")
    return recorded


@pytest.fixture(autouse=True)
def _no_real_cli(monkeypatch: pytest.MonkeyPatch) -> None:
    """WA-3 safety net: a test reaching the REAL proton-drive fails loudly."""
    monkeypatch.setattr(invoker, "CLI_NAME", "fake-proton-drive")


def test_map_remote_root() -> None:
    assert map_remote_root("/drive-linux-backup") == "/my-files/drive-linux-backup"
    assert map_remote_root("drive-linux-backup") == "/my-files/drive-linux-backup"
    assert map_remote_root("/my-files/x") == "/my-files/x"


def test_build_upload_command_matches_design() -> None:
    cmd = build_upload_command("/home/u/Docs", "/drive-linux-backup/host1/Docs")
    assert cmd[1:4] == ["filesystem", "upload", "/home/u/Docs"]
    # Block-3 finding: the CLI uploads the local dir INTO the parent, so the
    # command carries the PARENT of the target; the mirror materializes at
    # <parent>/<basename> = the target exactly.
    assert cmd[4] == "/my-files/drive-linux-backup/host1"
    assert "merge" in cmd and "create-new-revision" in cmd


def test_remote_parent() -> None:
    from drivelinux.invoker import remote_parent
    assert remote_parent("/drive-linux-backup/host1/Docs") == "/my-files/drive-linux-backup/host1"


def test_run_upload_success(fake_cli: Path) -> None:
    result = run_upload("/some/local", "/drive-linux-backup/host1/local")
    assert result.ok and result.exit_code == 0
    argv = fake_cli.read_text().splitlines()
    # local first, mapped PARENT second (block-3 finding), strategies present
    assert argv[0] == "filesystem"
    assert argv[1] == "upload"
    assert argv[2] == "/some/local"
    assert argv[3] == "/my-files/drive-linux-backup/host1"
    assert "merge" in argv and "create-new-revision" in argv
    assert result.duration_s >= 0


def test_run_upload_exit_code_propagated(fake_cli: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("FAKE_EXIT", "1")
    result = run_upload("/some/local", "/drive-linux-backup/host1/local")
    assert not result.ok and result.exit_code == 1


def test_run_upload_detects_printed_errors_with_zero_exit(fake_cli: Path) -> None:
    """Observed in task 1.4: CLI prints 'Node not found' but exits 0 — must count as failure."""
    recorded_stdout = "Node not found: b\n"
    monkey_exit = {"code": 0}

    import subprocess
    import drivelinux.invoker as inv

    class FakeProc(_FakePopenCtx):
        pass

    def fake_popen(*args, **kwargs):  # type: ignore[no-untyped-def]
        return FakeProc(stdout=recorded_stdout)

    orig = inv.subprocess.Popen
    inv.subprocess.Popen = fake_popen  # type: ignore[method-assign]
    try:
        result = run_upload("/some/local", "/drive-linux-backup/host1/local")
    finally:
        inv.subprocess.Popen = orig  # type: ignore[method-assign]
    assert not result.ok, "printed filesystem error with exit 0 must be a failure"


def test_run_upload_measures_duration(fake_cli: Path) -> None:
    import drivelinux.invoker as inv
    import subprocess
    import time

    class SlowProc(_FakePopenCtx):
        def communicate(self, input=None, timeout=None):  # type: ignore[no-untyped-def]
            time.sleep(0.02)
            return ("Transfer summary:\n  Uploaded: 1 items (1 B)", "")

    orig = inv.subprocess.Popen
    inv.subprocess.Popen = lambda *a, **k: SlowProc()  # type: ignore[method-assign]
    try:
        result = run_upload("/l", "/drive-linux-backup/host1/r")
    finally:
        inv.subprocess.Popen = orig  # type: ignore[method-assign]
    assert result.duration_s >= 0.02
