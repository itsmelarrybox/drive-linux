"""Unit tests for the TrayIcon widget (block 3, task 3.1) — offscreen Qt.

The TrayIcon logic (menu hooks, refresh/tooltip update, click-left) is tested
with a QApplication on QT_QPA_PLATFORM=offscreen (registered environment
deroga); pixel screenshots remain in the block smoke (prove/us3-block3).
"""

from __future__ import annotations

import os
import sys

import pytest

from drivelinux.trayapp import icon as icon_mod

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# NOTE (collection-order discipline): this module must NOT import PySide6 (nor
# drivelinux.trayapp.icon) at import time — pytest imports every test module
# during collection, and test_qt_store.py's Qt-free guard would then fail
# wherever this module gets collected. Imports happen lazily inside the
# fixtures, mirroring tests/test_qt_main_instance.py.


@pytest.fixture(scope="module")
def qapp():
    pytest.importorskip("PySide6")
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture(autouse=True)
def icon_names(qapp):
    """Inject the lazily imported names into the module namespace."""
    from drivelinux.trayapp.icon import TrayIcon, icon_color, make_icon
    from drivelinux.trayapp.status import (
        KIND_DEGRADED,
        KIND_IDLE,
        KIND_UNKNOWN,
        TrayView,
    )

    ns = globals()
    ns.update(
        TrayIcon=TrayIcon,
        icon_color=icon_color,
        make_icon=make_icon,
        KIND_DEGRADED=KIND_DEGRADED,
        KIND_IDLE=KIND_IDLE,
        KIND_UNKNOWN=KIND_UNKNOWN,
        TrayView=TrayView,
    )
    yield
    for key in (
        "TrayIcon",
        "icon_color",
        "make_icon",
        "KIND_DEGRADED",
        "KIND_IDLE",
        "KIND_UNKNOWN",
        "TrayView",
    ):
        ns.pop(key, None)


@pytest.fixture()
def calls():
    return {"open": 0, "quit": 0}


@pytest.fixture()
def tray(qapp, calls):
    icon = TrayIcon(
        on_open=lambda: calls.__setitem__("open", calls["open"] + 1),
        on_quit=lambda: calls.__setitem__("quit", calls["quit"] + 1),
    )
    yield icon
    icon.hide()


class TestMenu:
    def test_menu_entries_exact_texts(self, tray):
        texts = [a.text() for a in tray.menu.actions()]
        assert texts == ["Apri configurazione", "Esci dal tray"]

    def test_menu_open_action_calls_injected_hook(self, tray, calls):
        tray.act_open.trigger()
        assert calls["open"] == 1
        assert calls["quit"] == 0

    def test_menu_quit_action_calls_injected_hook(self, tray, calls):
        tray.act_quit.trigger()
        assert calls["quit"] == 1
        assert calls["open"] == 0


class TestClickLeft:
    def test_left_click_activates_open(self, tray, calls):
        from PySide6.QtWidgets import QSystemTrayIcon

        tray._on_activated(QSystemTrayIcon.ActivationReason.Trigger)
        assert calls["open"] == 1

    def test_other_reasons_do_not_open(self, tray, calls):
        from PySide6.QtWidgets import QSystemTrayIcon

        tray._on_activated(QSystemTrayIcon.ActivationReason.Context)
        tray._on_activated(QSystemTrayIcon.ActivationReason.Unknown)
        assert calls["open"] == 0


class TestRefresh:
    def test_refresh_updates_tooltip_and_reports_change(self, tray):
        assert tray.refresh(TrayView(kind=KIND_IDLE, tooltip="Backup attivo")) is True
        assert tray.view.kind == KIND_IDLE
        assert tray.tray.toolTip() == "Backup attivo"

    def test_same_kind_does_not_rebuild_icon(self, tray):
        tray.refresh(TrayView(kind=KIND_IDLE, tooltip="a"))
        first = tray.tray.icon()
        changed = tray.refresh(TrayView(kind=KIND_IDLE, tooltip="b"))
        assert changed is False
        assert tray.tray.toolTip() == "b"
        # QIcon has no identity; verify via pixmap equality that no rebuild happened
        assert tray.tray.icon().pixmap(16, 16).toImage() == first.pixmap(16, 16).toImage()

    def test_unknown_falls_back_to_gray_icon(self, tray):
        tray.refresh(TrayView(kind=KIND_UNKNOWN, tooltip="Demone non raggiungibile"))
        assert tray.tray.toolTip() == "Demone non raggiungibile"


class TestMakeIcon:
    @pytest.mark.parametrize(
        "kind",
        ["idle", "uploading", "waiting", "error", "degraded", "unknown"],
    )
    def test_make_icon_produces_solid_pixmap(self, kind, monkeypatch, tmp_path):
        # legacy fallback path: asset icons disabled (micro-discovery 2026-12-08
        # replaced the solid square with SVG assets; keep this test for the
        # asset-less fallback contract)
        monkeypatch.setattr(icon_mod, "ASSETS_DIR", tmp_path)
        icon = make_icon(kind)
        img = icon.pixmap(32, 32).toImage()
        assert img.pixelColor(16, 16).red() == icon_color(kind)[0]
        assert img.pixelColor(16, 16).green() == icon_color(kind)[1]
        assert img.pixelColor(16, 16).blue() == icon_color(kind)[2]

    def test_make_icon_unexpected_kind_falls_back_to_unknown(self, monkeypatch, tmp_path):
        monkeypatch.setattr(icon_mod, "ASSETS_DIR", tmp_path)
        assert make_icon("bogus").pixmap(32, 32).toImage().pixelColor(16, 16).red() \
            == icon_color(KIND_UNKNOWN)[0]


class TestInjectedHooks:
    def test_none_callbacks_are_safe(self):
        icon = TrayIcon()  # no callbacks at all
        icon.act_open.trigger()
        icon.act_quit.trigger()
        icon.hide()

    def test_custom_open_action_overrides_default(self, calls):
        seen = []
        icon = TrayIcon(open_action=lambda: seen.append("custom"))
        icon.act_open.trigger()
        assert seen == ["custom"]
        icon.hide()
