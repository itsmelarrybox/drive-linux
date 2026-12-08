"""Tests for the autostart preference module (change ts1-deb-package, task 3.4).

GUI-free: persistence is exercised via tmp_path (CODING.md: no real ~/.config
writes); the widget integration uses a duck-typed fake checkbox. Lazy import
PySide6 discipline maintained: this module imports no Qt at all.
"""

from __future__ import annotations

import sys
from pathlib import Path

from drivelinux.qtapp.autostart import (
    AUTOSTART_FILENAME,
    autostart_path,
    bind_toggle,
    is_enabled,
    set_enabled,
)


class FakeToggledSignal:
    def __init__(self):
        self.handlers: list[object] = []

    def connect(self, handler: object) -> None:
        self.handlers.append(handler)


class FakeCheckbox:
    def __init__(self):
        self.checked = False
        self.toggled = FakeToggledSignal()
        self.set_checked_calls: list[bool] = []

    def setChecked(self, checked: bool) -> None:  # noqa: N802 (Qt naming)
        self.checked = checked
        self.set_checked_calls.append(checked)

    def emit(self, checked: bool) -> None:
        for h in self.toggled.handlers:
            h(checked)


class TestPersistence:
    def test_set_enabled_true_writes_executable_entry(self, tmp_path):
        set_enabled(True, base_dir=tmp_path, executable="/usr/bin/python3")
        path = autostart_path(tmp_path)
        assert path.exists()
        text = path.read_text(encoding="utf-8")
        assert "Exec=/usr/bin/python3 -m drivelinux.trayapp" in text
        assert "[Desktop Entry]" in text

    def test_set_enabled_false_removes_file(self, tmp_path):
        set_enabled(True, base_dir=tmp_path, executable="/usr/bin/python3")
        set_enabled(False, base_dir=tmp_path)
        assert not autostart_path(tmp_path).exists()
        assert is_enabled(tmp_path) is False

    def test_state_coherence_preexisting_file(self, tmp_path):
        autostart_path(tmp_path).write_text("[Desktop Entry]\nType=Application\n", encoding="utf-8")
        assert is_enabled(tmp_path) is True

    def test_rewrite_is_idempotent(self, tmp_path):
        set_enabled(True, base_dir=tmp_path, executable="/usr/bin/python3")
        first = autostart_path(tmp_path).read_text(encoding="utf-8")
        set_enabled(True, base_dir=tmp_path, executable="/usr/bin/python3")
        assert autostart_path(tmp_path).read_text(encoding="utf-8") == first

    def test_no_temp_residue_after_write(self, tmp_path):
        set_enabled(True, base_dir=tmp_path, executable="/usr/bin/python3")
        residue = [p.name for p in tmp_path.iterdir() if p.name != AUTOSTART_FILENAME]
        assert residue == []


class TestBindToggle:
    def test_initial_sync_follows_existing_file(self, tmp_path):
        cb = FakeCheckbox()
        bind_toggle(cb, base_dir=tmp_path)
        assert cb.set_checked_calls == [False]
        set_enabled(True, base_dir=tmp_path, executable="/usr/bin/python3")
        cb2 = FakeCheckbox()
        bind_toggle(cb2, base_dir=tmp_path)
        assert cb2.set_checked_calls == [True]

    def test_toggle_applies_immediately(self, tmp_path):
        cb = FakeCheckbox()
        bind_toggle(cb, base_dir=tmp_path)
        cb.emit(True)
        assert is_enabled(tmp_path) is True
        cb.emit(False)
        assert is_enabled(tmp_path) is False

    def test_default_base_dir_is_xdg(self):
        expected = Path.home() / ".config" / "autostart" / AUTOSTART_FILENAME
        assert autostart_path() == expected
