"""Autostart preference persistence (change ts1-deb-package, capability
qt-config: requirement "Preferenza 'Avvia al login'").

GUI-free module (like badges.py): writes/removes the user autostart .desktop
file atomically (temp write + rename) under a configurable base directory.
Active state = sole existence of the file (discovery approval 2026-12-08:
no distinction between the hand-made file and the toggle-created one).
The file mirrors the tray .desktop entry; Exec uses the current interpreter
so both pip and .deb installations point to a working tray command.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

AUTOSTART_FILENAME = "drivelinux-tray.desktop"

_DESKTOP_ENTRY_TEMPLATE = """[Desktop Entry]
Type=Application
Version=1.0
Name=Drive Linux Tray
GenericName=Proton Drive backup tray
Comment=System tray indicator for drivelinux (backup daemon status)
Exec={executable} -m drivelinux.trayapp
TryExec={executable}
Terminal=false
Categories=Utility;
Icon=drivelinux
StartupWMClass=drivelinux
X-KDE-autostart-after=panel
StartupNotify=false
X-GNOME-Autostart-enabled=true
"""


def autostart_path(base_dir: Path | None = None) -> Path:
    """Path of the user autostart .desktop file (XDG default if no override)."""
    base = base_dir if base_dir is not None else Path.home() / ".config" / "autostart"
    return base / AUTOSTART_FILENAME


def is_enabled(base_dir: Path | None = None) -> bool:
    """Active iff the autostart file exists (no provenance distinction)."""
    return autostart_path(base_dir).exists()


def set_enabled(enabled: bool, base_dir: Path | None = None, executable: str | None = None) -> None:
    """Write (or rewrite) / remove the autostart .desktop file atomically."""
    path = autostart_path(base_dir)
    if not enabled:
        path.unlink(missing_ok=True)
        return
    content = _DESKTOP_ENTRY_TEMPLATE.format(executable=executable or sys.executable)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".autostart-", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        os.replace(tmp, path)  # atomic on same filesystem
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def bind_toggle(widget: object, base_dir: Path | None = None) -> None:
    """Wire a QCheckBox-like widget (duck-typed) to instant-apply autostart.

    Initial state follows the file (scenario "stato coerente all'apertura");
    every toggle applies immediately - no Save button (mockup 2026-12-08).
    """
    widget.setChecked(is_enabled(base_dir))

    def _on_toggled(checked: bool) -> None:
        set_enabled(checked, base_dir)

    widget.toggled.connect(_on_toggled)
