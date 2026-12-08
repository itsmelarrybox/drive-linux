"""Componente ⑤ Stato e log — logging setup + StateTracker (design.md §1, §5).

- daemon.log: append-only with rotation (RotatingFileHandler, 1 MB x 3).
- state.json: updated at EVERY state transition (idle / waiting / uploading /
  error). Format is the CONTRACT toward US3 systray: UI consumes it without
  touching the core.

State model (design §1, task 2.4):
- "idle"         — no pending work; carries last_upload info when present
- "waiting"      — debounce/throttle elapsed, upload scheduled but not started
- "uploading"    — CLI upload in progress for `directory`
- "error"        — last upload failed for `directory`, `last_error` carries why
                   (transient: scheduler keeps retrying with backoff)
- "degraded"     — structural failure on `directory` (CLI missing / auth):
                   NO automatic retry until a new event or daemon restart
- "unknown"      — reconciliation state written at daemon startup when the
                   on-disk state is stale (e.g. crash during upload): US3
                   must tolerate it as a boot state, not an anomaly.

Transitions: idle->waiting->uploading->idle (success) or uploading->error->
idle (failure, then requeue), uploading->degraded (structural, one recovery
attempt per fresh event). Every write is atomic (tmp+rename) so US3 never
reads a torn file. Known limit: the write is not fsync'd — durable against
readers, not against a crash exactly mid-write (accepted, review round 1 F.10).
"""

from __future__ import annotations

import json
import logging
import logging.handlers
import os
import tempfile
import threading
import time
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

def state_dir(home: Path | None = None) -> Path:
    """Runtime-resolved state dir — review round 2, Finding 7.

    The module constants STATE_DIR/STATE_FILE were bound to Path.home() at
    import time: a monkeypatch of Path.home during tests could not affect
    them, the second half of the pytest-vs-REPL divergence (Q1). Any new
    caller must use these functions, not import-time constants.
    """
    return (home or Path.home()) / ".local" / "state" / "drive-linux"


def state_file(home: Path | None = None) -> Path:
    return state_dir(home) / "state.json"


def log_file(home: Path | None = None) -> Path:
    return state_dir(home) / "daemon.log"

LOG_MAX_BYTES = 1_000_000
LOG_BACKUP_COUNT = 3

STATES = ("idle", "waiting", "uploading", "error", "unknown", "degraded")


def _now_iso(clock: Any = None) -> str:
    if clock is not None:
        return datetime.fromtimestamp(clock(), tz=timezone.utc).isoformat(timespec="seconds")
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class StateTracker:
    """Thread-safe writer of state.json; every transition writes the full file."""

    def __init__(
        self,
        path: Path | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        """`clock` drives the ISO timestamps of state.json (review F.10/11):
        when given it must return EPOCH seconds (time.time-compatible); it
        makes the file's timeline deterministic in tests. Without it, real
        wall clock (UTC) is used. NEVER pass the scheduler's monotonic clock
        here: `datetime.fromtimestamp(mono_seconds)` would produce nonsense
        dates (review round 2, F.8)."""
        self._path = path if path is not None else state_file()
        self._clock = clock
        self._lock = threading.Lock()
        self._doc: dict[str, Any] = {
            "state": "idle",
            "timestamp": _now_iso(clock),
            "directory": None,
            "last_error": None,
            "last_upload": None,
        }

    def _write(self) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(self._path.parent), suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(self._doc, fh, indent=2)
                fh.write("\n")
            os.replace(tmp, self._path)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def _transition(self, new_state: str, **updates: Any) -> None:
        with self._lock:
            self._doc["state"] = new_state
            self._doc["timestamp"] = _now_iso(self._clock)
            for key, value in updates.items():
                self._doc[key] = value
            if new_state not in ("error", "degraded"):  # F.4: keep the reason for both failure states
                self._doc["last_error"] = None
            if new_state != "uploading":
                self._doc["directory"] = updates.get("directory", None)
            self._write()

    # transitions used by the scheduler
    def set_waiting(self, directory: str) -> None:
        self._transition("waiting", directory=directory)

    def set_uploading(self, directory: str) -> None:
        self._transition("uploading", directory=directory)

    def set_idle(self, last_upload: str | None = None, duration_s: float | None = None) -> None:
        upload = {"directory": last_upload, "completed_at": _now_iso(self._clock)}
        if duration_s is not None:
            upload["duration_s"] = round(duration_s, 1)
        self._transition("idle", directory=None, last_upload=upload)

    def set_error(self, directory: str, message: str) -> None:
        self._transition("error", directory=directory, last_error=message)

    def set_unknown(self) -> None:
        """Reconciliation at daemon start (review F.3): a stale \"uploading\" on
        disk cannot be trusted — the process died mid-upload and neither the
        outcome nor the interruption point is recoverable. Emit \"unknown\"
        (not idle: clearing last_error / pretending nothing happened would lie;
        not error: no CLI evidence). First real transition overwrites it."""
        self._transition("unknown", directory=None)

    def set_degraded(self, directory: str, message: str) -> None:
        """Structural failure on this directory (review F.7 decision): the
        daemon stops retrying it until a new event arrives (which triggers one
        fresh attempt) or the daemon restarts. Distinct from \"error\" so US3
        can surface \"needs manual intervention\" vs \"will retry\"."""
        self._transition("degraded", directory=directory, last_error=message)

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._doc)


def setup_logging(directory: Path | None = None, verbose: bool = False) -> None:
    """Append-only rotated log on file, optionally echoed to stdout."""
    directory = directory if directory is not None else state_dir()
    directory.mkdir(parents=True, exist_ok=True)
    handler = logging.handlers.RotatingFileHandler(
        directory / "daemon.log",
        maxBytes=LOG_MAX_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    # Review F.9: daemon.log and state.json share ONE convention — UTC — so a
    # "14:30" in the log is comparable with state.json without knowing which
    # artifact uses which zone.
    fmt = logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s")
    fmt.converter = time.gmtime  # type: ignore[method-assign]
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    # replace existing handlers (idempotent setup across imports/tests)
    for old in list(root.handlers):
        root.removeHandler(old)
    handler.setFormatter(fmt)
    root.addHandler(handler)
    if verbose:
        stream = logging.StreamHandler()
        stream.setFormatter(fmt)
        root.addHandler(stream)
