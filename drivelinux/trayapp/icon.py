"""Componente ② icons — color mapping for the tray icon (design §2 ②, §4).

Pure, testable WITHOUT QApplication: resolve_icon_kind / icon_color return the
logical semaphores (kind -> RGB). QPixmap/QIcon construction happens in
TrayIcon (block 3) where a QApplication exists; here we keep only the pure
semantic map so CI can test it (statuto US2: unit test senza QApplication).
"""

from __future__ import annotations

from pathlib import Path

from drivelinux.trayapp.status import (
    KIND_DEGRADED,
    KIND_ERROR,
    KIND_IDLE,
    KIND_UNKNOWN,
    KIND_UPLOADING,
    KIND_WAITING,
)

# design §4 table: kind -> solid-fill RGB (generated QIcon, no assets).
# Gray for unknown is LIGHT so it stays readable on dark themes (risk §7).
ICON_COLORS: dict[str, tuple[int, int, int]] = {
    KIND_IDLE: (39, 174, 42),       # ✓ green
    KIND_UPLOADING: (41, 128, 222),  # ⟳ blue
    KIND_WAITING: (142, 68, 173),   # ⏳ purple
    KIND_ERROR: (231, 76, 60),      # ⚠ red
    KIND_DEGRADED: (230, 126, 34),  # ⛔ orange
    KIND_UNKNOWN: (170, 170, 170),  # ? light gray
}


def icon_color(kind: str) -> tuple[int, int, int]:
    """Solid RGB for one tray icon kind; unknown for anything unexpected."""
    return ICON_COLORS.get(kind, ICON_COLORS[KIND_UNKNOWN])


def make_icon(kind: str):
    """Build a solid-color QIcon for one tray icon kind.

    Requires an active QApplication (offscreen counts); the pixmap is a flat
    square filled with the semantic color (design §2 ②: generated QIcon, no
    asset files). Falls back to the unknown color for unexpected kinds."""

    from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

    rgb = icon_color(kind)
    size = 32
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(rgb[0], rgb[1], rgb[2]))
    painter = QPainter(pixmap)
    painter.end()
    return QIcon(pixmap)


class TrayIcon:
    """Componente ② TrayIcon — QSystemTrayIcon wrapper (design §2 ②, §4).

    Owns the icon/tooltip/menu presentation; state comes in via refresh(view)
    from the polling loop (__main__, block 3). Callbacks (on_open/on_quit) are
    injected so the Qt-free unit tests can drive the menu hooks; clicking the
    icon left = "Apri configurazione" (design §2 ②, confirmed 2026-12-07)."""

    def __init__(
        self,
        state_path=None,
        on_open=None,
        on_quit=None,
        open_action=None,
        quit_action=None,
    ):
        from PySide6.QtGui import QAction
        from PySide6.QtWidgets import QMenu, QSystemTrayIcon

        from drivelinux.trayapp.status import TrayView

        self._status_cls = QSystemTrayIcon
        self.state_path = state_path
        self.on_open = on_open
        self.on_quit = on_quit
        self.open_action = open_action or self._default_open_action
        self.quit_action = quit_action or self._default_quit_action
        self.view = TrayView(kind="unknown", tooltip="starting")

        self.tray = QSystemTrayIcon()
        self.tray.setIcon(make_icon(self.view.kind))  # default before first poll (discovery tray-icons, D4)
        self.tray.setToolTip(self.view.tooltip)
        self.menu = QMenu()
        self.act_open = QAction("Apri configurazione", self.menu)
        self.act_open.triggered.connect(self._trigger_open)
        self.act_quit = QAction("Esci dal tray", self.menu)
        self.act_quit.triggered.connect(self._trigger_quit)
        self.menu.addAction(self.act_open)
        self.menu.addAction(self.act_quit)
        self.tray.setContextMenu(self.menu)
        self.tray.activated.connect(self._on_activated)

    # default hooks delegate to the injected callbacks (None-safe for tests)
    def _default_open_action(self):
        if self.on_open is not None:
            self.on_open()

    def _default_quit_action(self):
        if self.on_quit is not None:
            self.on_quit()

    def _trigger_open(self):
        self.open_action()

    def _trigger_quit(self):
        self.quit_action()

    def _on_activated(self, reason):
        # Left click = open the config window (design §2 ②); on some DEs the
        # event may be captured by the shell — the menu entry is the fallback.
        from PySide6.QtWidgets import QSystemTrayIcon

        if reason == QSystemTrayIcon.ActivationReason.Trigger:
            self.open_action()

    def show(self):
        self.tray.show()

    def hide(self):
        self.tray.hide()

    def refresh(self, view) -> bool:
        """Apply a new TrayView: swap the QIcon if the kind changed, always
        update the tooltip. Returns True if the icon changed."""
        changed = view.kind != self.view.kind
        self.view = view
        if changed:
            self.tray.setIcon(make_icon(view.kind))
        self.tray.setToolTip(view.tooltip)
        return changed

    def refresh_now(self):
        """Immediate synchronous poll of state.json -> refresh (used at startup
        and by the offscreen smoke; the polling loop itself lives in __main__)."""
        from drivelinux.trayapp.status import read_state_document, render_view

        doc = read_state_document(self.state_path) if self.state_path is not None else None
        return self.refresh(render_view(doc))

    def pixmap(self, w, h):
        """Current icon pixmap (smoke screenshot helper)."""
        return self.tray.icon().pixmap(w, h)


