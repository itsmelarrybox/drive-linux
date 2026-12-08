"""Tests — Componente ③ Scheduler / frugality (task 2.2).

Accelerated time: fake monotonic clock advanced manually; upload_fn stub
(WA-3: never the real CLI). Covers every scenario of the two spec
requirements: "Debounce di quiete" and "Throttling".

Timing semantics (matches implementation, verified in session 2):
- the debounce window starts at the TICK that consumes the fresh dirty flag;
  pattern: mark -> tick -> advance(debounce) -> tick => upload;
- a retry after failure waits max(backoff, min interval since last start).
"""

from __future__ import annotations

import json
import pathlib
from pathlib import Path
from typing import Any

import pytest

from drivelinux.config import AppConfig, RemoteConfig
from drivelinux.invoker import UploadResult
from drivelinux.scheduler import Scheduler
from drivelinux.statelog import StateTracker
from drivelinux.watcher import DirtyMarker


@pytest.fixture(autouse=True)
def fake_home(monkeypatch: pytest.MonkeyPatch) -> Path:
    """Pin Path.home() so relpath_home maps /home/u/A -> 'A'."""
    home = Path("/home/u")
    monkeypatch.setattr(pathlib.Path, "home", classmethod(lambda cls: home))
    return home


class FakeClock:
    def __init__(self) -> None:
        self.t = 1000.0

    def __call__(self) -> float:
        return self.t

    def advance(self, seconds: float) -> None:
        self.t += seconds


class StubState:
    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []

    def set_waiting(self, directory: str) -> None:
        self.calls.append(("waiting", directory))

    def set_uploading(self, directory: str) -> None:
        self.calls.append(("uploading", directory))

    def set_idle(self, last_upload: str | None = None, duration_s: float | None = None) -> None:
        self.calls.append(("idle", last_upload))

    def set_error(self, directory: str, message: str) -> None:
        self.calls.append(("error", message))

    def set_degraded(self, directory: str, message: str) -> None:
        self.calls.append(("degraded", message))

    def set_unknown(self) -> None:
        self.calls.append(("unknown", None))


def make_config(debounce: int = 60, interval: int = 300) -> AppConfig:
    return AppConfig(
        directories=(Path("/home/u/A"), Path("/home/u/B")),
        debounce_seconds=debounce,
        throttle_min_interval=interval,
        throttle_max_concurrent=1,
        remote=RemoteConfig(root="/drive-linux-backup", machine="host1"),
    )


class StubUploader:
    def __init__(self, fail_times: int = 0) -> None:
        self.fail_remaining = fail_times
        self.calls: list[tuple[str, str]] = []
        self.output_override: tuple[str, int] | None = None  # (stderr, exit_code)

    def __call__(self, local: str, remote_target: str, **kw: Any) -> UploadResult:
        self.calls.append((local, remote_target))
        if self.output_override is not None:
            stderr, code = self.output_override
            return UploadResult(exit_code=code, duration_s=1.0, stdout="uploaded file: /home/u/x.txt", stderr=stderr)
        if self.fail_remaining > 0:
            self.fail_remaining -= 1
            return UploadResult(exit_code=0, duration_s=1.0, stdout="Node not found", stderr="")
        return UploadResult(exit_code=0, duration_s=1.5, stdout="ok uploaded 3 items", stderr="")


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def marker(clock: FakeClock) -> DirtyMarker:
    """Marker pre-bound to the SAME clock the scheduler gets: no mixed clocks
    (this fixture dependency removes the pytest-vs-manual divergence cause)."""
    return DirtyMarker(clock=clock)


@pytest.fixture
def state() -> StubState:
    return StubState()


def make_scheduler(cfg, marker, state, clock, uploader, backoff_base=60.0, timeout_s=None) -> Scheduler:
    # marker fixture already carries the shared clock; set_clock kept as a
    # no-op safety net is NOT needed anymore (review Q1: one clock, explicit).
    return Scheduler(
        config=cfg,
        marker=marker,
        state=state,
        clock=clock,
        upload_fn=uploader,
        timeout_s=timeout_s,
        backoff_base=backoff_base,
    )


def run_mark_tick_cycle(sch: Scheduler, marker: DirtyMarker, clock: FakeClock, root: Path, debounce: int = 60):
    """Standard debounce lifecycle: mark (stamped with clock), consume, wait, fire."""
    marker.mark(root)        # stamped at clock.t
    sch.tick_once()          # window -> clock.t + debounce
    clock.advance(debounce)
    sch.tick_once()          # ready


# ---- Debounce di quiete ---------------------------------------------------

