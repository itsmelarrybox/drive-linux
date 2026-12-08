"""ApplicationController — Apply-and-restart flow, Qt-free (design.md §5,
change us2-qt-config-window, task 2.2).

Pure logic driven by injectables:
- `systemctl_runner(cmd) -> CompletedProcess-like (returncode, stderr)`: runs
  systemctl; in production it wraps subprocess.run, in tests it is a stub.
- `on_status(text)`: called with the phase label for the UI status line.

Sequence (design §5): freeze -> write config -> systemctl --user restart ->
poll is-active until "active" (bounded) -> re-read -> unfreeze.
Failure policy: write KO = NO restart, target intact; restart/is-active KO =
config stays saved, NO rollback (daemon Restart=on-failure recovers).
"""

from __future__ import annotations

import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

SERVICE = "drive-linux.service"
ACTIVE_POLL_BUDGET_S = 10.0
ACTIVE_POLL_INTERVAL_S = 0.5


@dataclass(frozen=True)
class ApplyOutcome:
    ok: bool
    phase: str  # "write" | "restart" | "poll" | "re-read" | "done"
    message: str


def default_systemctl_runner(cmd: list[str]) -> subprocess.CompletedProcess:
    """Production runner. Unit tests never use this (stub injected instead)."""
    return subprocess.run(cmd, capture_output=True, text=True, timeout=30)


class ApplicationController:
    def __init__(
        self,
        store,  # ConfigStore; typed loosely to keep this module Qt/core-decoupled
        config_path: Path,
        systemctl_runner: Callable[[list[str]], subprocess.CompletedProcess] = default_systemctl_runner,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._store = store
        self._config_path = Path(config_path)
        self._run = systemctl_runner
        self._clock = clock
        self._sleep = sleep
        self.on_status: Callable[[str], None] = lambda text: None  # UI hook

    def _is_active(self) -> bool:
        proc = self._run(["systemctl", "--user", "is-active", SERVICE])
        return proc.returncode == 0 and proc.stdout.strip() == "active"

    def apply(self) -> ApplyOutcome:
        """Full flow. The window disables its controls before calling this and
        re-enables afterwards (assembly, task 3.4)."""
        self.on_status("scrittura config…")

        # 1. Atomic write. On failure: no restart, config intact (design §5).
        try:
            self._store.write_config(self._config_path)
        except Exception as exc:
            return ApplyOutcome(False, "write", f"scrittura fallita, nessun riavvio: {exc}")

        # 2. Restart. On failure: config stays saved, NO rollback (§5).
        self.on_status("riavvio del demone…")
        proc = self._run(["systemctl", "--user", "restart", SERVICE])
        if proc.returncode != 0:
            detail = (proc.stderr or "").strip() or f"exit {proc.returncode}"
            return ApplyOutcome(False, "restart", f"riavvio fallito (config salvato): {detail}")

        # 3. Poll is-active until "active", bounded budget.
        self.on_status("attesa demone attivo…")
        deadline = self._clock() + ACTIVE_POLL_BUDGET_S
        while self._clock() < deadline:
            if self._is_active():
                break
            self._sleep(ACTIVE_POLL_INTERVAL_S)
        else:
            return ApplyOutcome(False, "poll", "demone non attivo entro il budget (config salvato)")

        # 4. Re-read from disk: the window rebuilds a clean list from what is
        # really written, not from the pending state.
        self.on_status("rilettura…")
        from drivelinux.qtapp.store import read_stored_config

        stored = read_stored_config(self._config_path)
        return ApplyOutcome(True, "done", f"applicato; {len(stored.directories)} directory configurate")
