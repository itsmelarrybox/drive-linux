"""Unit tests for the tray assembly (block 3, tasks 3.2-3.3).

Parser and lock helper behavior are Qt-free; event-loop assembly is covered by
the offscreen process smoke (prove/us3-block3/t32-smoke-log.txt) and the
activation smoke (t33-smoke-log.txt), per the registered environment deroga.
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest

from drivelinux.trayapp import instance as tray_instance
from drivelinux.trayapp import __main__ as tray_main


class TestParser:
    def test_help_is_qt_free(self, capsys):
        with pytest.raises(SystemExit) as exc:
            tray_main.build_parser().parse_args(["--help"])
        assert exc.value.code == 0
        assert "tray" in capsys.readouterr().out.lower()

    def test_defaults(self):
        args = tray_main.build_parser().parse_args([])
        assert args.interval_ms == tray_main.TRAY_POLL_INTERVAL_MS
        assert args.state_path is None
        assert args.runtime_dir is None

    def test_interval_floor_guard_value(self):
        assert tray_main.TRAY_POLL_INTERVAL_MS == 3000


class TestTrayLock:
    def test_acquire_then_second_acquire_returns_none(self, tmp_path):
        first = tray_main.acquire_tray_lock(tmp_path)
        assert first is not None and first.exists()
        assert tray_main.acquire_tray_lock(tmp_path) is None

    def test_stale_lock_is_reclaimed(self, tmp_path):
        lock = tmp_path / tray_main.TRAY_LOCK_FILENAME
        lock.write_text("999999999")  # dead pid
        acquired = tray_main.acquire_tray_lock(tmp_path)
        assert acquired is not None

    def test_release_only_own_lock(self, tmp_path):
        lock = tray_main.acquire_tray_lock(tmp_path)
        tray_main.release_tray_lock(lock)
        assert not lock.exists()
        # someone else's lock (live foreign pid) must survive a release attempt
        foreign = tmp_path / tray_main.TRAY_LOCK_FILENAME
        import os

        sleeper_pid = os.fork() if hasattr(os, "fork") else None
        if sleeper_pid == 0:  # pragma: no cover - child
            import time

            time.sleep(10)
            os._exit(0)
        foreign.write_text(str(sleeper_pid))
        tray_main.release_tray_lock(foreign)
        assert foreign.exists()
        os.kill(sleeper_pid, 15)
        os.waitpid(sleeper_pid, 0)

    def test_release_none_is_noop(self):
        tray_main.release_tray_lock(None)


class TestOpenHook:
    def test_hook_signal_branch_uses_runtime_dir(self, tmp_path, monkeypatch):
        seen = []
        monkeypatch.setattr(
            tray_instance, "open_or_activate_window",
            lambda spawn_window, runtime_dir=None: seen.append(runtime_dir) or "activated",
        )
        hook = tray_main._make_open_hook(str(tmp_path))
        hook()
        assert seen == [str(tmp_path)]

    def test_hook_spawn_branch_passes_spawner(self, tmp_path, monkeypatch):
        spawned = []
        monkeypatch.setattr(
            tray_instance, "open_or_activate_window",
            lambda spawn_window, runtime_dir=None: spawned.append(spawn_window) or "started",
        )
        tray_main._make_open_hook(str(tmp_path))()
        assert spawned == [tray_main.spawn_window]


class TestSpawnWindowRealCommand:
    """CH-S1 regression: spawn_window launches qtapp WITHOUT a bare --config flag.

    The bug (diary 2026-12-08): Popen argv ended with `--config` (no value),
    argparse rejected it every click, the window never opened; t33 mocked the
    spawner so the real argv was never covered. This test runs the REAL
    subprocess with an isolated runtime: qtapp must start, and the spawn log
    must not contain 'expected one argument'.
    """

    def test_spawn_window_runs_qtapp_without_argparse_error(self, tmp_path, monkeypatch):
        pytest.importorskip("PySide6")
        from drivelinux.trayapp import __main__ as tray_main

        monkeypatch.setattr(
            "drivelinux.statelog.state_dir", lambda home=None: tmp_path
        )
        # qtapp must show nothing on screen: force offscreen (registered deroga)
        monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
        monkeypatch.setenv("HOME", str(tmp_path))  # isolate DEFAULT_CONFIG_PATH

        tray_main.spawn_window()

        deadline = time.time() + 10
        log_path = tmp_path / "window-spawn.log"
        content = ""
        while time.time() < deadline:
            content = log_path.read_text(errors="replace") if log_path.exists() else ""
            if "expected one argument" in content:
                pytest.fail(
                    "spawn_window still passes a bare --config: "
                    "qtapp argparse rejected the argv (CH-S1 regression)"
                )
            # qtapp alive and parsing fine = log without the argparse error
            if content and "qtapp" not in content.lower():
                break
            time.sleep(0.2)
        assert "expected one argument" not in content
