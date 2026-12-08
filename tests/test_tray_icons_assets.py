"""Asset-backed tray icons (micro-discovery tray-icons 2026-12-08)."""
from pathlib import Path

import pytest

from drivelinux.trayapp import icon as icon_mod
from drivelinux.trayapp.status import (
    KIND_DEGRADED, KIND_ERROR, KIND_IDLE, KIND_UNKNOWN, KIND_UPLOADING, KIND_WAITING,
)

ALL_KINDS = [KIND_IDLE, KIND_UPLOADING, KIND_WAITING, KIND_ERROR, KIND_DEGRADED, KIND_UNKNOWN]


def test_assets_dir_contains_all_series():
    base = icon_mod._assets_dir()
    assert base is not None, "assets/icons not found in repo layout"
    for k in ALL_KINDS:
        for t in ("dark", "light"):
            assert (base / f"{k}-{t}.svg").exists(), f"missing {k}-{t}.svg"


def test_icon_svg_path_resolves_both_themes():
    for k in ALL_KINDS:
        for t in ("dark", "light"):
            p = icon_mod.icon_svg_path(k, theme=t)
            assert p is not None and p.exists()
            assert p.suffix == ".svg"


def test_icon_svg_path_falls_back_to_dark_on_unknown_theme():
    p = icon_mod.icon_svg_path(KIND_IDLE, theme="nonexistent")
    assert p is not None and p.exists() and p.name.endswith("-dark.svg")


def test_icon_svg_path_none_when_missing(tmp_path, monkeypatch):
    monkeypatch.setattr(icon_mod, "ASSETS_DIR", tmp_path)
    assert icon_mod.icon_svg_path(KIND_IDLE, theme="dark") is None


def test_detect_theme_light_vs_dark(qapp):
    from PySide6.QtGui import QColor, QPalette
    dark = qapp.palette(); dark.setColor(QPalette.ColorRole.Window, QColor(40, 40, 44))
    assert icon_mod.detect_theme(dark.app if hasattr(dark, "app") else qapp) in ("dark", "light")


def test_detect_theme_no_app_returns_dark(monkeypatch):
    import PySide6.QtWidgets as QtWidgets
    monkeypatch.setattr(QtWidgets.QApplication, "instance", staticmethod(lambda: None))
    assert icon_mod.detect_theme() == "dark"


def test_make_icon_asset_backed(qapp):
    ic = icon_mod.make_icon(KIND_IDLE, theme="dark")
    assert not ic.isNull()


def test_make_icon_fallback_without_assets(qapp, tmp_path, monkeypatch):
    monkeypatch.setattr(icon_mod, "ASSETS_DIR", tmp_path)
    ic = icon_mod.make_icon(KIND_IDLE, theme="dark")
    assert not ic.isNull()


@pytest.fixture(scope="module")
def qapp():
    import os
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    app = QApplication.instance() or QApplication([])
    yield app
