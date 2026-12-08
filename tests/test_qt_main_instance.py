"""Tests for qtapp.__main__ SingleInstance delta (task 2.2).

No QApplication anywhere: PySide6 itself is imported lazily by the functions
under test and is never imported at module level, so we exercise the hooks
with plain stub objects. All lock activity happens under tmp_path.
"""

from __future__ import annotations

import os
import signal
import sys

import pytest

from drivelinux.qtapp import __main__ as entry
from drivelinux.trayapp import instance


@pytest.fixture(autouse=True)
def no_real_signal_wiring(monkeypatch):
    """Never touch the real SIGUSR1 disposition of the pytest process."""
    wired = {}
    monkeypatch.setattr(
        signal, "signal", lambda sig, handler: wired.setdefault(sig, handler)
    )
    return wired


@pytest.fixture(autouse=True)
def _restore_modules_and_platform(monkeypatch):
    """These tests import PySide6 (importorskip). Restore sys.modules afterwards
    so the Qt-free guard in test_qt_store.py keeps holding for the rest of the
    suite; remember the platform for QT_QPA_PLATFORM (block 3 smoke discipline)."""
    saved_modules = dict(sys.modules)
    saved_platform = os.environ.get("QT_QPA_PLATFORM")
    yield
    for name in list(sys.modules):
        if name not in saved_modules:
            del sys.modules[name]
    sys.modules.update({k: v for k, v in saved_modules.items()})
    if saved_platform is None:
        os.environ.pop("QT_QPA_PLATFORM", None)
    else:
        os.environ["QT_QPA_PLATFORM"] = saved_platform


class StubWin:
    def __init__(self):
        self.calls = []

    def windowState(self):
        return 0

    def setWindowState(self, s):
        self.calls.append(("setWindowState", s))

    def show(self):
        self.calls.append("show")

    def raise_(self):
        self.calls.append("raise_")

    def activateWindow(self):
        self.calls.append("activateWindow")


class TestRegisterActivationHandler:
    def test_installs_sigusr1_handler(self, no_real_signal_wiring):
        pytest.importorskip("PySide6.QtCore")
        win = StubWin()
        entry.register_activation_handler(object(), win)
        assert signal.SIGUSR1 in no_real_signal_wiring
        assert no_real_signal_wiring[signal.SIGUSR1].__name__ == "handle_activation"

    def test_handler_raises_window_via_timer(self, monkeypatch, no_real_signal_wiring):
        win = StubWin()
        scheduled = []
        pytest.importorskip("PySide6.QtCore")
        from PySide6.QtCore import QTimer

        monkeypatch.setattr(QTimer, "singleShot", lambda ms, fn: scheduled.append((ms, fn)))
        entry.register_activation_handler(object(), win)
        handler = no_real_signal_wiring[signal.SIGUSR1]
        handler(signal.SIGUSR1, None)  # simulate the signal arriving
        assert scheduled, "handler must schedule activation on the Qt loop"
        ms, fn = scheduled[0]
        assert ms == 0
        fn()  # run the scheduled activation now
        assert "show" in win.calls
        assert "raise_" in win.calls and "activateWindow" in win.calls


class TestActivateWindow:
    def test_unminimized_window_activates(self):
        win = StubWin()
        entry.activate_window(win)
        assert [c[0] if isinstance(c, tuple) else c for c in win.calls] == [
            "setWindowState",
            "show",
            "raise_",
            "activateWindow",
        ]
        flag = win.calls[0][1]
        from PySide6.QtCore import Qt

        assert flag == Qt.WindowState.WindowActive  # from a 0 (no-state) window


class TestRunWindowLock:
    """run_window imports ConfigWindow inside the function, so we patch the
    ConfigWindow ATTRIBUTE on the already-imported module `drivelinux.qtapp.window`
    (not on our entry module). No real widget is ever constructed."""

    @pytest.fixture
    def fake_qt(self, monkeypatch):
        pytest.importorskip("PySide6.QtCore")
        from PySide6.QtCore import QCoreApplication  # noqa: F401

        import drivelinux.qtapp.window as window_mod

        created = {"count": 0}

        class FakeWin:
            def __init__(self, config_path, **kw):
                created["count"] += 1
                created["config_path"] = config_path

            def show(self):
                created["shown"] = True

        monkeypatch.setattr(window_mod, "ConfigWindow", FakeWin)
        return created

    def test_second_instance_exits_with_code_3(self, tmp_path, monkeypatch, fake_qt):
        pytest.importorskip("PySide6.QtWidgets")
        import PySide6.QtWidgets as QtWidgets

        # A live foreign owner: this very pytest process.
        (tmp_path / instance.LOCK_FILENAME).write_text(str(os.getpid()))

        class FakeApp:
            def exec(self):
                raise AssertionError("event loop must never start in the loser")

        monkeypatch.setattr(QtWidgets, "QApplication", lambda *a, **k: FakeApp())
        rc = entry.run_window("nonexistent.toml", runtime_dir=tmp_path)
        assert rc == 3
        assert fake_qt.get("count", 0) == 0, "loser must not construct a window"
        assert (tmp_path / instance.LOCK_FILENAME).read_text() == str(os.getpid())

    def test_lock_taken_and_released_on_close(self, tmp_path, monkeypatch, fake_qt):
        pytest.importorskip("PySide6.QtWidgets")
        import PySide6.QtWidgets as QtWidgets

        lockfile = tmp_path / instance.LOCK_FILENAME

        class FakeApp:
            def __init__(self, *a):
                self.window_icon = None
                self.application_name = None

            def setApplicationName(self, name):
                self.application_name = name

            def setWindowIcon(self, icon):
                self.window_icon = icon

            def exec(self):
                return 0

        fake_app_holder = {}
        real_fake = FakeApp

        def fake_app_factory(*a, **k):
            inst = real_fake(*a, **k)
            fake_app_holder['inst'] = inst
            return inst

        monkeypatch.setattr(QtWidgets, "QApplication", fake_app_factory)
        rc = entry.run_window("nonexistent.toml", runtime_dir=tmp_path)
        assert rc == 0
        assert fake_qt["count"] == 1
        # Under the fake there is no live QGuiApplication instance: production code
        # skips setApplicationName/setWindowIcon entirely (they abort without one).
        # The real-app path is covered by the visual check in production.
        assert fake_app_holder['inst'].application_name is None
        assert fake_app_holder['inst'].window_icon is None
        assert fake_qt.get("shown") is True
        assert not lockfile.exists(), "lock must be released when the window closes"
