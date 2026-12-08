"""Tests for trayapp.instance (task 2.1) — lock file, stale detection,
activation signal. Pure stdlib, no QApplication, everything under tmp_path."""

from __future__ import annotations

import os
import signal
from pathlib import Path

import pytest

from drivelinux.trayapp import instance


@pytest.fixture
def runtime_dir(tmp_path):
    return tmp_path / "runtime"


def _alive_process() -> int:
    """A process guaranteed to be alive for os.kill(pid, 0): this pytest worker."""
    return os.getpid()


def _fake_dead_pid() -> int:
    """A PID whose only guarantee is absence of a live owner we care about:
    use a reserved-negative guard instead of hoping a PID is free."""
    return -1


class TestDefaultRuntimeDir:
    def test_prefers_xdg_runtime_dir(self, monkeypatch, tmp_path):
        monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path))
        assert instance.default_runtime_dir() == tmp_path

    def test_falls_back_to_temp(self, monkeypatch):
        monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
        import tempfile

        assert instance.default_runtime_dir() == Path(tempfile.gettempdir())


class TestAcquireWindowLock:
    def test_acquires_and_records_pid(self, runtime_dir):
        lock = instance.acquire_window_lock(runtime_dir)
        assert lock is not None
        assert lock.exists()
        assert int(lock.read_text()) == os.getpid()

    def test_refuses_when_live_owner_holds_lock(self, runtime_dir):
        lock = instance.acquire_window_lock(runtime_dir)
        assert lock is not None
        # Simulate a live foreign owner: rewrite PID to this very process group
        # won't do (same pid = "ours"); use a subprocess that stays alive.
        import subprocess
        import sys

        sleeper = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            lock.write_text(str(sleeper.pid))
            assert instance.acquire_window_lock(runtime_dir) is None
        finally:
            sleeper.terminate()
            sleeper.wait()

    def test_takes_over_stale_lock(self, runtime_dir):
        lock = instance.acquire_window_lock(runtime_dir)
        assert lock is not None
        lock.write_text(str(_fake_dead_pid()))
        assert instance.clear_if_stale(lock) == _fake_dead_pid()
        assert not lock.exists()
        second = instance.acquire_window_lock(runtime_dir)
        assert second == lock
        assert int(second.read_text()) == os.getpid()

    def test_second_acquire_after_release(self, runtime_dir):
        lock = instance.acquire_window_lock(runtime_dir)
        instance.release_window_lock(lock)
        assert not lock.exists()
        assert instance.acquire_window_lock(runtime_dir) is not None

    def test_release_does_not_remove_foreign_live_lock(self, runtime_dir):
        import subprocess
        import sys

        lock = instance.acquire_window_lock(runtime_dir)
        sleeper = subprocess.Popen(
            [sys.executable, "-c", "import time; time.sleep(60)"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        try:
            lock.write_text(str(sleeper.pid))
            instance.release_window_lock(lock)
            assert lock.exists(), "must not delete a lock held by a live foreign PID"
        finally:
            sleeper.terminate()
            sleeper.wait()

    def test_release_ignores_none(self):
        instance.release_window_lock(None)  # no-op, no error


class TestNotifyActivation:
    def test_signals_live_owner(self, runtime_dir, monkeypatch):
        lock = instance.acquire_window_lock(runtime_dir)
        lock.write_text("4242")  # live owner (probe passes), PID not ours
        received = []
        monkeypatch.setattr(
            os, "kill", lambda pid, sig: received.append((pid, sig))
        )
        assert instance.notify_activation(runtime_dir) is True
        # the liveness probe os.kill(pid, 0) also passes through; last is the signal
        assert received[-1] == (4242, instance.ACTIVATION_SIGNAL)
        assert instance.ACTIVATION_SIGNAL == signal.SIGUSR1

    def test_returns_false_without_lock(self, runtime_dir):
        assert instance.notify_activation(runtime_dir) is False

    def test_stale_lock_is_cleared_not_signaled(self, runtime_dir):
        lock = instance.acquire_window_lock(runtime_dir)
        lock.write_text(str(_fake_dead_pid()))
        assert instance.notify_activation(runtime_dir) is False
        assert not lock.exists()


class TestOpenOrActivate:
    def test_live_lock_signals_and_skips_spawn(self, runtime_dir, monkeypatch):
        lock = instance.acquire_window_lock(runtime_dir)
        killed = []
        monkeypatch.setattr(os, "kill", lambda pid, sig: killed.append((pid, sig)))
        lock.write_text("4242")
        spawned = []

        def spawn():
            spawned.append(True)

        result = instance.open_or_activate_window(spawn, runtime_dir)
        assert result == instance.RESULT_ACTIVATED
        # liveness probe included; last call must be the activation signal
        assert killed[-1] == (4242, instance.ACTIVATION_SIGNAL)
        assert spawned == [], "window must NOT be spawned when the owner is alive"

    def test_no_lock_spawns_window(self, runtime_dir):
        spawned = []
        result = instance.open_or_activate_window(lambda: spawned.append(1), runtime_dir)
        assert result == instance.RESULT_STARTED
        assert spawned == [1]

    def test_stale_lock_spawns_window(self, runtime_dir):
        lock = instance.acquire_window_lock(runtime_dir)
        lock.write_text(str(_fake_dead_pid()))
        spawned = []
        result = instance.open_or_activate_window(lambda: spawned.append(1), runtime_dir)
        assert result == instance.RESULT_STARTED
        assert spawned == [1]
        assert not lock.exists(), "stale lock must be reclaimed"
