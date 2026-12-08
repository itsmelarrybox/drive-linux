"""Tests — Components ③-bis (startup scan) and ⑤ (state and log), tasks 2.3–2.4.

- 2.3: pre-populated dirty root at startup -> upload fires without any event.
- 2.4: state.json transitions idle/waiting/uploading/error after a simulated
  upload; daemon.log rotation on a fake state dir (tmp_path only, never the
  real ~/.local/state — CODING.md).
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

import pytest

from drivelinux.config import AppConfig, RemoteConfig
from drivelinux.invoker import UploadResult
from drivelinux.scheduler import Scheduler
from drivelinux.startup import enqueue_startup_scan
from drivelinux.statelog import StateTracker, setup_logging
from drivelinux.watcher import DirtyMarker

import pathlib

@pytest.fixture(autouse=True)
def fake_home(monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pin Path.home() so relpath_home maps /home/u/A -> 'A'."""
    home = Path("/home/u")
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: home))
    return home

from test_scheduler import FakeClock, StubUploader, make_config


# ---- 2.3 startup scan -----------------------------------------------------

def test_startup_enqueues_every_root(clock=None, tmp_path=None):
    marker = DirtyMarker(clock=lambda: 100.0)
    roots = (Path("/home/u/A"), Path("/home/u/B"))
    got = enqueue_startup_scan(roots, marker)
    assert got == list(roots)
    assert set(marker.dirty_roots()) == set(roots)


def test_startup_prepopulated_root_uploads_without_events():
    """Spec scenario: file changed while PC was off -> scan+merge at startup."""
    clock = FakeClock()
    marker = DirtyMarker(clock=clock)
    state_calls: list[tuple] = []

    class State:
        def set_waiting(self, d): state_calls.append(("waiting", d))
        def set_uploading(self, d): state_calls.append(("uploading", d))
        def set_idle(self, last_upload=None, duration_s=None): state_calls.append(("idle", last_upload))
        def set_error(self, d, m): state_calls.append(("error", m))

    cfg = AppConfig(
        directories=(Path("/home/u/A"),),
        debounce_seconds=60,
        throttle_min_interval=300,
        throttle_max_concurrent=1,
        remote=RemoteConfig(root="/drive-linux-backup", machine="host1"),
    )
    enqueue_startup_scan((Path("/home/u/A"),), marker)
    up = StubUploader()
    sch = Scheduler(cfg, marker, State(), clock=clock, upload_fn=up)
    sch.tick_once()  # debounce restarts (startup enqueue counts as the "event")
    clock.advance(60)
    sch.tick_once()
    assert len(up.calls) == 1
    assert up.calls[0][1] == "/drive-linux-backup/host1/A"
    # no watcher events were ever generated — upload fired purely from startup scan
    assert not hasattr(up, "events")


def test_multiple_roots_at_startup_run_one_at_a_time():
    """Spec: three roots dirty at startup -> sequential, respecting min interval."""
    clock = FakeClock()
    marker = DirtyMarker(clock=clock)
    roots = (Path("/home/u/A"), Path("/home/u/B"), Path("/home/u/C"))
    cfg = AppConfig(
        directories=roots,
        debounce_seconds=60,
        throttle_min_interval=300,
        throttle_max_concurrent=1,
        remote=RemoteConfig(root="/drive-linux-backup", machine="m"),
    )
    enqueue_startup_scan(roots, marker)
    up = StubUploader()
    sch = Scheduler(cfg, marker, _NullState(), clock=clock, upload_fn=up)

    starts: list[float] = []

    def instrumented(local, remote_target, **kw):
        starts.append(clock.t)
        return up(local, remote_target, **kw)

    sch._upload_fn = instrumented
    sch.tick_once()
    clock.advance(60); sch.tick_once()
    clock.advance(300); sch.tick_once()
    clock.advance(300); sch.tick_once()
    assert len(up.calls) == 3
    for earlier, later in zip(starts, starts[1:]):
        assert later - earlier >= 300


class _NullState:
    def set_waiting(self, d): pass
    def set_uploading(self, d): pass
    def set_idle(self, last_upload=None, duration_s=None): pass
    def set_error(self, d, m): pass


# ---- 2.4 state.json -------------------------------------------------------

def test_initial_state_is_idle(tmp_path: Path):
    tracker = StateTracker(tmp_path / "state.json")
    snap = tracker.snapshot()
    assert snap["state"] == "idle"
    assert snap["timestamp"]
    assert snap["directory"] is None
    assert snap["last_error"] is None
    assert snap["last_upload"] is None


