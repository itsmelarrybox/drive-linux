"""Pure state.json -> badge mapping (design.md §4, change us2-qt-config-window).

No Qt, no I/O: consumes a parsed state.json document and the window's row
paths, returns a per-row badge. The semantic map (design §4):

    pending add     -> "in attesa di applicazione" (neutral)
    pending remove  -> "rimozione in sospeso" (visible, NO status badge)
    unknown/no file -> "?" "sconosciuto" (tolerated boot state)
    idle            -> "✓ allineata"
    uploading       -> "⟳ upload in corso" (only the directory field row)
    waiting         -> "⏳ in attesa"
    error           -> "⚠ errore" (auto-retry, transient)
    degraded        -> "⛔ guasto" (manual intervention)
    missing on disk -> "✗ non trovata su disco"
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Global (whole-daemon) states, per statelog.py contract.
GLOBAL_STATES = ("idle", "waiting", "uploading", "error", "unknown", "degraded")


@dataclass(frozen=True)
class Badge:
    """One row's badge. `kind` is the stable identifier the widget uses; `text`
    and `severity` are what the window shows."""

    kind: str
    text: str
    severity: str  # "ok" | "info" | "busy" | "warn" | "error" | "neutral"


def _badge(kind: str) -> Badge:
    table = {
        "pending_add": Badge("pending_add", "in attesa di applicazione", "neutral"),
        "pending_remove": Badge("pending_remove", "rimozione in sospeso", "neutral"),
        "unknown": Badge("unknown", "? sconosciuto", "neutral"),
        "idle": Badge("idle", "✓ allineata", "ok"),
        "uploading": Badge("uploading", "⟳ upload in corso", "busy"),
        "waiting": Badge("waiting", "⏳ in attesa", "info"),
        "error": Badge("error", "⚠ errore", "warn"),
        "degraded": Badge("degraded", "⛔ guasto", "error"),
        "missing": Badge("missing", "✗ non trovata su disco", "neutral"),
    }
    return table[kind]


def map_badges(state_doc: dict[str, Any] | None, rows: list[Path]) -> dict[Path, Badge]:
    """One badge per window row.

    `state_doc` is a parsed state.json (None = absent/illegible). Rules (design
    §4): the row matching the active `directory` field takes the active state's
    badge; on global `error`/`degraded`, the row in `last_error.directory` takes
    the heavy badge; all other rows show ✓ when the global state is idle; a
    configured path that doesn't exist on disk shows "not found" even in idle.
    """
    badges: dict[Path, Badge] = {}

    for row in rows:
        if not row.exists():
            badges[row] = _badge("missing")
        elif state_doc is None or state_doc.get("state") not in GLOBAL_STATES:
            badges[row] = _badge("unknown")
        else:
            badges[row] = _badge("idle")  # default: silence = green

    if state_doc is None or state_doc.get("state") not in GLOBAL_STATES:
        return badges

    gstate = state_doc["state"]
    directory = state_doc.get("directory")
    last_error = state_doc.get("last_error")

    # Global unknown (boot reconciliation): every row shows "?" (design §4).
    if gstate == "unknown":
        return {row: _badge("unknown") for row in badges}

    # error/degraded carry the failing directory inside last_error (F.4 contract);
    # resolve to a row only if the failing path is among the rows shown.
    fail_dir = None
    if gstate in ("error", "degraded") and isinstance(last_error, dict):
        fail_dir = last_error.get("directory")
    elif gstate in ("error", "degraded") and isinstance(last_error, str):
        fail_dir = directory

    fail_path = next((r for r in rows if str(r) == str(fail_dir)), None)

    for row, badge in badges.items():
        if str(row) == str(directory) and gstate in ("uploading", "waiting"):
            badges[row] = _badge(gstate)
        elif fail_path is not None and row == fail_path:
            badges[row] = _badge(gstate)
    return badges


def map_global_indicator(state_doc: dict[str, Any] | None) -> Badge:
    """Indicator for DaemonStatusWidget; unknown/absent tolerated (design §3)."""
    if state_doc is None or state_doc.get("state") not in GLOBAL_STATES:
        return _badge("unknown")
    return _badge(state_doc["state"])
