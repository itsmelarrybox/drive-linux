"""Integration smoke tests for the daemon entry point (review round 2, (b).1).

The two blocking findings of round 2 (daemon.py not importing; Scheduler built
without its now-required clock) passed a 71-green suite because NO test ever
imported the entry-point module or wired the daemon-side constructor call.
These tests close that hole: they import `drivelinux.daemon` and exercise the
production wiring (`build_scheduler`) with stubs.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

import drivelinux.daemon as daemon
from drivelinux.config import AppConfig
from drivelinux.invoker import UploadResult
from drivelinux.scheduler import Scheduler
from drivelinux.watcher import DirtyMarker


def test_daemon_module_imports_cleanly():
    """Round-2 Finding 1 regression guard: entry point must be importable."""
    assert callable(daemon.build_parser)
    parser = daemon.build_parser()
    args = parser.parse_args([])
    assert args.config  # default path resolves


def _fake_app_config(tmp_path: Path) -> AppConfig:
    from drivelinux.config import AppConfig as AC, RemoteConfig
    return AC(
        directories=(tmp_path / "docs",),
        debounce_seconds=60,
        throttle_min_interval=300,
        throttle_max_concurrent=1,
        remote=RemoteConfig(root="/my-files/drive-linux-backup", machine="host1"),
        upload_timeout_s=600,
    )


class _StubState:
    def __init__(self) -> None:
        self.calls: list[tuple[Any, ...]] = []

    def set_uploading(self, directory: str) -> None:
        self.calls.append(("uploading", directory))

    def set_idle(self, last_upload: str, duration_s: float) -> None:
        self.calls.append(("idle", last_upload))

    def set_error(self, directory: str, message: str) -> None:
        self.calls.append(("error", directory, message))

    def set_degraded(self, directory: str, message: str) -> None:
        self.calls.append(("degraded", directory, message))


def test_build_scheduler_wires_production_seams(tmp_path):
    """Round-2 Finding 2 regression guard: build_scheduler must construct a
    valid Scheduler (explicit clock, timeout, on_spawn) — the exact call that
    raised TypeError before."""
    cfg = _fake_app_config(tmp_path)
    marker = DirtyMarker(clock=lambda: 0.0)
    sch = daemon.build_scheduler(cfg, marker, _StubState())
    assert isinstance(sch, Scheduler)


def test_on_spawn_populates_current_proc(tmp_path):
    """Round-2 Finding 3 regression guard: the anti-orphan branch must be
    reachable — on_spawn hands the child to the scheduler, and stop()
    terminates it. Before the fix, `_current_proc` was never populated."""
    cfg = _fake_app_config(tmp_path)
    # The scheduler's constructor re-binds the marker to ITS clock (deliberate
    # F.10 handshake, last wins): mirror the daemon here — same fake clock on
    # both sides after construction, exactly as production shares
    # time.monotonic on both.
    clock_t = [0.0]
    fake = lambda: clock_t[0]  # noqa: E731
    marker = DirtyMarker(clock=fake)
    stub_state = _StubState()
    sch = daemon.build_scheduler(cfg, marker, stub_state)
    marker.set_clock(fake)
    sch._clock = fake
    daemon.bind_spawn_to_scheduler(sch)

    class FakeProc:
        pid = 4242
        poll_return: int | None = None

        def poll(self):
            return FakeProc.poll_return

        def terminate(self):
            FakeProc.poll_return = 0  # simulate dying on SIGTERM

        def wait(self, timeout=None):
            return 0

        def kill(self):
            raise AssertionError("SIGTERM sufficed: kill must not fire")

    daemon.on_spawn_child(FakeProc())  # what run_upload does via on_spawn
    sch._current_proc.poll_return = None  # still "running" at shutdown
    sch.stop()  # must terminate, not orphan
    assert sch._current_proc is None, "child slot cleared after stop"


class _FakeProc:
    """Minimal Popen stand-in: reports 'already exited' so stop() skips terminate."""

    pid = 9999

    def poll(self):
        return 0  # already reaped: stop() must not terminate


def test_execute_upload_registers_child_via_daemon_handshake(tmp_path):
    """End-to-end anti-orphan wiring: a stubbed upload cycle driven through the
    DAEMON handshake (`build_scheduler` + `bind_spawn_to_scheduler`) must
    populate `_current_proc` through on_spawn. This is the path that was dead
    code in round 2 (Finding 3)."""
    cfg = _fake_app_config(tmp_path)
    # The scheduler's constructor re-binds the marker to ITS clock (deliberate
    # F.10 handshake, last wins): mirror the daemon here — same fake clock on
    # both sides after construction, exactly as production shares
    # time.monotonic on both.
    clock_t = [0.0]
    fake = lambda: clock_t[0]  # noqa: E731
    marker = DirtyMarker(clock=fake)
    stub_state = _StubState()
    sch = daemon.build_scheduler(cfg, marker, stub_state)
    marker.set_clock(fake)
    sch._clock = fake
    daemon.bind_spawn_to_scheduler(sch)

    received: list[Any] = []

    def fake_upload(local, remote_target, timeout_s=None, on_spawn=None):
        assert on_spawn is daemon.on_spawn_child, "production on_spawn must be wired"
        on_spawn(_FakeProc())  # sentinel "process"
        received.append(("spawned",))
        return UploadResult(exit_code=0, duration_s=1.0, stdout="ok", stderr="")

    sch._upload_fn = fake_upload
    root = cfg.directories[0]
    marker.mark(root)
    sch.tick_once()          # consume mark, window opens
    clock_t[0] += 60
    sch.tick_once()          # upload executes
    assert received == [("spawned",)], "upload ran through the daemon on_spawn handshake"
    assert isinstance(sch._current_proc, _FakeProc), "_current_proc populated by the handshake"
    sch.stop()               # shutdown clears the slot
    assert sch._current_proc is None
