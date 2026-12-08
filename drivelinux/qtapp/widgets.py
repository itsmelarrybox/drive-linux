"""Qt widgets — DirectoryListWidget and DaemonStatusWidget (design.md ② ③,
change us2-qt-config-window, tasks 3.1/3.2).

Imports PySide6 — this module lives behind the `[qt]` extras and must NEVER be
imported by the daemon or the core test suite. Theme of system, no custom
stylesheet (design §1); the only chroma of ours is the badge semantic map.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractItemView,
    QGridLayout,
    QHeaderView,
    QLabel,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from drivelinux.qtapp.badges import Badge, map_badges, map_global_indicator

SEVERITY_COLORS = {
    # Design §4: the semantic map is the only chroma of ours.
    "ok": "#2e7d32",      # green
    "busy": "#1565c0",    # blue
    "info": "#6a4fbf",    # purple-ish (waiting)
    "warn": "#ef6c00",    # orange-red (error/retry)
    "error": "#c62828",   # red (degraded, heavy)
    "neutral": "#5f6368", # grey
}


class DirectoryListWidget(QWidget):
    """Three columns (Percorso / Stato / Dettaglio), one row per directory,
    checkbox multi-selection, per-row badge (design §4 semantic map)."""

    COL_PATH, COL_STATE, COL_DETAIL = 0, 1, 2

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.table = QTableWidget(0, 3, self)
        self.table.setHorizontalHeaderLabels(["Percorso", "Stato", "Dettaglio"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        layout.addWidget(self.table)

    # ---------------------------------------------------------------- population

    def populate(
        self,
        rows: list[tuple[Path, Badge, str]],
        checked: set[Path] | None = None,
    ) -> None:
        """rows: (path, badge, remote subtitle). Checked paths (when given) stay
        ticked so a refresh doesn't lose the user's selection."""
        checked = checked or set()
        self.table.setRowCount(len(rows))
        for i, (path, badge, subtitle) in enumerate(rows):
            path_item = QTableWidgetItem(str(path))
            path_item.setFlags(path_item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            path_item.setCheckState(
                Qt.CheckState.Checked if path in checked else Qt.CheckState.Unchecked
            )
            path_item.setData(Qt.ItemDataRole.UserRole, str(path))
            self.table.setItem(i, self.COL_PATH, path_item)

            state_item = QTableWidgetItem(badge.text)
            state_item.setForeground(Qt.GlobalColor.white)
            from PySide6.QtGui import QColor

            state_item.setBackground(QColor(SEVERITY_COLORS.get(badge.severity, "#5f6368")))
            state_item.setData(Qt.ItemDataRole.UserRole, badge.kind)
            self.table.setItem(i, self.COL_STATE, state_item)

            self.table.setItem(i, self.COL_DETAIL, QTableWidgetItem(subtitle))

    def checked_paths(self) -> list[Path]:
        out = []
        for i in range(self.table.rowCount()):
            item = self.table.item(i, self.COL_PATH)
            if item.checkState() == Qt.CheckState.Checked:
                out.append(Path(item.data(Qt.ItemDataRole.UserRole)))
        return out


class DaemonStatusWidget(QWidget):
    """Daemon indicator + last upload + last error, read from state.json
    (design §3). The polling timer belongs to the window assembly (3.4);
    this widget exposes a pure refresh(doc)."""

    def __init__(self, parent: QWidget | None = None):
        super().__init__(parent)
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)

        self.indicator = QLabel("—")
        self.indicator.setObjectName("daemon-indicator")
        grid.addWidget(QLabel("Demone:"), 0, 0)
        grid.addWidget(self.indicator, 0, 1)

        self.last_upload = QLabel("—")
        grid.addWidget(QLabel("Ultimo upload:"), 1, 0)
        grid.addWidget(self.last_upload, 1, 1)

        self.last_error = QLabel("—")
        grid.addWidget(QLabel("Ultimo errore:"), 2, 0)
        grid.addWidget(self.last_error, 2, 1)

    def refresh(self, doc: dict[str, Any] | None) -> None:
        badge = map_global_indicator(doc)
        self.indicator.setText(badge.text)
        from PySide6.QtGui import QColor

        self.indicator.setStyleSheet(f"color: {SEVERITY_COLORS.get(badge.severity, '#5f6368')};")

        if doc and isinstance(doc.get("last_upload"), dict):
            lu = doc["last_upload"]
            parts = [lu.get("directory") or "—"]
            if lu.get("completed_at"):
                parts.append(f"completato {lu['completed_at']}")
            if "duration_s" in lu:
                parts.append(f"{lu['duration_s']}s")
            self.last_upload.setText(" · ".join(parts))
        else:
            self.last_upload.setText("—")

        if doc and doc.get("last_error"):
            self.last_error.setText(str(doc["last_error"]))
        else:
            self.last_error.setText("—")