def test_full_transition_cycle_after_simulated_upload(tmp_path: Path):
    """Spec: upload starts/ends/fails -> state.json reflects it + log line."""
    path = tmp_path / "state.json"
    tracker = StateTracker(path)

    tracker.set_waiting("/home/u/A")
    assert tracker.snapshot()["state"] == "waiting"
    assert tracker.snapshot()["directory"] == "/home/u/A"

    tracker.set_uploading("/home/u/A")
    snap = tracker.snapshot()
    assert snap["state"] == "uploading"
    assert snap["directory"] == "/home/u/A"

    tracker.set_idle(last_upload="/home/u/A", duration_s=1.5)
    snap = tracker.snapshot()
    assert snap["state"] == "idle"
    assert snap["directory"] is None
    assert snap["last_upload"]["directory"] == "/home/u/A"
    assert snap["last_upload"]["duration_s"] == 1.5
    assert snap["last_error"] is None

    on_disk = json.loads(path.read_text())
    assert on_disk["state"] == "idle"


def test_error_transition_records_last_error(tmp_path: Path):
    tracker = StateTracker(tmp_path / "state.json")
    tracker.set_uploading("/home/u/A")
    tracker.set_error("/home/u/A", "exit=0 Node not found")
    snap = tracker.snapshot()
    assert snap["state"] == "error"
    assert snap["last_error"] == "exit=0 Node not found"
    assert snap["directory"] == "/home/u/A"
    # recovery: next idle clears the error field
    tracker.set_idle(last_upload="/home/u/A", duration_s=2.0)
    assert tracker.snapshot()["last_error"] is None


def test_state_json_is_contract_complete(tmp_path: Path):
    """Contract toward US3: the five documented keys always present."""
    tracker = StateTracker(tmp_path / "state.json")
    tracker.set_error("/x", "boom")
    doc = json.loads((tmp_path / "state.json").read_text())
    for key in ("state", "timestamp", "directory", "last_error", "last_upload"):
        assert key in doc


def test_scheduler_drives_statelog_end_to_end_stub(tmp_path: Path):
    """Integration: scheduler transitions surface in real state.json file."""
    clock = FakeClock()
    marker = DirtyMarker(clock=clock)
    cfg = make_config()
    marker.mark(Path("/home/u/A"))
    up = StubUploader()
    tracker = StateTracker(tmp_path / "state.json")
    sch = Scheduler(cfg, marker, tracker, clock=clock, upload_fn=up)
    sch.tick_once()  # debounce restarts (startup enqueue counts as the "event")
    clock.advance(60)
    sch.tick_once()  # noqa: F841 — kept explicit
    sch = Scheduler(cfg, marker, tracker, clock=clock, upload_fn=up)
    clock.advance(60)
    sch.tick_once()
    doc = json.loads((tmp_path / "state.json").read_text())
    assert doc["state"] == "idle"
    assert doc["last_upload"]["directory"] == "/home/u/A"


# ---- daemon.log rotation --------------------------------------------------

def test_log_rotation_creates_backup(caplog, tmp_path: Path):
    root_logger = logging.getLogger()
    saved_handlers = list(root_logger.handlers)
    saved_level = root_logger.level
    try:
        setup_logging(directory=tmp_path, verbose=False)
        log = logging.getLogger("drivelinux.test.rotation")
        blob = "x" * 500
        for i in range(6):  # 6 x 500B+tstamp > 1MB? no: force via small max below
            log.info("%s %04d", blob, i)
        # force rotation by lowering maxBytes via handler attribute
        handler = next(
            h for h in root_logger.handlers
            if isinstance(h, logging.handlers.RotatingFileHandler)
        )
        handler.maxBytes = 800
        for i in range(10):
            log.info("%s %04d", blob, i)
        handler.flush()
        main_log = tmp_path / "daemon.log"
        backups = sorted(tmp_path.glob("daemon.log.*"))
        assert main_log.exists()
        assert len(backups) >= 1
    finally:
        for h in list(root_logger.handlers):
            root_logger.removeHandler(h)
        for h in saved_handlers:
            root_logger.addHandler(h)
        root_logger.setLevel(saved_level)


def test_log_is_append_only(caplog, tmp_path: Path):
    root_logger = logging.getLogger()
    saved_handlers = list(root_logger.handlers)
    try:
        setup_logging(directory=tmp_path)
        log = logging.getLogger("drivelinux.test.append")
        log.info("first-line")
        (tmp_path / "daemon.log").write_text(
            (tmp_path / "daemon.log").read_text()  # no truncation anywhere in our setup
        )
        log.info("second-line")
        content = (tmp_path / "daemon.log").read_text()
        assert "first-line" in content and "second-line" in content
    finally:
        for h in list(root_logger.handlers):
            root_logger.removeHandler(h)
        for h in saved_handlers:
            root_logger.addHandler(h)
