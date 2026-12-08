"""Componente ③ Scheduler / frugality — the heart of the daemon (design.md §2/§5).

Rules (spec "Debounce di quiete" + "Throttling"):
- a dirty root becomes an upload candidate only after `debounce_seconds` of
  quiet; any new event restarts the count (fresh dirty flag = new events);
- ONE CLI upload at a time (thread lock), minimum `throttle_min_interval`
  between two upload STARTS;
- on CLI failure the job requeues with growing backoff, capped at
  throttle_min_interval (a persistent error never violates frugality);
- a persistent error surfaces as state "errore" via StateTracker (task 2.4).

Injectable clock: every notion of time comes from a monotonic clock callable.
Tests use a fake clock and never time.sleep (CODING.md).
"""

from __future__ import annotations

import logging
import re
import subprocess
import threading
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .config import AppConfig, relpath_home
from .invoker import UploadResult, run_upload
from .watcher import DirtyMarker

logger = logging.getLogger("drivelinux.scheduler")

DEFAULT_BACKOFF_BASE = 60.0

# Structural failure signatures (RF7-b decision, 2026-12-06; review round 2
# Finding 5): matched ONLY against stderr — a file named "credentials.txt"
# appearing in stdout must never degrade a root. Deliberately unanchored: the
# CLI prefixes diagnostics ("error: not authenticated"). The CLI not being
# installed (exit 127 / FileNotFoundError) is structural too.
_STRUCTURAL_RE = re.compile(
    r"(not logged in|not authenticated|authentication (error|required)|"
    r"unauthorized|api token|session expired)",
    re.IGNORECASE | re.MULTILINE,
)


class StateTrackerLike(Protocol):
    """Contract satisfied by drivelinux.statelog.StateTracker (task 2.4)."""

    def set_waiting(self, directory: str) -> None: ...
    def set_uploading(self, directory: str) -> None: ...
    def set_idle(self, last_upload: str, duration_s: float) -> None: ...
    def set_error(self, directory: str, message: str) -> None: ...
    def set_degraded(self, directory: str, message: str) -> None: ...
    # set_unknown is deliberately NOT in the protocol: it is a daemon-level
    # startup reconciliation (review round 2, Finding 6), not a scheduler call.


@dataclass
class _JobState:
    backoff: float = 0.0
    attempts: int = 0
    no_retry_before: float = 0.0  # clock time before which retries are forbidden


