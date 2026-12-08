"""Tests for review round 2, Finding 4 (degraded loses last_error) and
Finding 7 (STATE_DIR/STATE_FILE bound at import time)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import drivelinux.statelog as statelog
from drivelinux.statelog import StateTracker


# ---- Round-2 Finding 4: last_error preserved for degraded --------------------


class FakeClock:
    def __init__(self) -> None:
        self.t = 1_700_000_000.0

    def __call__(self) -> float:
        return self.t


def test_set_degraded_keeps_message(tmp_path):
    tr = StateTracker(path=tmp_path / "state.json", clock=FakeClock())
    tr.set_degraded("/home/u/A", "exit=127 proton-drive-cli: not found")
    snap = tr.snapshot()
    assert snap["state"] == "degraded"
    assert snap["last_error"] == "exit=127 proton-drive-cli: not found", (
        "round-2 F.4: the reason must survive the transition, US3 needs it"
    )
    assert snap["directory"] == "/home/u/A"


def test_error_still_keeps_message_and_idle_clears_it(tmp_path):
    tr = StateTracker(path=tmp_path / "state.json", clock=FakeClock())
    tr.set_error("/home/u/A", "boom")
    assert tr.snapshot()["last_error"] == "boom"
    tr.set_idle(last_upload="/home/u/A", duration_s=1.0)
    assert tr.snapshot()["last_error"] is None


# ---- Round-2 Finding 7: state paths resolved at runtime ----------------------


def test_state_dir_function_follows_home(monkeypatch, tmp_path):
    """The deterministic test the reviewer prescribed: with state paths as
    functions (not import-time constants), patching Path.home AFTER import
    must be visible."""
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    expected = tmp_path / ".local" / "state" / "drive-linux"
    assert statelog.state_dir() == expected
    assert statelog.state_file() == expected / "state.json"
    assert statelog.log_file() == expected / "daemon.log"


def test_state_tracker_accepts_explicit_path(tmp_path):
    tr = StateTracker(path=tmp_path / "s.json", clock=FakeClock())
    tr.set_idle(last_upload="/x", duration_s=1.0)
    assert (tmp_path / "s.json").exists()
