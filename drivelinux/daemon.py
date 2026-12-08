"""Punto di ingresso del demone drive-linux.

Sessione 2 (blocco 2 Motore): ciclo completo attivo —
startup scan → watcher → scheduler → invoker → statelog.
"""

from __future__ import annotations

import argparse
import logging
import signal
import time

from .config import ConfigError, DEFAULT_CONFIG_PATH, load_config
from .scheduler import Scheduler
from .startup import enqueue_startup_scan
from .statelog import StateTracker, setup_logging, state_dir
from .watcher import DirtyMarker, Watcher

logger = logging.getLogger("drivelinux")


def build_scheduler(cfg, marker, state) -> Scheduler:
    """Wire the scheduler with the real wall clock and the production seams.

    Review round 2, Finding 2/3: the Scheduler requires an explicit clock
    (anti-divergence fix RF4/Q1) and the daemon must wire timeout + child
    registration, otherwise the anti-orphan fix (F.3) stays inert and the
    CLI timeout never reaches the production path.
    """
    scheduler = Scheduler(
        cfg,
        marker,
        state,
        clock=time.monotonic,
        timeout_s=cfg.upload_timeout_s,
        on_spawn=on_spawn_child,
    )
    return scheduler


def on_spawn_child(proc) -> None:
    """Hand each spawned CLI process to its owning scheduler.

    Review round 2, Finding 3: `_current_proc` was initialized but never
    populated, making the terminate-on-stop branch dead code. The scheduler
    exposes `set_current_proc` for exactly this handshake.
    """
    if on_spawn_child.scheduler is not None:
        on_spawn_child.scheduler.set_current_proc(proc)


on_spawn_child.scheduler = None


def bind_spawn_to_scheduler(scheduler) -> None:
    """Bind the scheduler that owns the currently-running CLI child."""
    on_spawn_child.scheduler = scheduler


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m drivelinux.daemon",
        description="Demone di backup automatico di directory su Proton Drive via proton-drive-cli.",
    )
    parser.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help=f"Percorso del file di configurazione TOML (default: {DEFAULT_CONFIG_PATH})",
    )
    parser.add_argument("--verbose", action="store_true", help="Log su stdout oltre che su file")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    setup_logging(verbose=args.verbose)

    try:
        cfg = load_config(args.config)
    except ConfigError as exc:
        logger.error("Configurazione non utilizzabile: %s", exc)
        return 1

    if not cfg.directories:
        logger.warning("No directories configured: daemon starts idle.")
        return 0

    logger.info("Config loaded: %d directories to protect", len(cfg.directories))

    state = StateTracker(state_dir() / "state.json")
    state.set_unknown()  # reconcile stale on-disk state at startup (review F.3)
    marker = DirtyMarker(clock=time.monotonic)

    enqueue_startup_scan(cfg.directories, marker)  # covers offline changes
    scheduler = build_scheduler(cfg, marker, state)
    bind_spawn_to_scheduler(scheduler)
    watcher = Watcher(cfg.directories, marker)

    stopping = False

    def _handle_signal(signum, frame):  # noqa: ANN001 — signal handler signature
        nonlocal stopping
        if not stopping:
            stopping = True
            logger.info("Signal %d received: shutting down", signum)
            watcher.stop()
            scheduler.stop()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)

    scheduler.start()
    watcher.start()
    logger.info("Daemon running: %d roots watched", len(cfg.directories))

    while not stopping:
        signal.pause()

    logger.info("Daemon stopped cleanly")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
