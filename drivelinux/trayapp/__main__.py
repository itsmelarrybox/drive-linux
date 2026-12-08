"""Assembly for the systray process: `python -m drivelinux.trayapp`.

Wires design §2 together: QApplication + TrayIcon (②), polling QTimer over
state.json (①) with the FIRST read immediate at startup, and the tray's own
SingleInstance (③ family, separate lock file): a second tray start exits
silently (code 3), mirroring the window's behavior. The tray NEVER touches the
daemon, the CLI, or systemctl (WA-3 / design §1).

`--help` and bad-PySide6 handling stay Qt-free.
"""

from __future__ import annotations

import argparse
import logging
import sys
from pathlib import Path

TRAY_POLL_INTERVAL_MS = 3000  # design §2 ①: 3 s polling, always active
TRAY_LOCK_FILENAME = "drivelinux-tray.lock"  # separate from the window lock
EXIT_SINGLE_INSTANCE = 3

logger = logging.getLogger("drivelinux.trayapp")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m drivelinux.trayapp",
        description="drive-linux system tray (observer of state.json)",
    )
    parser.add_argument(
        "--state-path",
        type=str,
        default=None,
        metavar="PATH",
        help="override the state.json path (tests/smoke only)",
    )
    parser.add_argument(
        "--runtime-dir",
        type=str,
        default=None,
        metavar="DIR",
        help="override the tray lock directory (tests only)",
    )
    parser.add_argument(
        "--interval-ms",
        type=int,
        default=TRAY_POLL_INTERVAL_MS,
        metavar="MS",
        help="polling interval in milliseconds (default: %(default)s)",
    )
    return parser


def acquire_tray_lock(runtime_dir: str | Path | None = None) -> Path | None:
    """Take the tray's own single-instance lock. Returns the lock path, or
    None if a live tray already holds it (second start exits silently)."""
    import os

    from drivelinux.trayapp.instance import (
        clear_if_stale,
        default_runtime_dir,
        read_lock_owner,
    )

    directory = Path(runtime_dir) if runtime_dir is not None else default_runtime_dir()
    lock_path = directory / TRAY_LOCK_FILENAME
    clear_if_stale(lock_path)
    if read_lock_owner(lock_path) is not None:
        return None
    directory.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(str(os.getpid()), encoding="utf-8")
    return lock_path


def release_tray_lock(lock_path: Path | None) -> None:
    """Release the tray lock, never touching a lock owned by someone else."""
    import os

    from drivelinux.trayapp.instance import read_lock_owner

    if lock_path is None:
        return
    if read_lock_owner(lock_path) == os.getpid():
        try:
            lock_path.unlink()
        except OSError:
            pass


def run_tray(
    state_path: str | None = None,
    runtime_dir: str | None = None,
    interval_ms: int = TRAY_POLL_INTERVAL_MS,
) -> int:
    """Launch the tray process. Imports PySide6 here so a Qt-free machine gets
    a clear message instead of a traceback."""
    # Spec systray ADDED (ts1-deb-package): visible diagnostics instead of a
    # silent death when the CLI binary is missing. Checked before any Qt
    # import, so this path is Qt-free and testable.
    from drivelinux.diagnostics import (
        CLI_MISSING_EXIT_CODE,
        check_cli_available,
        cli_missing_message,
    )

    if not check_cli_available():
        print(cli_missing_message(), file=sys.stderr)
        return CLI_MISSING_EXIT_CODE
    try:
        from PySide6.QtCore import QTimer
        from PySide6.QtWidgets import QApplication
    except ModuleNotFoundError:
        print('PySide6 non installato: esegui \'pip install ".[qt]"\' per il systray.')
        return 2

    from drivelinux.trayapp.icon import TrayIcon
    from drivelinux.trayapp.status import read_state_document, render_view

    lock_path = acquire_tray_lock(runtime_dir)
    if lock_path is None:
        # A live tray already runs (autostart + manual double start, design §3).
        logger.info("another tray instance is running; exiting silently")
        return EXIT_SINGLE_INSTANCE

    app = QApplication(["drivelinux-tray"])
    app.setQuitOnLastWindowClosed(False)  # the tray lives until "Esci dal tray"

    from drivelinux.statelog import state_file  # late import keeps --help Qt-free

    path = Path(state_path) if state_path is not None else state_file()
    tray = TrayIcon(
        state_path=path,
        on_quit=app.quit,
        open_action=_make_open_hook(runtime_dir),
    )
    tray.show()

    def poll() -> None:
        doc = read_state_document(path)
        view = render_view(doc)
        if tray.refresh(view):
            logger.info("tray state -> %s", view.kind)
        logger.debug("poll: kind=%s tooltip=%s", view.kind, view.tooltip)

    poll()  # first read immediate (design §2 ①)
    timer = QTimer()
    timer.setInterval(max(250, interval_ms))
    timer.timeout.connect(poll)
    timer.start()
    logger.info("tray started (state=%s, interval_ms=%d, pid=%d)", path, timer.interval(), _pid())

    try:
        return app.exec()
    finally:
        release_tray_lock(lock_path)
        tray.hide()
        logger.info("tray stopped")


def _pid() -> int:
    import os

    return os.getpid()


def _make_open_hook(runtime_dir: str | None):
    """Task 3.3 hook: "Apri configurazione" via design §5 — live window lock ->
    activation signal; otherwise spawn the config window detached."""
    from drivelinux.trayapp.instance import open_or_activate_window

    def open_config() -> None:
        logger.info("open configuration requested (design §5)")
        result = open_or_activate_window(spawn_window, runtime_dir=runtime_dir)
        logger.info("open configuration -> %s", result)

    return open_config


def spawn_window() -> None:
    """Spawn `python -m drivelinux.qtapp` detached (CH-S1: no bare --config,
    contrary to the ambiguous wording of design §5 step 3 — see diary);
    the child takes its own window lock and registers its activation handler.
    Output goes to a tray-side log file (no terminal owns this process)."""
    import subprocess
    import sys

    from drivelinux.statelog import state_dir

    log_dir = state_dir()
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / "window-spawn.log"
    try:
        with open(log_path, "ab") as log_fh:
            subprocess.Popen(
                [sys.executable, "-m", "drivelinux.qtapp"],
                stdout=log_fh,
                stderr=log_fh,
                stdin=subprocess.DEVNULL,
                start_new_session=True,  # detached: survives the tray
            )
        logger.info("spawned config window (log=%s)", log_path)
    except OSError as exc:
        logger.error("failed to spawn config window: %s", exc)


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    return run_tray(
        state_path=args.state_path,
        runtime_dir=args.runtime_dir,
        interval_ms=args.interval_ms,
    )


if __name__ == "__main__":
    sys.exit(main())
