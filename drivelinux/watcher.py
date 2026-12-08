"""Componente ② Watcher — inotify surveillance of configured roots (design.md §2).

One watchdog observer per root; events are filtered to non-hidden,
non-temporary files only, and each valid event marks the owning ROOT dirty
(unit of work = directory root, design §4). Hidden/temporary filter: dotfiles,
dot-directories, and extensions .tmp/.swp/~ are ignored (discovery decision:
avoid uploading caches and editor droppings; dotfile whitelist = card 63,
post-R3 basket).
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from pathlib import Path
from typing import Iterable

from watchdog.events import FileSystemEvent, FileSystemEventHandler
from watchdog.observers import Observer

TEMPORARY_SUFFIXES = (".tmp", ".swp", "~")


def is_temporary_or_hidden(name: str) -> bool:
    """Filter rule: hidden (leading dot) or temporary suffix (.tmp/.swp/~)."""
    if name.startswith("."):
        return True
    return name.endswith(TEMPORARY_SUFFIXES)


def root_for_event(event_path: str, roots: Iterable[Path]) -> Path | None:
    """Return the root directory owning this event path, or None if outside."""
    p = Path(event_path)
    for root in roots:
        if p == root or p.is_relative_to(root):
            return root
    return None


class DirtyMarker:
    """Thread-safe set of dirty roots, shared between watcher and scheduler.

    `mark` records the timestamp of the LAST event on the root (latest wins:
    the scheduler starts its debounce window from the most recent mark).
    Each mark records WHEN it happened (via an injectable clock) so the
    scheduler's debounce window starts at the EVENT time, not at consumption
    time. Unconsumed marks are simply overwritten by newer ones.
    """

    def __init__(self, clock: Callable[[], float]) -> None:
        """Clock is REQUIRED: no implicit time source anywhere (review Q1).

        A default clock captured at import time produced mixed clocks under
        pytest (module imported before monkeypatch) vs. manual sessions — the
        pytest-vs-manual divergence diagnosed by the external review.
        """
        self._dirty: dict[Path, float] = {}  # root -> mark time
        self._lock = threading.Lock()
        self._clock = clock

    def set_clock(self, clock: Callable[[], float]) -> None:
        """Share the scheduler's clock with the marker.

        Note (review F.10/11): this mutates a shared object — with one
        Scheduler per marker it is the designed handshake; two Schedulers on
        the same marker would fight (last construction wins). Kept as-is with
        this documented caveat rather than inverted, to avoid touching the
        watcher/marker construction path beyond the review's scope.
        """
        self._clock = clock

    def mark(self, root: Path, when: float | None = None) -> None:
        ts = when if when is not None else self._clock()
        with self._lock:
            self._dirty[root] = ts

    def take(self, root: Path) -> float | None:
        """Atomically consume the dirty flag; returns mark time, None if absent."""
        with self._lock:
            ts = self._dirty.pop(root, None)
        return ts

    def dirty_roots(self) -> list[Path]:
        with self._lock:
            return sorted(self._dirty, key=str)


class _FilteringHandler(FileSystemEventHandler):
    """Routes valid file events to the dirty marker, keyed by root."""

    def __init__(self, roots: tuple[Path, ...], marker: DirtyMarker) -> None:
        super().__init__()
        self._roots = roots
        self._marker = marker

    # moved events carry both endpoints: a move INTO a watched tree means the
    # new file must be backed up, so treat dest_path as the interesting side.
    def on_moved(self, event: FileSystemEvent) -> None:
        self._consider(getattr(event, "dest_path", "") or "")

    def on_deleted(self, event: FileSystemEvent) -> None:
        # Provisional frugality measure (RF7-a decision, 2026-12-06): a pure
        # deletion does NOT dirty the root. An upload of the root cannot
        # propagate deletions anyway (`-d merge` / `create-new-revision` only
        # add/update), so the call would be wasted (WA-3). Limit: deleted files
        # remain on Drive indefinitely — backup is append-only, documented in
        # design.md. Proper handling (remote trash folder via `filesystem move`)
        # is a separate backlog card.
        return

    def on_any_event(self, event: FileSystemEvent) -> None:
        if event.event_type == "moved":
            return  # handled by on_moved with dest_path
        if event.event_type == "deleted":
            self.on_deleted(event)
            return
        self._consider(event.src_path)

    def _consider(self, path: str) -> None:
        if not path:
            return
        p = Path(path)
        # Review F.4: check the WHOLE path, not just the basename — an event on
        # .git/objects/ab/cdef has name "cdef" but lives inside a hidden
        # directory; only the basename check let .git trees dirty the root.
        if is_temporary_or_hidden(p.name):
            return
        for part in p.parts[:-1]:
            if part in ("/", ""):  # filesystem anchors, not directory names
                continue
            if is_temporary_or_hidden(part):
                return
        root = root_for_event(path, self._roots)
        if root is None:
            return
        self._marker.mark(root)


class Watcher:
    """One watchdog Observer with one watch per configured root; feeds a shared DirtyMarker."""

    def __init__(self, roots: tuple[Path, ...], marker: DirtyMarker) -> None:
        if not roots:
            raise ValueError("Watcher requires at least one root directory")
        self._roots = roots
        self._marker = marker
        self._handler = _FilteringHandler(roots, marker)
        self._observer = Observer(timeout=1.0)
        for root in roots:
            self._observer.schedule(self._handler, str(root), recursive=True)

    def start(self) -> None:
        self._observer.start()

    def stop(self) -> None:
        self._observer.stop()
        self._observer.join(timeout=5)