class Scheduler:
    """Consumes dirty roots, uploads one at a time, honors debounce/throttle."""

    def __init__(
        self,
        config: AppConfig,
        marker: DirtyMarker,
        state: StateTrackerLike,
        clock: Callable[[], float],
        upload_fn: Callable[..., UploadResult] = run_upload,
        timeout_s: float | None = None,
        on_spawn: Callable[[subprocess.Popen], None] | None = None,
        backoff_base: float = DEFAULT_BACKOFF_BASE,
    ) -> None:
        self._config = config
        self._marker = marker
        self._state = state
        self._clock = clock
        # Share the scheduler's clock with the marker. Deliberate coupling, kept
        # visible: with a single Scheduler per marker the last construction wins
        # and the two share one clock. See also watcher.DirtyMarker.set_clock.
        self._marker.set_clock(clock)
        self._upload_fn = upload_fn
        self._timeout_s = timeout_s
        self._on_spawn = on_spawn
        self._backoff_base = backoff_base
        self._jobs: dict[Path, _JobState] = {}
        self._debounced_until: dict[Path, float] = {}  # root -> earliest allowed start
        self._current_proc: subprocess.Popen | None = None  # for clean shutdown (review F.3)
        self._degraded: set[Path] = set()  # structural failures: no auto-retry (RF7-b)
        self._upload_lock = threading.Lock()  # one upload at a time
        self._last_upload_start: float | None = None
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def set_current_proc(self, proc: subprocess.Popen) -> None:
        """Register the in-flight CLI child so stop() can terminate it (F.3).

        Review round 2, Finding 3: `_current_proc` existed but nothing
        populated it, leaving the terminate-on-stop branch dead code. The
        daemon wires `on_spawn` to this setter via `on_spawn_child`.
        """
        self._current_proc = proc

    # ---- lifecycle -------------------------------------------------------
    def start(self) -> None:
        self._thread = threading.Thread(target=self._run_loop, name="scheduler", daemon=True)
        self._thread.start()


    def stop(self) -> None:
        self._stop.set()
        # Terminate the current CLI child if an upload is mid-flight (review F.3):
        # without this the daemon thread dies with Python, but the subprocess
        # survives orphaned — potentially mid-upload while state.json lies.
        proc = self._current_proc
        if proc is not None and proc.poll() is None:
            logger.warning("Terminating in-flight upload (pid=%d) at shutdown", proc.pid)
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                logger.error("Upload child pid=%d did not die on SIGTERM: killing", proc.pid)
                proc.kill()
        if self._thread:
            self._thread.join(timeout=10)
        self._current_proc = None  # review round 2 F.3: clear the slot after shutdown

    def _run_loop(self) -> None:
        """Single-threaded loop: sleeps only toward the next deadline (no busy wait)."""
        while not self._stop.is_set():
            delay = self._next_poll_delay()
            if self._stop.wait(timeout=delay):
                return
            try:
                self._tick()
            except Exception:  # noqa: BLE001 — a tick must never kill the loop
                logger.exception("Scheduler tick failed; continuing")

    # ---- timing arithmetic ----------------------------------------------
    def _debounced_candidates(self) -> list[Path]:
        """Roots currently marked dirty AND quiet since debounce window."""
        now = self._clock()
        ready: list[Path] = []
        seen: set[Path] = set()
        for root in self._marker.dirty_roots():
            seen.add(root)
            mark_ts = self._marker.take(root)
            if mark_ts is not None:
                # fresh event(s): the debounce window restarts at the EVENT time
                # (spec: quiet count restarts on every event — review F.2).
                # The clock is monotonic, so the latest mark wins by itself;
                # last mark overwrites the window measured from THAT event.
                # RF7-b: a fresh event grants a degraded root one fresh attempt.
                self._degraded.discard(root)
                self._debounced_until[root] = float(mark_ts) + self._config.debounce_seconds
        # roots already consuming their debounce window remain candidates
        for root, until in self._debounced_until.items():
            if root in seen:
                continue
            seen.add(root)
            if now >= until:
                ready.append(root)
        return ready

    def _earliest_upload_start(self) -> float:
        """Global throttle: min interval between upload starts."""
        if self._last_upload_start is None:
            return 0.0
        return self._last_upload_start + self._config.throttle_min_interval

    def _next_poll_delay(self) -> float:
        """Time to sleep before next tick; caps at 1s granularity for responsiveness.

        Review F.1: throttle/backoff are evaluated BEFORE returning 0.0 — a
        debounced candidate held by throttle/backoff must not spin the loop
        (previously: 0.0 returned for the whole throttle window, CPU at 100%).
        """
        backoff_wait = self._earliest_backoff_release()
        throttle_wait = self._earliest_upload_start() - self._clock()
        waits = [w for w in (backoff_wait, throttle_wait) if w > 0]
        if waits:
            return min(waits)  # held: sleep toward the release deadline, never spin
        if self._debounced_candidates():
            return 0.0  # truly ready right now
        return 1.0

    def _earliest_backoff_release(self) -> float:
        """Earliest moment any backoff-ed root may retry."""
        releases = [j.no_retry_before for j in self._jobs.values() if j.no_retry_before > self._clock()]
        return (min(releases) - self._clock()) if releases else 0.0

    # ---- execution -------------------------------------------------------
    def _tick(self) -> None:
        candidates = self._debounced_candidates()
        if not candidates:
            return
        now = self._clock()

        # Backoff: roots that failed recently must not retry yet. They stay in
        # the dirty set logic via _debounced_until (reset below).
        runnable: list[Path] = []
        for root in candidates:
            # RF7-b: degraded roots get no automatic attempt; a fresh event
            # (consumed in _debounced_candidates) already cleared the veto.
            if root in self._degraded:
                continue
            job = self._jobs.get(root)
            if job is not None and now < job.no_retry_before:
                self._debounced_until[root] = job.no_retry_before  # push back
                continue
            runnable.append(root)
        if not runnable:
            return

        earliest = self._earliest_upload_start()
        if now < earliest:
            # F.6 (2nd review): "waiting" is the state of a root that is ready
            # (debounce elapsed) but held by the global throttle. Emitted here,
            # once per held tick — repeated emissions are harmless (same state
            # rewritten) and informative for US3.
            self._state.set_waiting(str(runnable[0]))
            return  # throttle holds: leave dirty flags alone, retry next tick

        # One upload per tick; process exactly one candidate, keep others queued.
        root = runnable[0]
        self._debounced_until.pop(root, None)
        self._execute_upload(root)
    def _execute_upload(self, root: Path) -> None:
        self._last_upload_start = self._clock()
        job = self._jobs.setdefault(root, _JobState())
        target = self._remote_target(root)
        self._state.set_uploading(str(root))
        logger.info("Upload start: %s -> %s", root, target)
        try:
            result = self._upload_fn(
                local=str(root),
                remote_target=target,
                timeout_s=self._timeout_s,
                on_spawn=self._on_spawn,
            )
        except FileNotFoundError as exc:
            logger.error("CLI not found: %s", exc)
            result = UploadResult(exit_code=127, duration_s=0.0, stdout="", stderr=str(exc))
        except subprocess.TimeoutExpired as exc:
            # Defensive: the real run_upload catches timeouts internally and
            # returns exit_code=-2 (review round 2, F.8). This branch exists
            # only for test stubs that raise; the production timeout path
            # arrives via the synthetic result, not here.
            logger.error("Upload timed out after %.0fs: %s", self._timeout_s, exc)
            result = UploadResult(exit_code=-2, duration_s=float(self._timeout_s), stdout="", stderr=f"timeout: {exc}")
        except Exception as exc:  # noqa: BLE001 — any upload error is a retryable failure
            logger.exception("Upload crashed: %s", exc)
            result = UploadResult(exit_code=-1, duration_s=0.0, stdout="", stderr=str(exc))

        duration = result.duration_s
        # Review round 2, Finding 5: structural signature matched stdout+stderr
        # substrings — a successfully uploaded file literally named
        # "credentials.txt" degraded the root. Now: stderr only (CLI errors are
        # reported there), plus the structural exit 127. The regex is
        # deliberately UNANCHORED: the CLI prefixes diagnostics ("error: not
        # authenticated"), so line-start anchoring would miss real failures.
        structural = result.exit_code == 127 or bool(
            _STRUCTURAL_RE.search(result.stderr)
        )
        if result.ok and not structural:
            # A structural signature printed with exit 0 (observed CLI quirk,
            # task 1.4) must NOT count as success (RF7-b follow-up).
            logger.info("Upload ok: exit=%d %.1fs", result.exit_code, duration)
            self._state.set_idle(last_upload=str(root), duration_s=duration)
            self._jobs[root] = _JobState()  # reset backoff on success
            self._degraded.discard(root)
        elif structural:
            # RF7-b: structural failure — no infinite retry. Degraded root stops
            # being scheduled; a NEW event on it triggers exactly one fresh
            # attempt (auto-recovery check), then degrades again if still broken.
            logger.error(
                "Upload structurally failed (exit=%d): root degraded, no auto-retry: %s",
                result.exit_code,
                root,
            )
            self._state.set_degraded(str(root), f"exit={result.exit_code} {result.stderr.strip()[:200]}")
            self._jobs.pop(root, None)
            self._degraded.add(root)
        else:
            job.attempts += 1
            next_delay = min(
                self._backoff_base * (2 ** (job.attempts - 1)),
                float(self._config.throttle_min_interval),
            )
            self._jobs[root] = _JobState(
                backoff=next_delay,
                attempts=job.attempts,
                no_retry_before=self._clock() + next_delay,
            )
            logger.warning(
                "Upload failed (exit=%d, %.1fs): retry in %.0fs (attempt %d)",
                result.exit_code,
                duration,
                next_delay,
                job.attempts,
            )
            self._state.set_error(
                str(root),
                f"exit={result.exit_code} {result.stderr.strip()[:200]}",
            )

    def _remote_target(self, root: Path) -> str:
        """/<root>/<machine>/<relpath-home>/ mapping (design §3)."""
        rc = self._config.remote
        rel = relpath_home(root)
        return f"{rc.root}/{rc.machine}/{rel}"

    # ---- test seam -------------------------------------------------------
    def tick_once(self) -> None:
        """Public single-step for accelerated tests (no thread involvement)."""
        self._tick()
