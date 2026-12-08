"""Entry point for the Qt configuration window: `python -m drivelinux.qtapp`.

`--help` and bad-PySide6 handling stay Qt-free; the window itself lives in
drivelinux.qtapp.window (block 3, task 3.4). Config-only launch (block 1
behavior) was superseded: running the module always opens the window.
"""

from __future__ import annotations

import pathlib

import argparse
import sys

from drivelinux.config import DEFAULT_CONFIG_PATH
from drivelinux.trayapp.instance import (
    ACTIVATION_SIGNAL,
    acquire_window_lock,
    release_window_lock,
)


def register_activation_handler(app: object, win: object) -> None:
    """Wire SIGUSR1 to raise/activate the existing window (design §5 step 2).
    Qt is not signal-safe by itself: the handler schedules via QTimer (0 ms),
    which fires inside the Qt event loop once Python-level handling completes."""
    from PySide6.QtCore import QTimer

    def handle_activation(_signum, _frame):
        QTimer.singleShot(0, lambda: activate_window(win))

    import signal as _signal

    _signal.signal(ACTIVATION_SIGNAL, handle_activation)


def activate_window(win: object) -> None:
    """Raise/activate the window in a way that works both minimized/iconified
    and on a normal desktop (Qt-safe, called from the event loop)."""
    from PySide6.QtCore import Qt

    state = win.windowState()
    try:
        flags = Qt.WindowState(state)
    except (TypeError, ValueError):
        flags = None
    if flags is not None and flags & Qt.WindowState.WindowMinimized:
        win.setWindowState(flags & ~Qt.WindowState.WindowMinimized | Qt.WindowState.WindowActive)
    else:
        win.setWindowState((flags or Qt.WindowState(0)) | Qt.WindowState.WindowActive)
    win.show()
    win.raise_()
    win.activateWindow()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m drivelinux.qtapp",
        description="drive-linux Qt configuration window",
    )
    parser.add_argument(
        "--config",
        type=str,
        default=str(DEFAULT_CONFIG_PATH),
        metavar="PATH",
        help="path to the TOML config file (default: %(default)s)",
    )
    parser.add_argument(
        "--runtime-dir",
        type=str,
        default=None,
        metavar="DIR",
        help="override the SingleInstance lock directory (tests only)",
    )
    return parser


def run_window(config: str, runtime_dir: str | None = None) -> int:
    """Launch the Qt window. Imports PySide6 here, so a Qt-free machine gets a
    clear message instead of a traceback.

    SingleInstance (design §2 ③): take the window lock at startup; a second
    instance finds a live lock and exits silently (code 3); the lock is
    released at exit via try/finally. `runtime_dir` overrides the lock
    directory (tests only)."""
    try:
        from PySide6.QtWidgets import QApplication
    except ModuleNotFoundError:
        print('PySide6 non installato: esegui \'pip install ".[qt]"\' per la finestra di configurazione.')
        return 2
    from drivelinux.qtapp.window import ConfigWindow

    lock_path = acquire_window_lock(runtime_dir)
    if lock_path is None:
        # A live window already holds the lock: silently exit (design §5).
        return 3

    app = QApplication([])
    # Live Qt application only: unit tests patch QApplication with a fake, and
    # building a QIcon without a live QGuiApplication aborts the process.
    from PySide6.QtGui import QGuiApplication
    if QGuiApplication.instance() is not None:
        app.setApplicationName('drivelinux')  # WM_CLASS -> matches StartupWMClass in the .desktop
        icon_path = pathlib.Path(__file__).resolve().parents[2] / 'assets' / 'icons' / 'app' / 'drivelinux-128.png'
        if icon_path.is_file():
            from PySide6.QtGui import QIcon
            app.setWindowIcon(QIcon(str(icon_path)))
    win = ConfigWindow(config_path=config)
    register_activation_handler(app, win)
    win.show()
    try:
        return app.exec()
    finally:
        release_window_lock(lock_path)


if __name__ == "__main__":
    args = build_parser().parse_args()
    sys.exit(run_window(args.config, runtime_dir=args.runtime_dir))
