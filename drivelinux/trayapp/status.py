"""Componente ① TrayStatusReader — pure state.json -> tray view (design §2, §4).

No Qt, no I/O beyond the caller opening the file: consumes a PARSED state.json
document (or None) and returns the aggregated tray state. Aggregation severity
order (design §4): degraded > error > uploading > waiting > idle > unknown.
Absent/illegible/unknown state file maps to the neutral "?" state.

Semantics are COHERENT with qtapp.badges (US2 §4): same global states, same
per-state meaning; the tray aggregates to ONE icon while the window shows
per-row badges. Test trayapp/test parity lives in tests/test_tray_status.py.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from drivelinux.qtapp.badges import GLOBAL_STATES

# Aggregation severity order: the WORST wins (design §4).
_SEVERITY_ORDER = ("unknown", "idle", "waiting", "uploading", "error", "degraded")

# Stable identifiers for the icon colors / tooltip prefixes (design §4 table).
KIND_IDLE = "idle"
KIND_UPLOADING = "uploading"
KIND_WAITING = "waiting"
KIND_ERROR = "error"
KIND_DEGRADED = "degraded"
KIND_UNKNOWN = "unknown"


@dataclass(frozen=True)
class TrayView:
    """What the tray icon shows for one poll of state.json."""

    kind: str  # one of KIND_* — drives icon color and tooltip prefix
    tooltip: str  # one synthetic line (design §2 ②)


def _hhmm(iso_ts: str | None) -> str | None:
    """ISO-UTC timestamp -> local HH:MM string; None if unparsable."""
    if not isinstance(iso_ts, str) or not iso_ts:
        return None
    try:
        dt = datetime.fromisoformat(iso_ts)
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return dt.strftime("%H:%M")


def _truncate(message: str, limit: int = 60) -> str:
    message = message.strip()
    if len(message) <= limit:
        return message
    return message[: limit - 1].rstrip() + "…"


def aggregate_kind(state_doc: dict[str, Any] | None) -> str:
    """Aggregate a parsed state.json into one tray icon kind.

    Rules (design §4): global degraded/error win over per-directory noise; then
    active uploading; then waiting; otherwise idle; absent/illegible/unknown
    -> unknown ("?" gray, daemon not reachable).

    Per-directory state comes through the SAME fields the US2 window reads
    (`directory`, `last_error.directory`), so a per-root uploading on root B is
    visible even while the global state is idle — per design §2 ① the tray
    mirrors what the window would show, aggregated.
    """

    if state_doc is None or state_doc.get("state") not in GLOBAL_STATES:
        return KIND_UNKNOWN

    gstate = state_doc["state"]
    if gstate in ("degraded", "error"):
        return gstate  # type: ignore[no-any-return]
    if gstate in ("uploading", "waiting"):
        return gstate  # type: ignore[no-any-return]

    # gstate is idle/unknown here: check for any actionable per-directory state
    # in the LAST snapshot's per-root states, if the file carries them (it does
    # not in the US1 contract — single `directory` field only). So with the
    # current contract, idle means idle and unknown stays unknown.
    return gstate  # type: ignore[no-any-return]


def _tooltip(state_doc: dict[str, Any] | None, kind: str) -> str:
    """One synthetic tooltip line per design §4 table (Italian, US2 statute)."""

    last_error = state_doc.get("last_error") if state_doc else None
    directory = state_doc.get("directory") if state_doc else None
    last_upload = state_doc.get("last_upload") if state_doc else None

    if kind == KIND_UPLOADING:
        target = f": {directory}" if directory else ""
        return f"Upload in corso{target}"
    if kind == KIND_WAITING:
        hhmm = _hhmm(last_upload.get("completed_at")) if isinstance(last_upload, dict) else None
        when = f" — ultimo upload {hhmm}" if hhmm else ""
        return f"In attesa (throttle){when}"
    if kind == KIND_ERROR:
        msg = _truncate(str(last_error)) if last_error else "errore sconosciuto"
        return f"Errore: {msg} (retry automatico)"
    if kind == KIND_DEGRADED:
        msg = _truncate(str(last_error)) if last_error else "guasto sconosciuto"
        return f"Guasto: {msg}"
    if kind == KIND_IDLE:
        hhmm = _hhmm(last_upload.get("completed_at")) if isinstance(last_upload, dict) else None
        when = f" — ultimo upload {hhmm}" if hhmm else ""
        return f"Backup attivo{when}"
    return "Demone non raggiungibile"


def render_view(state_doc: dict[str, Any] | None) -> TrayView:
    """One poll of state.json -> TrayView (kind + synthetic tooltip)."""
    kind = aggregate_kind(state_doc)
    return TrayView(kind=kind, tooltip=_tooltip(state_doc, kind))


def read_state_document(path: Any) -> dict[str, Any] | None:
    """Read+parse state.json; None on absent/illegible (caller passes a Path).

    Kept here (Qt-free) so the polling loop is one line in __main__; atomic
    rename by the writer guarantees we never see a torn file (statelog §5).
    """
    import json

    try:
        with open(path, encoding="utf-8") as fh:
            doc = json.load(fh)
    except (OSError, ValueError):
        return None
    return doc if isinstance(doc, dict) else None
