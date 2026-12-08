"""Tests for tray CLI diagnostics (change ts1-deb-package, task 2.2).

Qt-free: the check runs before any PySide6 import, so run_tray() is exercisable
directly under an empty PATH. Double-run discipline applies on failure.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from drivelinux.diagnostics import (
    CLI_DOWNLOAD_URL,
    CLI_MISSING_EXIT_CODE,
    check_cli_available,
    cli_missing_message,
)


class TestCheckCliAvailable:
    def test_false_when_binary_absent(self, monkeypatch, tmp_path):
        monkeypatch.setenv("PATH", str(tmp_path))  # empty dir: no proton-drive
        assert check_cli_available() is False

    def test_true_when_binary_present(self, monkeypatch, tmp_path):
        fake = tmp_path / "proton-drive"
        fake.write_text("#!/bin/sh\nexit 0\n")
        fake.chmod(0o755)
        monkeypatch.setenv("PATH", str(tmp_path))
        assert check_cli_available() is True


class TestMissingMessage:
    def test_message_contains_binario_and_link(self):
        msg = cli_missing_message()
        assert "proton-drive" in msg
        assert CLI_DOWNLOAD_URL in msg


class TestTrayStartupExit:
    def test_run_tray_exits_4_with_stderr_when_cli_missing(self, monkeypatch, tmp_path, capsys):
        monkeypatch.setenv("PATH", str(tmp_path))
        from drivelinux.trayapp import __main__ as tm

        rc = tm.run_tray(interval_ms=500)
        assert rc == CLI_MISSING_EXIT_CODE
        err = capsys.readouterr().err
        assert "proton-drive" in err and CLI_DOWNLOAD_URL in err

    def test_real_subprocess_no_cli_on_path(self, monkeypatch, tmp_path):
        """End-to-end over a real process: empty PATH, `python -m drivelinux.trayapp`."""
        env = {
            "PATH": str(tmp_path),
            "PYTHONPATH": str(Path(__file__).resolve().parents[1]),
            "HOME": str(tmp_path),
        }
        proc = subprocess.run(
            [sys.executable, "-m", "drivelinux.trayapp"],
            capture_output=True,
            text=True,
            env=env,
            cwd="/",
        )
        assert proc.returncode == CLI_MISSING_EXIT_CODE
        assert "proton-drive" in proc.stderr and CLI_DOWNLOAD_URL in proc.stderr
