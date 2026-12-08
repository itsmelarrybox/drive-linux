"""Tests — Componente ② Watcher (task 2.1).

Real inotify events are simulated on a temporary directory: we feed synthetic
watchdog events to the handler (WA-3: no real CLI, no sleeping). Where a real
observer is exercised, it is started and stopped promptly and touched with
plain filesystem writes (no CLI involved at all).
"""

from __future__ import annotations

from pathlib import Path

import pytest
from watchdog.events import (
    FileCreatedEvent,
    FileDeletedEvent,
    FileModifiedEvent,
    FileMovedEvent,
)

from drivelinux.watcher import (
    DirtyMarker,
    Watcher,
    _FilteringHandler,
    is_temporary_or_hidden,
    root_for_event,
)


@pytest.fixture
def root(tmp_path: Path) -> Path:
    d = tmp_path / "Documenti"
    d.mkdir()
    return d


@pytest.fixture
def marker() -> DirtyMarker:
    return DirtyMarker(clock=lambda: 0.0)


@pytest.fixture
def handler(root: Path, marker: DirtyMarker) -> _FilteringHandler:
    return _FilteringHandler((root,), marker)


# ---- filter rule ---------------------------------------------------------

def test_hidden_file_is_filtered():
    assert is_temporary_or_hidden(".bashrc") is True
    assert is_temporary_or_hidden(".hidden-dir/file") is True


def test_temporary_files_are_filtered():
    assert is_temporary_or_hidden("doc.swp") is True
    assert is_temporary_or_hidden("doc.tmp") is True
    assert is_temporary_or_hidden("doc~") is True


def test_normal_files_pass():
    assert is_temporary_or_hidden("report.pdf") is False
    assert is_temporary_or_hidden("nota.md") is False


# ---- root attribution ----------------------------------------------------

def test_root_for_event_inside_tree(tmp_path: Path):
    root = tmp_path / "r"
    (root / "sub").mkdir(parents=True)
    assert root_for_event(str(root / "sub" / "f.txt"), [root]) == root


def test_root_for_event_outside_tree(tmp_path: Path):
    root = tmp_path / "r"
    root.mkdir()
    assert root_for_event(str(tmp_path / "other" / "f.txt"), [root]) is None


# ---- handler behaviour ---------------------------------------------------

def test_valid_modification_marks_root_dirty(handler, root, marker):
    handler.on_any_event(FileModifiedEvent(str(root / "report.pdf")))
    assert root in marker.dirty_roots()


def test_temporary_file_does_not_mark_dirty(handler, root, marker):
    handler.on_any_event(FileModifiedEvent(str(root / "doc.swp")))
    handler.on_any_event(FileCreatedEvent(str(root / "x.tmp")))
    handler.on_any_event(FileCreatedEvent(str(root / "y~")))
    assert marker.dirty_roots() == []


def test_hidden_file_does_not_mark_dirty(handler, root, marker):
    handler.on_any_event(FileModifiedEvent(str(root / ".config")))
    assert marker.dirty_roots() == []


def test_nested_change_attributes_to_root(handler, root, marker):
    nested = root / "progetto"
    nested.mkdir()
    handler.on_any_event(FileModifiedEvent(str(nested / "main.py")))
    assert root in marker.dirty_roots()


def test_move_into_tree_uses_dest_path(handler, root, marker):
    ev = FileMovedEvent("/somewhere/else.txt", str(root / "arrived.txt"))
    handler.on_moved(ev)
    assert root in marker.dirty_roots()


def test_dirty_marker_take_is_atomic_consumption(root, marker):
    marker.mark(root)
    ts = marker.take(root)
    assert ts is not None  # consume returns the mark timestamp (clock is fixed 0.0)
    assert marker.take(root) is None  # second consume: flag gone


# ---- real observer smoke test (no CLI, no network) ------------------------

def test_real_observer_marks_dirty_on_touch(root, marker):
    watcher = Watcher((root,), marker)
    watcher.start()
    try:
        (root / "live.txt").write_text("hello")
        # CODING.md DEROGA (review round 1, Q8 verdict: acceptable only as the
        # single documented exception) — inotify delivers from a kernel thread,
        # no deterministic alternative exists. Conditions of the deroga:
        # generous deadline (2s >> poll interval), bounded sleep, this comment
        # citing the exception so the rule is not eroded by habit.
        import time

        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline and not marker.dirty_roots():
            time.sleep(0.05)
    finally:
        watcher.stop()
    assert root in marker.dirty_roots()


def test_watcher_requires_roots(marker):
    with pytest.raises(ValueError):
        Watcher((), marker)


# ---- RF5 (review F.4): full-path filter, dot-directory internals ------------


def test_event_inside_dot_directory_does_not_dirty_root(handler, marker, root):
    handler.on_any_event(FileCreatedEvent(str(root / ".git" / "objects" / "ab" / "cdef")))
    assert marker.dirty_roots() == []


def test_event_inside_temporary_directory_does_not_dirty_root(handler, marker, root):
    handler.on_any_event(FileModifiedEvent(str(root / "sub.tmp" / "data.bin")))
    assert marker.dirty_roots() == []


def test_event_in_normal_subdirectory_still_dirties_root(handler, marker, root):
    handler.on_any_event(FileCreatedEvent(str(root / "src" / "main.c")))
    assert marker.dirty_roots() == [root]


# ---- RF7-a provisional: deletions never dirty the root ---------------------


def test_pure_deletion_does_not_dirty_root(handler, marker, root):
    """Provisional RF7-a decision: pure deletions generate no upload (an
    upload cannot propagate deletions anyway). Limit documented in design.md;
    proper remote-trash handling = separate backlog card."""
    handler.on_any_event(FileDeletedEvent(str(root / "bozza.pdf")))
    assert marker.dirty_roots() == []


def test_deletion_of_dotfile_also_ignored(handler, marker, root):
    handler.on_any_event(FileDeletedEvent(str(root / ".git" / "index")))
    assert marker.dirty_roots() == []