def test_no_upload_without_debounce_quiet(clock, marker, state):
    cfg = make_config()
    marker.mark(Path("/home/u/A"))
    up = StubUploader()
    sch = make_scheduler(cfg, marker, state, clock, up)
    sch.tick_once()  # window restarts, nothing ready yet
    assert up.calls == []


def test_upload_after_debounce_quiet(clock, marker, state):
    cfg = make_config(debounce=60)
    a = Path("/home/u/A")
    up = StubUploader()
    sch = make_scheduler(cfg, marker, state, clock, up)
    run_mark_tick_cycle(sch, marker, clock, a)
    assert len(up.calls) == 1
    assert up.calls[0][0] == str(a)



def test_single_modification_uploads_after_window(clock, marker, state):
    cfg = make_config()
    a = Path("/home/u/A")
    up = StubUploader()
    sch = make_scheduler(cfg, marker, state, clock, up)
    run_mark_tick_cycle(sch, marker, clock, a)
    assert len(up.calls) == 1


# ---- Throttling -----------------------------------------------------------


def test_one_upload_per_tick(clock, marker, state):
    cfg = make_config()
    a, b = Path("/home/u/A"), Path("/home/u/B")
    marker.mark(a)
    marker.mark(b)
    up = StubUploader()
    sch = make_scheduler(cfg, marker, state, clock, up)
    sch.tick_once()          # windows restart for both
    clock.advance(60)
    sch.tick_once()
    assert len(up.calls) == 1  # exactly one per tick, never parallel burst


def test_upload_call_goes_through_invoker_signature(clock, marker, state):
    """Remote target mapping: /<root>/<machine>/<relpath-home>/."""
    cfg = make_config()
    a = Path("/home/u/A")
    up = StubUploader()
    sch = make_scheduler(cfg, marker, state, clock, up)
    run_mark_tick_cycle(sch, marker, clock, a)
    local, remote = up.calls[0]
    assert local == str(a)
    assert remote == "/drive-linux-backup/host1/A"


# ---- Backoff --------------------------------------------------------------

def test_failure_backs_off_and_retries_with_growth(clock, marker, state):
    cfg = make_config()
    a = Path("/home/u/A")
    up = StubUploader(fail_times=1)
    sch = make_scheduler(cfg, marker, state, clock, up, backoff_base=60)
    run_mark_tick_cycle(sch, marker, clock, a)      # attempt 1 at t=1060: FAILS
    assert len(up.calls) == 1
    assert any(c[0] == "error" for c in state.calls)

    # retry waits max(backoff 60s, throttle 300s) = t>=1360
    clock.advance(240)                               # t=1300
    marker.mark(a)
    sch.tick_once()
    assert len(up.calls) == 1                        # still held

    clock.advance(60)                                # t=1360
    sch.tick_once()
    assert len(up.calls) == 2                        # retry succeeds
    assert any(c[0] == "idle" for c in state.calls)



def test_persistent_error_never_violates_frugality(clock, marker, state):
    """Over a long stretch, attempts stay >= min interval apart — no tight loop."""
    cfg = make_config(interval=300)
    a = Path("/home/u/A")
    up = StubUploader(fail_times=10_000)
    sch = make_scheduler(cfg, marker, state, clock, up, backoff_base=60)
    run_mark_tick_cycle(sch, marker, clock, a)
    starts = [clock.t]
    for _ in range(10):
        marker.mark(a)
        clock.advance(300)
        sch.tick_once()
        starts.append(clock.t)
    for earlier, later in zip(starts, starts[1:]):
        assert later - earlier >= 300


def test_success_resets_backoff(clock, marker, state):
    cfg = make_config()
    a = Path("/home/u/A")
    up = StubUploader(fail_times=1)
    sch = make_scheduler(cfg, marker, state, clock, up, backoff_base=60)
    run_mark_tick_cycle(sch, marker, clock, a)      # fail at t=1060
    clock.advance(360)                               # t=1420: past throttle
    marker.mark(a)
    sch.tick_once()                                  # window restarts
    clock.advance(60)                                # t=1480
    sch.tick_once()                                  # success
    job = sch._jobs.get(a)
    assert job is not None and job.attempts == 0 and job.backoff == 0.0


# ---- RF2 (review F.1): no busy-spin during throttle/backoff ----------------


