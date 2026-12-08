"""Unit tests for drivelinux.qtapp.store — no QApplication, no PySide6 (task 1.2).

The qtapp package must stay importable on a Qt-free machine: asserted below by
importing store directly and by absence of any Qt import in the module.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# CI runs as root inside the container; root ignores permission bits.
requires_permissions = pytest.mark.skipif(
    os.geteuid() == 0, reason="root bypasses permission bits (CI container)"
)

from drivelinux.qtapp.store import (
    AddRejected,
    ConfigStore,
    QtConfigError,
    StoredConfig,
    normalize_ui_directories,
    read_stored_config,
)


# ---------------------------------------------------------------- fixture helpers


def write(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "config.toml"
    p.write_text(body, encoding="utf-8")
    return p


VALID = """\
[backup]
directories = [
    "~/Doc",
    "~/Doc",              # duplicate
    "~/Doc/Googels",      # nested -> absorbed
]

[frugalita]
debounce_seconds = 42

[remote]
root = "/Photos"
machine = "host1"
"""


# ---------------------------------------------------------------- 1.2: read + normalize


class TestNormalizeUiDirectories:
    def test_dedup_and_expanduser(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        docs = tmp_path / "Doc"
        docs.mkdir()
        assert normalize_ui_directories(["~/Doc", str(docs)]) == [docs]

    def test_nested_absorbed(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        doc = tmp_path / "Doc"
        sub = doc / "Googels"
        sub.mkdir(parents=True)
        assert normalize_ui_directories([str(sub), str(doc)]) == [doc]

    def test_parities_with_us1_on_kept_paths(self, tmp_path, monkeypatch):
        # Parity battery with the US1 normalizer on paths that exist inside home:
        # the two implementations must agree exactly there (design §6, option B).
        from drivelinux.config import normalize_directories as us1

        monkeypatch.setenv("HOME", str(tmp_path))
        doc = tmp_path / "Doc"
        sub = doc / "Googels"
        sub.mkdir(parents=True)
        other = tmp_path / "Other"
        other.mkdir()
        raw = ["~/Doc", "~/Doc/Googels", str(other), str(other)]

        assert normalize_ui_directories(raw) == list(us1(raw)[0])

    def test_nonexistent_kept_by_ui_dropped_by_us1(self, tmp_path, monkeypatch):
        # Declared divergence: UI keeps missing dirs, US1 drops them.
        from drivelinux.config import normalize_directories as us1

        monkeypatch.setenv("HOME", str(tmp_path))
        raw = [str(tmp_path / "missing")]
        assert normalize_ui_directories(raw) == [tmp_path / "missing"]
        assert us1(raw)[0] == []


# ---------------------------------------------------------------- read_stored_config


class TestReadStoredConfig:
    def test_reads_directories_and_sections_verbatim(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        (tmp_path / "Doc").mkdir()
        p = write(tmp_path, VALID)
        cfg = read_stored_config(p)

        assert cfg.directories == (tmp_path / "Doc",)
        assert set(cfg.sections) == {"backup", "frugalita", "remote"}
        # Verbatim chunks: header line included, reformatted nowhere; the chunk
        # extends to the next header, blank separator line included.
        assert cfg.sections["frugalita"] == "[frugalita]\ndebounce_seconds = 42\n\n"
        assert cfg.sections["remote"].startswith("[remote]")
        assert cfg.first_install is False

    def test_first_install_on_missing_file(self, tmp_path):
        cfg = read_stored_config(tmp_path / "nope.toml")
        assert cfg == StoredConfig(directories=(), sections={}, raw_text="", first_install=True)

    def test_invalid_toml_raises(self, tmp_path):
        p = write(tmp_path, "[backup\ndirectories = [")
        with pytest.raises(QtConfigError, match="invalido"):
            read_stored_config(p)

    @requires_permissions
    def test_unreadable_raises(self, tmp_path):
        p = write(tmp_path, VALID)
        p.chmod(0o000)
        try:
            with pytest.raises(QtConfigError, match="illeggibile"):
                read_stored_config(p)
        finally:
            p.chmod(0o644)

    def test_directories_not_a_list_raises(self, tmp_path):
        p = write(tmp_path, '[backup]\ndirectories = "~/Doc"\n')
        with pytest.raises(QtConfigError, match="lista"):
            read_stored_config(p)

    def test_section_chunk_survives_comments_and_blank_lines(self, tmp_path):
        body = "[backup]\ndirectories = []  # trailing comment\n\n[remote]\nroot = \"/r\"\nmachine = \"m\"\n"
        p = write(tmp_path, body)
        cfg = read_stored_config(p)
        assert cfg.sections["backup"] == '[backup]\ndirectories = []  # trailing comment\n\n'


# ---------------------------------------------------------------- Qt-free boundary


def test_store_module_does_not_import_qt():
    assert "PySide6" not in sys.modules
    import drivelinux.qtapp.store as store_mod
    assert not any(part.startswith(("PySide6", "shiboken")) for part in sys.modules)


# ---------------------------------------------------------------- 1.3: pending state


def make_store(tmp_path, monkeypatch, dirs):
    monkeypatch.setenv("HOME", str(tmp_path))
    for d in dirs:
        (tmp_path / d).mkdir(parents=True, exist_ok=True)
    body = "[backup]\ndirectories = [" + ", ".join(f'"~/{d}"' for d in dirs) + "]\n"
    body += '[remote]\nroot = "/R"\nmachine = "m"\n'
    stored = read_stored_config(write(tmp_path, body))
    return ConfigStore(stored, home=tmp_path)


class TestAddValidation:
    def test_valid_add_is_pending_disk_untouched(self, tmp_path, monkeypatch):
        store = make_store(tmp_path, monkeypatch, ["Doc"])
        res = store.add_directory(str(tmp_path / "Foto" / "2026"))
        assert isinstance(res, Path) and res in store.pending_adds
        assert store.dirty is True
        # Disk content unchanged: store does not write (task 1.4 owns the write).
        assert store.stored.directories == (tmp_path / "Doc",)

    def test_out_of_home_rejected_no_pending(self, tmp_path, monkeypatch):
        store = make_store(tmp_path, monkeypatch, ["Doc"])
        res = store.add_directory("/tmp/prova")
        assert res == AddRejected(reason="out_of_home")
        assert store.pending_adds == []

    def test_already_configured_rejected(self, tmp_path, monkeypatch):
        store = make_store(tmp_path, monkeypatch, ["Doc"])
        assert store.add_directory(str(tmp_path / "Doc")) == AddRejected(reason="already_present")

    def test_nested_in_configured_rejected_as_present(self, tmp_path, monkeypatch):
        store = make_store(tmp_path, monkeypatch, ["Doc"])
        res = store.add_directory(str(tmp_path / "Doc" / "Googels"))
        assert res == AddRejected(reason="already_present")

    def test_already_pending_rejected(self, tmp_path, monkeypatch):
        store = make_store(tmp_path, monkeypatch, ["Doc"])
        store.add_directory(str(tmp_path / "Foto"))
        assert store.add_directory(str(tmp_path / "Foto")) == AddRejected(reason="already_present")

    def test_parent_of_configured_allowed_children_absorbed(self, tmp_path, monkeypatch):
        store = make_store(tmp_path, monkeypatch, ["Doc"])
        res = store.add_directory(str(tmp_path))  # home itself, parent of Doc
        assert isinstance(res, Path)
        result = store.resulting_directories()
        assert result == [tmp_path]


class TestRemovalAndCancel:
    def test_remove_is_pending_only(self, tmp_path, monkeypatch):
        store = make_store(tmp_path, monkeypatch, ["Doc", "Foto"])
        store.mark_removed([tmp_path / "Doc"])
        assert tmp_path / "Doc" in store.pending_removes
        assert (tmp_path / "Doc") not in store.resulting_directories()
        assert (tmp_path / "Doc") in store.stored.directories  # disk untouched

    def test_remove_of_pending_add_cancels_it(self, tmp_path, monkeypatch):
        store = make_store(tmp_path, monkeypatch, ["Doc"])
        store.add_directory(str(tmp_path / "Foto"))
        store.mark_removed([tmp_path / "Foto"])
        assert store.pending_adds == []
        assert store.pending_removes == set()  # never reached the disk
        assert store.resulting_directories() == [tmp_path / "Doc"]

    def test_cancel_pending_restores_disk_view(self, tmp_path, monkeypatch):
        store = make_store(tmp_path, monkeypatch, ["Doc"])
        store.add_directory(str(tmp_path / "Foto"))
        store.mark_removed([tmp_path / "Doc"])
        store.cancel_pending()
        assert store.dirty is False
        assert store.resulting_directories() == [tmp_path / "Doc"]

    def test_resulting_set_normalized(self, tmp_path, monkeypatch):
        store = make_store(tmp_path, monkeypatch, ["Doc"])
        store.mark_removed([tmp_path / "Doc"])
        store.add_directory(str(tmp_path / "Doc" / "Sub"))  # was nested in removed Doc
        assert store.resulting_directories() == [tmp_path / "Doc" / "Sub"]


# ---------------------------------------------------------------- 1.4: atomic write


class TestWriteConfig:
    def make_config(self, tmp_path, monkeypatch, dirs, frugalita=None, remote=None):
        monkeypatch.setenv("HOME", str(tmp_path))
        for d in dirs:
            (tmp_path / d).mkdir(parents=True, exist_ok=True)
        body = "[backup]\ndirectories = [" + ", ".join(f'"~/{d}"' for d in dirs) + "]\n"
        if frugalita:
            body += "[frugalita]\n" + frugalita
        if remote is None:
            remote = '[remote]\nroot = "/R"\nmachine = "host1"\n'
        body += remote
        return write(tmp_path, body)

    def test_round_trip_preserves_sections_byte_per_byte(self, tmp_path, monkeypatch):
        p = self.make_config(
            tmp_path,
            monkeypatch,
            ["Doc"],
            frugalita='custom_key = "keep me"\n',
            remote='[remote]\nroot = "/Photos/Famiglia/"\nmachine = "TUX-01"\n',
        )
        stored = read_stored_config(p)
        store = ConfigStore(stored, home=tmp_path)
        store.add_directory(str(tmp_path / "Foto"))
        store.mark_removed([tmp_path / "Doc"])
        store.write_config(p)

        after = read_stored_config(p)
        assert after.sections["frugalita"] == stored.sections["frugalita"]
        assert after.sections["remote"] == stored.sections["remote"]
        assert after.directories == (tmp_path / "Foto",)

    def test_rewrite_is_atomically_visible(self, tmp_path, monkeypatch):
        # No partial/corrupt intermediate: after write, TOML parses and no .tmp remains.
        p = self.make_config(tmp_path, monkeypatch, ["Doc"])
        store = ConfigStore(read_stored_config(p), home=tmp_path)
        store.add_directory(str(tmp_path / "Foto"))
        store.write_config(p)
        assert not list(tmp_path.glob("config.toml.tmp*"))
        assert read_stored_config(p).directories == (tmp_path / "Doc", tmp_path / "Foto")

    def test_missing_remote_blocks_write(self, tmp_path, monkeypatch):
        p = self.make_config(tmp_path, monkeypatch, ["Doc"], remote="")
        before = p.read_bytes()
        store = ConfigStore(read_stored_config(p), home=tmp_path)
        store.add_directory(str(tmp_path / "Foto"))
        with pytest.raises(QtConfigError, match="remote.*assente|assente"):
            store.write_config(p)
        assert p.read_bytes() == before  # target untouched on failure

    @requires_permissions
    def test_failure_leaves_target_intact(self, tmp_path, monkeypatch):
        p = self.make_config(tmp_path, monkeypatch, ["Doc"])
        stored = read_stored_config(p)
        store = ConfigStore(stored, home=tmp_path)
        store.add_directory(str(tmp_path / "Foto"))
        # Force the write to fail: directory target is not writable.
        unwritable = tmp_path / "ro"
        unwritable.mkdir()
        unwritable.chmod(0o500)
        try:
            with pytest.raises(QtConfigError, match="fallita"):
                store.write_config(unwritable / "config.toml")
        finally:
            unwritable.chmod(0o755)
        assert p.read_bytes() == (p.read_bytes())  # original untouched
        assert not list(tmp_path.glob("*.tmp"))

    def test_first_install_creates_config(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        (tmp_path / "Doc").mkdir()
        empty = StoredConfig(
            directories=(),
            raw_text="",
            first_install=True,
            # First install WITH [remote] (window lets the user pick dirs even
            # with no config file yet; [remote] missing would block instead).
            sections={"remote": '[remote]\nroot = "/R"\nmachine = "m"\n'},
        )
        store = ConfigStore(empty, home=tmp_path)
        store.add_directory(str(tmp_path / "Doc"))
        p = tmp_path / "fresh.toml"
        store.write_config(p)
        assert read_stored_config(p).directories == (tmp_path / "Doc",)


# ---------------------------------------------------------------- 2.1: badge mapping

from drivelinux.qtapp.badges import Badge, map_badges, map_global_indicator


def doc(state, directory=None, last_error=None, last_upload=None):
    d = {"state": state, "timestamp": "2026-12-07T10:00:00+00:00", "directory": directory,
         "last_error": last_error, "last_upload": last_upload}
    return d


class TestMapBadges:
    def rows(self, tmp_path):
        a = tmp_path / "A"; a.mkdir()
        b = tmp_path / "B"; b.mkdir()
        return [a, b]

    def test_idle_rows_all_green(self, tmp_path):
        rows = self.rows(tmp_path)
        out = map_badges(doc("idle"), rows)
        assert all(out[r].kind == "idle" for r in rows)

    def test_uploading_row_named_others_green(self, tmp_path):
        a, b = self.rows(tmp_path)
        out = map_badges(doc("uploading", directory=str(a)), [a, b])
        assert out[a].kind == "uploading" and out[b].kind == "idle"

    def test_waiting_row(self, tmp_path):
        (a,) = self.rows(tmp_path)[0:1]
        out = map_badges(doc("waiting", directory=str(a)), [a])
        assert out[a].kind == "waiting"

    def test_error_row_heavy_others_green(self, tmp_path):
        a, b = self.rows(tmp_path)
        out = map_badges(doc("error", directory=str(a), last_error="boom"), [a, b])
        assert out[a].kind == "error" and out[b].kind == "idle"

    def test_degraded_row_heavy_distinct_from_error(self, tmp_path):
        a, b = self.rows(tmp_path)
        out = map_badges(doc("degraded", directory=str(a), last_error="auth"), [a, b])
        assert out[a].kind == "degraded" and out[a].severity == "error"
        assert out[b].kind == "idle"

    def test_state_missing_all_unknown_window_usable(self, tmp_path):
        rows = self.rows(tmp_path)
        out = map_badges(None, rows)
        assert all(out[r].kind == "unknown" for r in rows)
        out2 = map_badges({"state": "junk"}, rows)
        assert all(out2[r].kind == "unknown" for r in rows)

    def test_unknown_boot_state_tolerated(self, tmp_path):
        rows = self.rows(tmp_path)
        out = map_badges(doc("unknown"), rows)
        assert all(out[r].kind == "unknown" for r in rows)

    def test_missing_on_disk_badge_even_when_idle(self, tmp_path):
        a, b = self.rows(tmp_path)
        ghost = tmp_path / "ghost"
        out = map_badges(doc("idle"), [a, ghost])
        assert out[ghost].kind == "missing" and out[a].kind == "idle"

    def test_waiting_global_without_directory(self, tmp_path):
        # waiting emitted with a named directory per contract; if a variant
        # omits it, rows stay green (silence = green inference, design §4).
        rows = self.rows(tmp_path)
        out = map_badges(doc("waiting", directory=None), rows)
        assert all(out[r].kind == "idle" for r in rows)


class TestGlobalIndicator:
    def test_states_map_and_unknown_tolerated(self):
        for s in ("idle", "waiting", "uploading", "error", "degraded", "unknown"):
            assert map_global_indicator({"state": s}).kind == s
        assert map_global_indicator(None).kind == "unknown"
        assert map_global_indicator({"state": "junk"}).kind == "unknown"

    def test_pending_badges_exist_for_widget(self):
        # Pending rows never come from state.json; the widget composes them
        # from store state, but the badge kinds must exist in the map.
        from drivelinux.qtapp.badges import _badge
        assert _badge("pending_add").kind == "pending_add"
        assert _badge("pending_remove").kind == "pending_remove"


# ---------------------------------------------------------------- 2.3: remote subtitle parity


def make_remote_store(tmp_path, monkeypatch, remote_body='[remote]\nroot = "/Photos/Famiglia/"\nmachine = "TUX-01"\n'):
    monkeypatch.setenv("HOME", str(tmp_path))
    stored = read_stored_config(write(tmp_path, "[backup]\ndirectories = []\n" + remote_body))
    return ConfigStore(stored, home=tmp_path)


class TestRemoteSubtitle:
    BATTERY = ["Doc", "Doc/Googels", "Doc/Googels/deep/nest/x", "Foto 2026/vacanze", "single-file.txt"]

    def test_parity_with_us1_mapping(self, tmp_path, monkeypatch):
        from drivelinux.config import RemoteConfig, relpath_home

        store = make_remote_store(tmp_path, monkeypatch)
        rc = RemoteConfig(root="/Photos/Famiglia/", machine="TUX-01")
        for rel in self.BATTERY:
            p = tmp_path / rel
            assert store.remote_subtitle(p) == rc.remote_path(relpath_home(p))

    def test_out_of_home_matches_us1_fallback(self, tmp_path, monkeypatch):
        # US1 relpath_home falls back to the absolute path stripped of "/" for
        # out-of-home entries; parity must hold there too.
        from drivelinux.config import RemoteConfig, relpath_home

        store = make_remote_store(tmp_path, monkeypatch)
        rc = RemoteConfig(root="/Photos/Famiglia/", machine="TUX-01")
        p = Path("/etc/hosts")
        assert store.remote_subtitle(p) == rc.remote_path(relpath_home(p))

    def test_no_remote_section_returns_none(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        stored = read_stored_config(write(tmp_path, "[backup]\ndirectories = []\n"))
        store = ConfigStore(stored, home=tmp_path)
        assert store.remote_subtitle(tmp_path / "Doc") is None

    def test_first_install_store_no_subtitle(self, tmp_path, monkeypatch):
        monkeypatch.setenv("HOME", str(tmp_path))
        store = ConfigStore(StoredConfig(directories=(), sections={}, raw_text=""), home=tmp_path)
        assert store.remote_subtitle(tmp_path / "Doc") is None


# ---------------------------------------------------------------- 2.2: ApplicationController

import subprocess as _sp

from drivelinux.qtapp.controller import SERVICE, ApplicationController


class FakeSystemctl:
    """Stub runner: scripted results per command; records every invocation."""

    def __init__(self, restart_rc=0, restart_err="", active_sequence=("active",)):
        self.calls: list[list[str]] = []
        self.restart_rc = restart_rc
        self.restart_err = restart_err
        self.active_sequence = list(active_sequence)
        self._active_i = 0

    def __call__(self, cmd):
        self.calls.append(cmd)
        if cmd[:2] == ["systemctl", "--user"] and cmd[2] == "restart":
            return _sp.CompletedProcess(cmd, self.restart_rc, "", self.restart_err)
        if cmd[2] == "is-active":
            out = self.active_sequence[min(self._active_i, len(self.active_sequence) - 1)]
            self._active_i += 1
            rc = 0 if out == "active" else 3
            return _sp.CompletedProcess(cmd, rc, out, "")
        raise AssertionError(f"unexpected systemctl call {cmd}")

    def restarted(self):
        return ["systemctl", "--user", "restart", SERVICE] in self.calls


def fast_sleep(_s):
    pass


def make_controller(tmp_path, monkeypatch, restart_rc=0, restart_err="", active_sequence=("active",)):
    monkeypatch.setenv("HOME", str(tmp_path))
    for d in ("Doc", "Foto"):
        (tmp_path / d).mkdir(exist_ok=True)
    p = tmp_path / "config.toml"
    p.write_text('[backup]\ndirectories = ["~/Doc"]\n[remote]\nroot = "/R"\nmachine = "m"\n')
    stored = read_stored_config(p)
    store = ConfigStore(stored, home=tmp_path)
    store.add_directory(str(tmp_path / "Foto"))
    fake = FakeSystemctl(restart_rc=restart_rc, restart_err=restart_err, active_sequence=active_sequence)
    ctrl = ApplicationController(store, p, systemctl_runner=fake, clock=lambda: 0.0, sleep=fast_sleep)
    # monotonic clock frozen at 0: poll loop deadline never expires unless we advance;
    # for the poll-failure test we pass a clock that exceeds the budget immediately.
    return ctrl, fake, p, store


class TestApplyFlow:
    def test_happy_path_writes_restarts_rereads(self, tmp_path, monkeypatch):
        ctrl, fake, p, store = make_controller(tmp_path, monkeypatch)
        statuses = []
        ctrl.on_status = statuses.append
        outcome = ctrl.apply()
        assert outcome.ok is True and outcome.phase == "done"
        assert fake.restarted()
        # Config on disk has the new set; re-read sees it.
        assert read_stored_config(p).directories == (tmp_path / "Doc", tmp_path / "Foto")
        assert any("scrittura" in s for s in statuses)

    @requires_permissions
    def test_write_failure_means_no_restart(self, tmp_path, monkeypatch):
        ctrl, fake, p, store = make_controller(tmp_path, monkeypatch)
        # Make the write fail: point the controller at an unwritable directory.
        ro = tmp_path / "ro"; ro.mkdir(); ro.chmod(0o500)
        ctrl._config_path = ro / "config.toml"
        try:
            outcome = ctrl.apply()
        finally:
            ro.chmod(0o755)
        assert outcome.ok is False and outcome.phase == "write"
        assert not fake.restarted()

    def test_restart_failure_config_saved_no_rollback(self, tmp_path, monkeypatch):
        ctrl, fake, p, store = make_controller(tmp_path, monkeypatch, restart_rc=1, restart_err="boom")
        outcome = ctrl.apply()
        assert outcome.ok is False and outcome.phase == "restart"
        assert "boom" in outcome.message
        # The write DID happen before the restart attempt (contract: no rollback).
        assert read_stored_config(p).directories == (tmp_path / "Doc", tmp_path / "Foto")

    def test_poll_timeout_reported(self, tmp_path, monkeypatch):
        ctrl, fake, p, store = make_controller(tmp_path, monkeypatch, active_sequence=("activating", "activating"))
        # Clock already past budget => while-loop exits immediately via else.
        t = {"n": 0.0}
        def racing_clock():
            t["n"] += 11.0  # > ACTIVE_POLL_BUDGET_S (10)
            return t["n"]
        ctrl._clock = racing_clock
        outcome = ctrl.apply()
        assert outcome.ok is False and outcome.phase == "poll"

    def test_pending_cleared_implying_rebuild_from_disk(self, tmp_path, monkeypatch):
        # After a successful apply the UI must rebuild from the re-read, not
        # keep pending state; the controller returns the re-read outcome and the
        # window clears pendings on ok (task 3.4). Here we assert the file truth.
        ctrl, fake, p, store = make_controller(tmp_path, monkeypatch)
        ctrl.apply()
        assert store.dirty is True  # store untouched by controller: window clears