# ---------------------------------------------------------------------------
# Asset-backed icons (micro-discovery tray-icons 2026-12-08, decisions D1-D4):
# variant B — transparent background + colored glyph, one SVG per (state, theme).
# The QSS color semantics map above stays authoritative for *which* state is
# shown; the SVG files carry the visual identity. Theme selection is runtime
# heuristic on the application palette (fallback: dark), overridden by the
# explicit `theme` argument for tests.
# ---------------------------------------------------------------------------

ASSETS_DIR: Path | None = None  # resolved lazily; None disables asset icons


def _assets_dir() -> Path | None:
    """Locate assets/icons (repo layout or installed package data)."""
    global ASSETS_DIR
    if ASSETS_DIR is not None:
        return ASSETS_DIR
    candidates = [
        Path(__file__).resolve().parents[2] / "assets" / "icons",  # repo checkout
        Path(__file__).resolve().parents[1] / "assets" / "icons",  # wheelside
    ]
    for cand in candidates:
        if cand.is_dir():
            ASSETS_DIR = cand
            return ASSETS_DIR
    return None


def detect_theme(app=None) -> str:
    """Runtime theme heuristic: light or dark panel. Falls back to dark."""
    try:
        from PySide6.QtGui import QPalette
        import PySide6.QtWidgets as QtWidgets

        app = app or QtWidgets.QApplication.instance()
        if app is None:
            return "dark"
        lum = app.palette().color(QPalette.ColorRole.Window).lightness()
        return "light" if lum >= 128 else "dark"
    except Exception:
        return "dark"


def icon_svg_path(kind: str, theme: str | None = None) -> Path | None:
    """Path of the SVG asset for (kind, theme); None if assets not found."""
    base = _assets_dir()
    if base is None:
        return None
    t = theme or detect_theme()
    path = base / f"{kind}-{t}.svg"
    return path if path.exists() else base / f"{kind}-dark.svg" if (base / f"{kind}-dark.svg").exists() else None


def make_icon(kind: str, theme: str | None = None):
    """Build the tray QIcon for a state.

    Asset-backed (SVG per state+theme) when assets are available; falls back
    to the legacy generated solid square if not. Requires a QApplication.
    """
    from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap

    path = icon_svg_path(kind, theme)
    if path is not None:
        return QIcon(str(path))
    # legacy fallback (asset-less environments)
    rgb = icon_color(kind)
    size = 32
    pixmap = QPixmap(size, size)
    pixmap.fill(QColor(rgb[0], rgb[1], rgb[2]))
    painter = QPainter(pixmap)
    painter.end()
    return QIcon(pixmap)
