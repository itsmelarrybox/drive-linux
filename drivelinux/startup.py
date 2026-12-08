"""Componente ③-bis — Startup scan+merge (design.md §2, spec "Backup all'avvio").

At startup every normalized root is enqueued for an initial scan+merge, one at
a time, honoring frugality. Implementation: mark each root dirty via the
shared DirtyMarker BEFORE watchers start — the scheduler's normal debounce/
throttle path then handles them sequentially. No separate code path: the
startup coverage of offline changes is just the regular pipeline fed once.

However, an idle-at-startup daemon (clean state.json on disk) means no offline
changes: the spec wants upload attempts even then? No — dedup makes a scan of
an unchanged root a cheap call sequence, but WA-3 favors zero calls. Decision
(recorded in session-2 diary): enqueue every root once at startup regardless;
the CLI's content dedup makes the cost a scan, and correctness (detecting
offline changes) outweighs the marginal calls. A never-backed-up root MUST be
uploaded.
"""

from __future__ import annotations

import logging
from pathlib import Path

from .watcher import DirtyMarker

logger = logging.getLogger("drivelinux.startup")


def enqueue_startup_scan(roots: tuple[Path, ...], marker: DirtyMarker) -> list[Path]:
    """Mark every configured root dirty; scheduler picks them up one by one."""
    for root in roots:
        marker.mark(root)
        logger.info("Startup scan enqueued: %s", root)
    return list(roots)