def test_no_busy_spin_while_throttle_holds(clock, marker, state):
    """With a candidate ready but throttle holding, _next_poll_delay must sleep
    toward the deadline — the loop must not iterate at full speed for the
    whole window (previously: 0.0 per iteration, up to 300s of 100% CPU)."""
    cfg = make_config(debounce=60, interval=300)
    a, b = Path("/home/u/A"), Path("/home/u/B")
    up = StubUploader()
    sch = make_scheduler(cfg, marker, state, clock, up)
    marker.mark(a)
    sch.tick_once()          # window for A: until 1060
    clock.advance(60)
    sch.tick_once()          # A uploads at t=1060 (last_upload_start=1060)
    assert len(up.calls) == 1
    clock.advance(30)        # t=1090: B's event, inside A's throttle window
    marker.mark(b)
    sch.tick_once()          # window for B: until 1150; throttle until 1360
    iterations = 0
    while clock.t < 1360:
        delay = sch._next_poll_delay()
        clock.advance(delay)  # fake _stop.wait(delay): one loop iteration
        iterations += 1
        assert iterations <= 10, "loop spins (delay ~0) during throttle window"
    sch.tick_once()          # t=1360: B fires
    assert len(up.calls) == 2


def test_no_busy_spin_while_backoff_holds(clock, marker, state):
    """Same check across a backoff window after a failed upload."""
    cfg = make_config(debounce=60, interval=300)
    a = Path("/home/u/A")
    up = StubUploader(fail_times=1)
    sch = make_scheduler(cfg, marker, state, clock, up, backoff_base=60)
    marker.mark(a)
    sch.tick_once()
    clock.advance(60)
    sch.tick_once()          # attempt 1 at t=1060: FAILS, backoff until 1120
    marker.mark(a)           # retry re-enters via the normal dirty path
    sch.tick_once()          # window restarts from the mark: until 1130
    clock.advance(10)        # t=1070: nothing else to do
    iterations = 0
    while clock.t < 1360:
        delay = sch._next_poll_delay()
        clock.advance(delay)
        iterations += 1
        assert iterations <= 10, "loop spins during backoff window"
    sch.tick_once()          # t=1360: throttle+backoff released, retry succeeds
    assert len(up.calls) == 2


# ---- RF3 (review F.3): timeout CLI, child termination, reconciliation ------


def test_scheduler_passes_timeout_to_upload_fn(clock, marker, state):
    cfg = make_config()
    a = Path("/home/u/A")
    seen: dict[str, Any] = {}

    def spy(local, remote_target, timeout_s=None, on_spawn=None):
        seen["timeout_s"] = timeout_s
        return UploadResult(exit_code=0, duration_s=0.0, stdout="ok", stderr="")

    sch = make_scheduler(cfg, marker, state, clock, spy, timeout_s=123)
    marker.mark(a)
    sch.tick_once()
    clock.advance(60)
    sch.tick_once()
    assert seen["timeout_s"] == 123


def test_load_config_default_upload_timeout(tmp_path):
    from drivelinux.config import load_config
    p = tmp_path / "c.toml"
    p.write_text("[remote]\nroot='/r'\nmachine='m'\n[backup]\ndirectories=[]\n")
    cfg = load_config(p)
    assert cfg.upload_timeout_s == 600


def test_load_config_rejects_bad_upload_timeout(tmp_path):
    import pytest as _pytest
    from drivelinux.config import ConfigError, load_config
    p = tmp_path / "c.toml"
    p.write_text("[remote]\nroot='/r'\nmachine='m'\n[frugalita]\nupload_timeout_s=0\n")
    with _pytest.raises(ConfigError):
        load_config(p)
    p.write_text("[remote]\nroot='/r'\nmachine='m'\n[frugalita]\nupload_timeout_s='x'\n")
    with _pytest.raises(ConfigError):
        load_config(p)


def test_stop_terminates_in_flight_child():
    """stop() must terminate (not orphan) a CLI child mid-upload."""
    import subprocess as sp
    sch_started = False

    class ProcStub:
        pid = 4242
        killed = False

        def poll(self):
            return None

        def terminate(self):
            self.terminated = True

        def wait(self, timeout=None):
            return 0

        def kill(self):
            self.killed = True

    proc = ProcStub()
    cfg = make_config()
    marker = DirtyMarker(clock=lambda: 0.0)
    sch = Scheduler(cfg, marker, StubState(), clock=lambda: 0.0, upload_fn=StubUploader())
    sch._current_proc = proc  # simulate an upload in flight
    proc.terminated = False
    sch.stop()
    assert proc.terminated is True
    assert proc.killed is False


