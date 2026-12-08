"""Tests — US3 blocco 1: TrayStatusReader aggregation + tooltip (task 1.1),
parity with qtapp.badges semantics (task 1.2), icon color map (task 1.3).

Unit puri, NO QApplication (statuto US2 design §6). Times are injected via
ISO strings (state.json carries ISO-UTC timestamps); no sleeps anywhere.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from drivelinux.qtapp import badges
from drivelinux.trayapp.icon import ICON_COLORS, icon_color
from drivelinux.trayapp.status import (
    KIND_DEGRADED,
    KIND_ERROR,
    KIND_IDLE,
    KIND_UNKNOWN,
    KIND_UPLOADING,
    KIND_WAITING,
    aggregate_kind,
    read_state_document,
    render_view,
)


def _iso(now: datetime | None = None, **delta: int) -> str:
    now = (now or datetime(2026, 12, 7, 14, 32, 0, tzinfo=timezone.utc)) + timedelta(**delta)
    return now.isoformat(timespec="seconds")


def _doc(state: str, **over: object) -> dict:
    doc = {
        "state": state,
        "timestamp": _iso(),
        "directory": None,
        "last_error": None,
        "last_upload": None,
    }
    doc.update(over)
    return doc


class TestAggregateKind:
    """Task 1.1 — aggregation severity: degraded > error > uploading > waiting > idle > unknown."""

    def test_absent_file_maps_unknown(self):
        assert aggregate_kind(None) == KIND_UNKNOWN

    def test_illegible_state_maps_unknown(self):
        assert aggregate_kind({"state": "nonsense"}) == KIND_UNKNOWN
        assert aggregate_kind({}) == KIND_UNKNOWN

    def test_boot_unknown_stays_unknown(self):
        # statelog.set_unknown() writes this at daemon startup: tolerated boot
        # state, NOT an anomaly (statelog docstring, F.3).
        assert aggregate_kind(_doc("unknown")) == KIND_UNKNOWN

    def test_idle(self):
        assert aggregate_kind(_doc("idle")) == KIND_IDLE

    def test_all_states(self):
        for state in ("idle", "waiting", "uploading", "error", "degraded", "unknown"):
            assert aggregate_kind(_doc(state)) == state

    def test_unknown_when_state_field_missing(self):
        assert aggregate_kind({"timestamp": _iso()}) == KIND_UNKNOWN


class TestTooltip:
    """Task 1.1 — one synthetic line, design §4 table."""

    def test_idle_with_last_upload_hhmm_local(self):
        view = render_view(_doc("idle", last_upload={"directory": "/a", "completed_at": _iso()}))
        assert view.tooltip == "Backup attivo — ultimo upload 15:32"

    def test_idle_without_last_upload(self):
        view = render_view(_doc("idle"))
        assert view.tooltip == "Backup attivo"

    def test_uploading_names_directory(self):
        view = render_view(_doc("uploading", directory="/home/lu/docs"))
        assert view.tooltip == "Upload in corso: /home/lu/docs"

    def test_uploading_without_directory(self):
        view = render_view(_doc("uploading"))
        assert view.tooltip == "Upload in corso"

    def test_waiting_keeps_last_upload(self):
        view = render_view(
            _doc("waiting", last_upload={"directory": "/a", "completed_at": _iso()})
        )
        assert view.tooltip == "In attesa (throttle) — ultimo upload 15:32"

    def test_error_truncates_long_message(self):
        msg = "x" * 100
        view = render_view(_doc("error", last_error=msg))
        expected = "Errore: " + "x" * 59 + "… (retry automatico)"
        assert view.tooltip == expected

    def test_error_without_message(self):
        view = render_view(_doc("error"))
        assert view.tooltip == "Errore: errore sconosciuto (retry automatico)"

    def test_degraded_prefix_guasto(self):
        view = render_view(_doc("degraded", last_error="CLI non installato"))
        assert view.tooltip == "Guasto: CLI non installato"

    def test_unknown_tooltip_daemon_unreachable(self):
        assert render_view(None).tooltip == "Demone non raggiungibile"
        assert render_view(_doc("unknown")).tooltip == "Demone non raggiungibile"

    def test_unparsable_completed_at_falls_back_plain(self):
        view = render_view(
            _doc("idle", last_upload={"directory": "/a", "completed_at": "not-a-date"})
        )
        assert view.tooltip == "Backup attivo"


class TestParityWithBadges:
    """Task 1.2 — coherence with the US2 window semantics (design §4 parity).

    The window shows per-row badges; the tray aggregates to ONE icon. Parity
    contract: for a battery of state.json documents, if the window would show
    a heavy badge (degraded/error) on ANY row, the tray kind must be heavy
    too; if any row is uploading/waiting, the tray must not claim plain idle;
    if all rows are green/unknown the tray may be idle/unknown.
    Battery built through the REAL US2 mapper (map_badges), not re-implemented.
    Rows must EXIST on disk (map_badges shows "missing" otherwise, US2 §4).
    """

    @pytest.fixture()
    def rows(self, tmp_path):
        row_a = tmp_path / "A"
        row_b = tmp_path / "B"
        row_a.mkdir()
        row_b.mkdir()
        return [row_a, row_b]

    def _kinds(self, doc, rows):
        return {row: badges.map_badges(doc, rows)[row].kind for row in rows}

    def test_idle_doc_parquet(self, rows):
        doc = _doc("idle")
        kinds = self._kinds(doc, rows)
        assert all(k == "idle" for k in kinds.values())
        assert aggregate_kind(doc) == KIND_IDLE

    def test_uploading_on_directory_row(self, rows):
        doc = _doc("uploading", directory=str(rows[0]))
        kinds = self._kinds(doc, rows)
        assert kinds[rows[0]] == "uploading"
        assert kinds[rows[1]] == "idle"
        assert aggregate_kind(doc) == KIND_UPLOADING

    def test_waiting_on_directory_row(self, rows):
        doc = _doc("waiting", directory=str(rows[1]))
        kinds = self._kinds(doc, rows)
        assert kinds[rows[1]] == "waiting"
        assert aggregate_kind(doc) == KIND_WAITING

    def test_error_last_error_on_row(self, rows):
        # last_error as plain string: the failing directory is the active one.
        doc = _doc("error", directory=str(rows[0]), last_error="exit=1 boom")
        kinds = self._kinds(doc, rows)
        assert kinds[rows[0]] == "error"
        assert kinds[rows[1]] == "idle"
        assert aggregate_kind(doc) == KIND_ERROR

    def test_degraded_last_error_on_row(self, rows):
        doc = _doc("degraded", directory=str(rows[1]), last_error="auth")
        kinds = self._kinds(doc, rows)
        assert kinds[rows[1]] == "degraded"
        assert aggregate_kind(doc) == KIND_DEGRADED

    def test_unknown_boot_all_rows_unknown(self, rows):
        doc = _doc("unknown")
        kinds = self._kinds(doc, rows)
        assert all(k == "unknown" for k in kinds.values())
        assert aggregate_kind(doc) == KIND_UNKNOWN

    @pytest.mark.parametrize(
        "state", ["idle", "waiting", "uploading", "error", "degraded", "unknown"]
    )
    def test_aggregate_never_lighter_than_heaviest_row(self, state, rows):
        """Full battery: the tray kind severity is never below the heaviest
        per-row badge the window would show for the same document."""
        for directory in (None, str(rows[0]), str(rows[1])):
            for last_error in (None, "boom"):
                doc = _doc(state, directory=directory, last_error=last_error)
                row_kinds = {
                    row.kind for row in badges.map_badges(doc, rows).values()
                }
                tray = aggregate_kind(doc)
                rank = lambda k: {  # noqa: E731
                    "unknown": 0, "idle": 1, "missing": 0, "pending_add": 0,
                    "pending_remove": 0, "waiting": 2, "uploading": 3,
                    "error": 4, "degraded": 5,
                }[k]
                heaviest = max(rank(k) for k in row_kinds)
                # unknown global: tray unknown is CORRECT even if rows show
                # unknown; degraded/error always propagate to the tray.
                assert rank(tray) >= heaviest or tray == KIND_UNKNOWN

    def test_global_indicator_matches_aggregate_kind(self):
        """map_global_indicator (US2) and aggregate_kind answer the same
        question at whole-daemon level: the tray must agree with it for the
        six global states."""
        for state in ("idle", "waiting", "uploading", "error", "degraded", "unknown"):
            doc = _doc(state)
            assert badges.map_global_indicator(doc).kind == aggregate_kind(doc)

    def test_global_indicator_matches_aggregate_kind(self):
        """map_global_indicator (US2) and aggregate_kind answer the same
        question at whole-daemon level: the tray must agree with it for the
        six global states."""
        for state in ("idle", "waiting", "uploading", "error", "degraded", "unknown"):
            doc = _doc(state)
            assert badges.map_global_indicator(doc).kind == aggregate_kind(doc)


class TestIconColors:
    """Task 1.3 — logical icon semaphores (pure; QPixmap in block-3 smoke)."""

    def test_five_semantics_plus_unknown(self):
        assert set(ICON_COLORS) == {
            KIND_IDLE, KIND_UPLOADING, KIND_WAITING, KIND_ERROR, KIND_DEGRADED, KIND_UNKNOWN,
        }

    def test_colors_distinct(self):
        assert len(set(ICON_COLORS.values())) == len(ICON_COLORS)

    def test_unknown_gray_is_light(self):
        # Dark-theme readability (risk §7): gray component dominant, bright.
        r, g, b = icon_color(KIND_UNKNOWN)
        assert r == g == b and r >= 150

    def test_unknown_fallback_for_foreign_kind(self):
        assert icon_color("whatever") == ICON_COLORS[KIND_UNKNOWN]


class TestReadStateDocument:
    """Task 1.1 — file reading leg of the poller."""

    def test_reads_valid_json(self, tmp_path):
        import json

        p = tmp_path / "state.json"
        p.write_text(json.dumps(_doc("idle")), encoding="utf-8")
        assert read_state_document(p)["state"] == "idle"

    def test_missing_file_none(self, tmp_path):
        assert read_state_document(tmp_path / "nope.json") is None

    def test_garbage_file_none(self, tmp_path):
        p = tmp_path / "state.json"
        p.write_text("{torn", encoding="utf-8")
        assert read_state_document(p) is None

    def test_non_dict_json_none(self, tmp_path):
        p = tmp_path / "state.json"
        p.write_text("[1,2]", encoding="utf-8")
        assert read_state_document(p) is None
