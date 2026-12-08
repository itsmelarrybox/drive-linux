"""Componente ③ SingleInstance — window lock + activation signal (design §2 ③, §5).

Pure stdlib, Qt-free, no CLI calls (WA-3). The US2 config window owns a lock
file recording its PID: if the lock is alive, a second requester (tray hook
"Apri configurazione") sends SIGUSR1 to the existing window process and exits;
if the lock is stale (owner dead), the file is removed and the window can
start normally. The lock lives in XDG_RUNTIME_DIR (fallback: system temp),
overridable via the ``runtime_dir`` argument for tests (tmp_path only, never
the user's real runtime dir per CODING.md).

Lock ownership belongs to the window, not the tray (design §2 lifecycle).
"""

from __future__ import annotations

import os
import signal
import tempfile
from pathlib import Path
from typing import Callable

# Signal sent to the running window to request raise/activate (design §2 ③).
ACTIVATION_SIGNAL = signal.SIGUSR1

LOCK_FILENAME = "drivelinux-window.lock"

RESULT_ACTIVATED = "activated"
RESULT_STARTED = "started"


def default_runtime_dir() -> Path:
    """Runtime dir for the lock: XDG_RUNTIME_DIR, else system temp."""
    return Path(os.environ.get("XDG_RUNTIME_DIR") or tempfile.gettempdir())


def _pid_alive(pid: int) -> bool:
    """True if a process with this PID exists (no signal delivered)."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True  # process exists, owned by someone else
    return True


def read_lock_owner(lock_path: Path) -> int | None:
    """Return the PID recorded in the lock file, or None if absent/unreadable."""
    try:
        return int(lock_path.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def clear_if_stale(lock_path: Path) -> int | None:
    """Remove the lock file if its owner is dead. Returns the stale PID, if any."""
    pid = read_lock_owner(lock_path)
    if pid is not None and not _pid_alive(pid):
        try:
            lock_path.unlink()
        except OSError:
            pass
        return pid
    return None


def acquire_window_lock(runtime_dir: str | Path | None = None) -> Path | None:
    """Try to take the window lock for this process. Returns the lock path, or
    None if a live owner already holds it."""
    directory = Path(runtime_dir) if runtime_dir is not None else default_runtime_dir()
    lock_path = directory / LOCK_FILENAME
    clear_if_stale(lock_path)
    if read_lock_owner(lock_path) is not None:
        return None  # a live window holds the lock
    directory.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(str(os.getpid()), encoding="utf-8")
    return lock_path


def release_window_lock(lock_path: Path | None) -> None:
    """Release the window lock, if we still hold it. Tolerates concurrent
    takeover (stale reclaim by another process): never removes a lock whose
    recorded PID is someone else's live process."""
    if lock_path is None:
        return
    pid = read_lock_owner(lock_path)
    if pid == os.getpid():
        try:
            lock_path.unlink()
        except OSError:
            pass


def notify_activation(runtime_dir: str | Path | None = None) -> bool:
    """Ask the live window owner to raise/activate (design §5 step 2).
    Returns True if the signal was delivered."""
    directory = Path(runtime_dir) if runtime_dir is not None else default_runtime_dir()
    lock_path = directory / LOCK_FILENAME
    clear_if_stale(lock_path)
    pid = read_lock_owner(lock_path)
    if pid is None:
        return False
    try:
        os.kill(pid, ACTIVATION_SIGNAL)
    except OSError:
        return False
    return True


def open_or_activate_window(
    spawn_window: Callable[[], None],
    runtime_dir: str | Path | None = None,
) -> str:
    """Design §5 flow for "Apri configurazione":
    - live lock  -> signal the owner, requester exits (RESULT_ACTIVATED);
    - no lock    -> spawn the window normally (RESULT_STARTED).
    Used by the tray (block 3); the unit tests cover both branches with a stub
    spawner. The window lock is taken by the window itself at startup."""
    if notify_activation(runtime_dir):
        return RESULT_ACTIVATED
    spawn_window()
    return RESULT_STARTED