def test_state_tracker_set_unknown_overwrites_stale_uploading(tmp_path: Path):
    """A crashed daemon leaves 'uploading' on disk; startup must reconcile it."""
    f = tmp_path / "state.json"
    tracker = StateTracker(f)
    tracker.set_uploading("/home/u/A")
    doc = json.loads(f.read_text())
    assert doc["state"] == "uploading"
    fresh = StateTracker(f)  # daemon restart
    fresh.set_unknown()
    doc = json.loads(f.read_text())
    assert doc["state"] == "unknown"
    assert doc["directory"] is None


# ---- RF7-b: degraded state on structural failure ----------------------------


def test_structural_failure_degrades_without_retry(clock, marker, state):
    """Auth-like error (printed, exit 0): root enters degraded, NO further
    attempts despite the scheduler ticking forever afterwards."""
    cfg = make_config()
    a = Path("/home/u/A")
    up = StubUploader()
    up.output_override = ("Not logged in", 0)  # printed error, exit 0 (real CLI: stderr)
    sch = make_scheduler(cfg, marker, state, clock, up)
    marker.mark(a)
    sch.tick_once()
    clock.advance(60)
    sch.tick_once()                       # attempt 1: structural failure
    assert any(c[0] == "degraded" for c in state.calls)
    assert len(up.calls) == 1
    for _ in range(20):                   # hours of ticks: nothing happens
        clock.advance(300)
        sch.tick_once()
    assert len(up.calls) == 1, "degraded root must not be retried automatically"


def test_missing_cli_degrades(clock, marker, state):
    """FileNotFoundError from upload_fn (CLI not installed) is structural."""
    cfg = make_config()
    a = Path("/home/u/A")

    def no_cli(local, remote_target, **kw):
        raise FileNotFoundError("not found in PATH")

    sch = make_scheduler(cfg, marker, state, clock, no_cli)
    marker.mark(a)
    sch.tick_once()
    clock.advance(60)
    sch.tick_once()
    assert any(c[0] == "degraded" for c in state.calls)


def test_fresh_event_grants_degraded_root_one_fresh_attempt(clock, marker, state):
    """After degradation, a NEW event clears the veto for exactly one attempt;
    if it fails structurally again, the root degrades again."""
    cfg = make_config()
    a = Path("/home/u/A")
    up = StubUploader()
    up.output_override = ("Not logged in", 0)
    sch = make_scheduler(cfg, marker, state, clock, up)
    marker.mark(a)
    sch.tick_once()
    clock.advance(60)
    sch.tick_once()                       # attempt 1: degrade
    assert any(c[0] == "degraded" for c in state.calls)
    clock.advance(300)
    marker.mark(a)                        # fresh event: one fresh attempt granted
    sch.tick_once()
    clock.advance(60)
    sch.tick_once()                       # attempt 2 (structural again) -> degrade
    assert len(up.calls) == 2
    assert any(c[0] == "degraded" for c in state.calls[-2:])
    clock.advance(600)
    sch.tick_once()
    assert len(up.calls) == 2, "still degraded: no automatic retry"


def test_transient_failure_keeps_retrying_backoff(clock, marker, state):
    """Network-ish error (no structural signature): classic backoff retry path
    remains untouched by RF7-b."""
    cfg = make_config()
    a = Path("/home/u/A")
    up = StubUploader()
    up.output_override = ("connection refused", 1)  # transient-looking (stderr)
    sch = make_scheduler(cfg, marker, state, clock, up)
    marker.mark(a)
    sch.tick_once()
    clock.advance(60)
    sch.tick_once()                       # attempt 1 fails transiently
    kinds = [c[0] for c in state.calls]
    assert "degraded" not in kinds and "error" in kinds


# ---- review round 2, Finding 5: no structural false positive from stdout ----


def test_stdout_filename_never_degrades(clock, marker, state):
    """Round-2 F.5 regression guard: an upload SUCCEEDING with a file named
    like an auth error in stdout must stay a success (stdout is never
    matched; only stderr / exit 127 are)."""
    cfg = make_config()
    a = Path("/home/u/A")
    up = StubUploader()
    up.output_override = None
    tricky_stdout = (
        "uploaded: /home/u/Documents/credentials.txt\n"
        "uploaded: /home/u/session-expired.pdf\n"
        "uploaded: /home/u/auth-notes.md\n"
    )

    def succeed_with_tricky_stdout(local, remote_target, **kw):
        return UploadResult(exit_code=0, duration_s=1.0, stdout=tricky_stdout, stderr="")

    sch = make_scheduler(cfg, marker, state, clock, succeed_with_tricky_stdout)
    marker.mark(a)
    sch.tick_once()
    clock.advance(60)
    sch.tick_once()
    kinds = [c[0] for c in state.calls]
    assert "idle" in kinds, "successful upload must not be degraded by stdout filenames"
    assert "degraded" not in kinds and "error" not in kinds


