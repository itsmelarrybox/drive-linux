"""ConfigWindow assembly (design.md ②, change us2-qt-config-window, tasks 3.3/3.4).

Wires store + badges + controller into the mockup layout: directory list,
daemon status, add/remove/cancel buttons, "Applica e riavvia" enabled iff
pending changes exist. No confirmation dialog (design §5).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import (
    QCheckBox,
    QFileDialog,
    QLabel,
    QHBoxLayout,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QStatusBar,
    QVBoxLayout,
    QWidget,
)

from drivelinux.qtapp.autostart import bind_toggle
from drivelinux.qtapp.badges import Badge, _badge, map_badges
from drivelinux.qtapp.controller import ApplicationController
from drivelinux.qtapp.store import AddRejected, ConfigStore, QtConfigError, read_stored_config
from drivelinux.qtapp.widgets import DaemonStatusWidget, DirectoryListWidget

STATE_FILE = Path.home() / ".local" / "state" / "drive-linux" / "state.json"
POLL_INTERVAL_MS = 5000


class ConfigWindow(QMainWindow):
    def __init__(
        self,
        config_path: Path,
        home: Path | None = None,
        controller: ApplicationController | None = None,
        poll_ms: int = POLL_INTERVAL_MS,
    ):
        super().__init__()
        self.setWindowTitle("drive-linux — Directory protette")
        self._config_path = Path(config_path)
        self._home = Path(home) if home else Path.home()
        self._store: ConfigStore | None = None
        self._apply_running = False
        self._controller = controller  # None => rebuilt per Apply (always current store)

        central = QWidget(self)
        outer = QVBoxLayout(central)

        self.dirlist = DirectoryListWidget(central)
        outer.addWidget(self.dirlist)

        buttons = QHBoxLayout()
        self.btn_add = QPushButton("Aggiungi directory…")
        self.btn_remove = QPushButton("Rimuovi selezionate")
        self.btn_cancel = QPushButton("Annulla modifiche")
        for b in (self.btn_add, self.btn_remove, self.btn_cancel):
            buttons.addWidget(b)
        outer.addLayout(buttons)

        # "Avvio" section (mockup TS1 2026-12-08): checkbox applies instantly,
        # caption carries the CLI prerequisite link (spec qt-config).
        self.chk_autostart = QCheckBox("Avvia drive-linux al login")
        self.lbl_autostart = QLabel(
            'L\'applicazione si avvia ridotta nel vassoio di sistema. '
            'Serve la <a href="https://proton.me/download/drive/cli">CLI di Proton Drive installata</a>.'
        )
        from PySide6.QtCore import Qt

        self.lbl_autostart.setTextFormat(Qt.TextFormat.RichText)
        self.lbl_autostart.setWordWrap(True)
        self.lbl_autostart.setOpenExternalLinks(True)
        outer.addWidget(self.chk_autostart)
        outer.addWidget(self.lbl_autostart)

        self.status_panel = DaemonStatusWidget(central)
        outer.addWidget(self.status_panel)

        self.btn_apply = QPushButton("Applica e riavvia")
        outer.addWidget(self.btn_apply)
        self.setStatusBar(QStatusBar())
        self.setCentralWidget(central)

        self.btn_add.clicked.connect(self._on_add)
        self.btn_remove.clicked.connect(self._on_remove)
        self.btn_cancel.clicked.connect(self._on_cancel)
        self.btn_apply.clicked.connect(self._on_apply)

        # Poll state.json only while the window is visible (design §2).
        self._timer = QTimer(self)
        self._timer.setInterval(poll_ms)
        self._timer.timeout.connect(self._refresh_status)

        self.reload()
        bind_toggle(self.chk_autostart)  # task 3.3: coherent initial state + instant apply

    # ---------------------------------------------------------------- lifecycle

    def showEvent(self, event) -> None:  # noqa: N802 (Qt naming)
        self._timer.start()
        super().showEvent(event)

    def hideEvent(self, event) -> None:  # noqa: N802
        self._timer.stop()
        super().hideEvent(event)

    # ---------------------------------------------------------------- store sync

    def reload(self) -> None:
        """(Re)read config from disk and rebuild the clean list (open + post-Apply)."""
        try:
            self._store = ConfigStore(read_stored_config(self._config_path), home=self._home)
            self._load_error = None
        except QtConfigError as exc:
            self._store = None
            self._load_error = str(exc)
        self.rebuild(checks=False)

    # ---------------------------------------------------------------- rendering

    def rebuild(self, checks: bool = True) -> None:
        """Rebuild the row list: disk normalized set + pending markers (design §4).
        `checks=False` loses selection (used at open/Apply); `True` preserves it."""
        store = self._store
        rows: list[tuple[Path, Badge, str]] = []
        if store is None:
            # Unreadable config: window stays usable with an explanatory list.
            rows = []
            self.btn_apply.setEnabled(False)
            self.dirlist.populate(rows)
            self.statusBar().showMessage(f"Config illeggibile: {self._load_error}")
            return

        checked = set(self.dirlist.checked_paths()) if checks else set()

        state_doc = self._read_state()

        # Rows come from three disjoint buckets (design §4): disk entries not
        # pending-removed get state badges; pending removals stay visible with
        # the "rimozione in sospeso" marker; pending additions get their own
        # badge. resulting_directories() is NOT used for rendering to avoid
        # double counting (it merges adds into the set).
        disk_rows = [d for d in store.stored.directories]
        row_badges = map_badges(state_doc, disk_rows)

        for d in disk_rows:
            if d in store.pending_removes:
                rows.append((d, _badge("pending_remove"), "rimozione in sospeso"))
            else:
                sub = store.remote_subtitle(d) or ""
                rows.append((d, row_badges[d], sub))
        for a in store.pending_adds:
            rows.append((a, _badge("pending_add"), "in attesa di applicazione"))

        self.dirlist.populate(rows, checked=checked)
        self.btn_apply.setEnabled(store.dirty and not self._apply_running)
        self.statusBar().showMessage(f"Config illeggibile: {self._load_error}" if self._load_error else "")

    def _read_state(self) -> dict[str, Any] | None:
        import json

        try:
            return json.loads(STATE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return None

    def _refresh_status(self) -> None:
        self.status_panel.refresh(self._read_state())

    # ---------------------------------------------------------------- actions

    def _on_add(self) -> None:
        if self._store is None:
            QMessageBox.warning(self, "drive-linux", f"Config illeggibile: {self._load_error}")
            return
        start = str(self._home)
        chosen = QFileDialog.getExistingDirectory(self, "Aggiungi directory protetta", start)
        if not chosen:
            return
        result = self._store.add_directory(chosen)
        if isinstance(result, AddRejected):
            if result.reason == "out_of_home":
                QMessageBox.warning(self, "Directory fuori dalla home",
                                    "La cartella è fuori dalla home: il mapping remoto non sarebbe espresso correttamente.")
            else:
                QMessageBox.warning(self, "Directory già presente",
                                    "La cartella è già configurata (o è dentro una cartella già configurata).")
            return
        self.rebuild()

    def _on_remove(self) -> None:
        if self._store is None:
            return
        paths = self.dirlist.checked_paths()
        if not paths:
            return
        self._store.mark_removed(paths)
        self.rebuild()

    def _on_cancel(self) -> None:
        if self._store is None:
            return
        self._store.cancel_pending()
        self.rebuild()

    # ---------------------------------------------------------------- apply

    def _on_apply(self) -> None:
        if self._store is None or self._apply_running:
            return
        self._apply_running = True
        self.rebuild()  # disables the button

        # Controller rebuilt per Apply: it must ALWAYS write the CURRENT store.
        # A controller cached across reloads would hold a stale store and
        # resurrect old pendings onto disk (bug found in E2E, 2026-12-07:
        # removal applied at 17:07 was discarded in favor of 16:45 pendings).
        self._controller = ApplicationController(self._store, self._config_path)
        self._controller.on_status = lambda text: self.statusBar().showMessage(text)
        outcome = self._controller.apply()

        self._apply_running = False
        if outcome.ok:
            self.reload()  # clean rebuild from disk: pendings gone
            self.statusBar().showMessage(f"Applicato alle {__import__('datetime').datetime.now().strftime('%H:%M')}")
        else:
            self.rebuild()  # keep pendents visible; error in status bar
            self.statusBar().showMessage(outcome.message, 10000)
            QMessageBox.critical(self, "Applica e riavvia", outcome.message)
        self.status_panel.refresh(self._read_state())