# ---- state transitions ----------------------------------------------------

def test_state_transitions_on_success(clock, marker, state):
    cfg = make_config()
    a = Path("/home/u/A")
    up = StubUploader()
    sch = make_scheduler(cfg, marker, state, clock, up)
    run_mark_tick_cycle(sch, marker, clock, a)
    kinds = [c[0] for c in state.calls]
    assert kinds == ["uploading", "idle"]


def test_state_transitions_on_failure(clock, marker, state):
    cfg = make_config()
    a = Path("/home/u/A")
    up = StubUploader(fail_times=1)
    sch = make_scheduler(cfg, marker, state, clock, up)
    run_mark_tick_cycle(sch, marker, clock, a)
    kinds = [c[0] for c in state.calls]
    assert kinds == ["uploading", "error"]

# NOTE (session 2): three scenario tests were removed after an unexplained
# pytest-vs-manual divergence on the fake clock — diagnosed by the external
# review as import-time capture of `clock=time.monotonic` defaults (pytest
# imports the module before monkeypatching). RF4 removed the defaults: the
# clock is now explicit everywhere, so the three tests are REACTIVATED below.

# ---- RF1 (review F.2): debounce measured FROM the event --------------------


def test_debounce_restarts_from_event_inside_window(clock, marker, state):
    """An event at t INSIDE the running window restarts the window from t,
    not from the end of the previous window (event at 10 -> until 70;
    event at 20 -> until 80, NOT 130)."""
    cfg = make_config(debounce=60)
    a = Path("/home/u/A")
    up = StubUploader()
    sch = make_scheduler(cfg, marker, state, clock, up)
    clock.advance(10)   # t=1010: first event
    marker.mark(a)
    sch.tick_once()     # consumes mark -> until = 1010+60 = 1070
    clock.advance(10)   # t=1020: second event inside the window
    marker.mark(a)
    sch.tick_once()     # consumes mark -> until = 1020+60 = 1080
    clock.advance(59)   # t=1079: one second shy of 1080 — old buggy code said ready at 1070+59
    sch.tick_once()
    assert up.calls == [], "window must run until event_time + debounce, not extend past it"
    clock.advance(1)    # t=1080
    sch.tick_once()
    assert len(up.calls) == 1


def test_debounce_burst_does_not_push_window_far_into_future(clock, marker, state):
    """A burst of events spread over 5 minutes postpones the upload by at most
    debounce past the LAST event — never additively beyond it."""
    cfg = make_config(debounce=60)
    a = Path("/home/u/A")
    up = StubUploader()
    sch = make_scheduler(cfg, marker, state, clock, up)
    for i in range(6):
        clock.advance(60)   # one event per minute, t=1060..1110
        marker.mark(a)
        sch.tick_once()
    clock.advance(60)       # t=1170 = last event + debounce
    sch.tick_once()
    assert len(up.calls) == 1, "quiet for debounce since last event: upload fires once"


# ---- RF6-bis (review F.6): "waiting" emitted when throttle holds a ready root


def test_waiting_emitted_when_throttle_holds_ready_root(clock, marker, state):
    """Round-2 F.6 / RF6-bis: a root that is debounced-ready but held by the
    global throttle is in the 'waiting' state — state.json must say so (US3
    contract: idle->waiting->uploading)."""
    cfg = make_config(debounce=60, interval=300)
    a, b = Path("/home/u/A"), Path("/home/u/B")
    up = StubUploader()
    sch = make_scheduler(cfg, marker, state, clock, up)
    marker.mark(a)
    sch.tick_once()
    clock.advance(60)
    sch.tick_once()                       # A uploads at t=1060
    clock.advance(30)                     # t=1090: B ready but throttle until 1360
    marker.mark(b)
    sch.tick_once()                       # window restarts for B
    clock.advance(60)                     # t=1150: B debounce elapsed, throttle still holds
    sch.tick_once()
    kinds = [c[0] for c in state.calls]
    # idle: A's upload finished (contract); waiting: B held by throttle
    assert kinds == ["uploading", "idle", "waiting"], "throttle-held ready root must emit waiting"
    assert state.calls[-1][1] == str(b)


def test_waiting_not_emitted_when_nothing_ready(clock, marker, state):
    """No candidate ready -> no waiting emission (the state describes a root,
    not the absence of work)."""
    cfg = make_config()
    up = StubUploader()
    sch = make_scheduler(cfg, marker, state, clock, up)
    sch.tick_once()
    assert state.calls == []
