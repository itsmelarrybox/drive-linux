"""Componente ① Config loader + normalizzatore (design.md §3).

Single source of truth for the frugality defaults. Contract: TOML file with
[backup], [frugalita], [remote] sections; missing [remote] is fatal, missing
[frugalita] falls back to defaults, empty [backup] starts idle.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

try:
    import tomllib
except ModuleNotFoundError:  # Python < 3.11 fallback not needed on 3.12, kept explicit
    raise SystemExit("drivelinux requires Python >= 3.11 (tomllib)")

logger = logging.getLogger("drivelinux.config")

DEFAULT_CONFIG_PATH = Path.home() / ".config" / "drive-linux" / "config.toml"

# Frugality defaults — defined ONLY here (CODING.md).
DEFAULT_DEBOUNCE_SECONDS = 60
DEFAULT_THROTTLE_MIN_INTERVAL = 300
DEFAULT_THROTTLE_MAX_CONCURRENT = 1
DEFAULT_UPLOAD_TIMEOUT_S = 600


class ConfigError(Exception):
    """Fatal configuration problem: daemon must not start."""


@dataclass(frozen=True)
class RemoteConfig:
    root: str
    machine: str

    def remote_path(self, relpath: str) -> str:
        """/<root>/<machine>/<relpath-home>/ mapping (design §3)."""
        rel = relpath.strip("/")
        return f"{self.root}/{self.machine}/{rel}" if rel else f"{self.root}/{self.machine}"


@dataclass(frozen=True)
class AppConfig:
    directories: tuple[Path, ...]
    debounce_seconds: int
    throttle_min_interval: int
    throttle_max_concurrent: int
    remote: RemoteConfig
    upload_timeout_s: int = DEFAULT_UPLOAD_TIMEOUT_S


def _norm_remote(entry: dict) -> RemoteConfig:
    root = str(entry.get("root", "")).strip()
    machine = str(entry.get("machine", "")).strip()
    if not root or not machine:
        raise ConfigError("[remote] mancante o incompleto (root e machine obbligatori)")
    if not root.startswith("/"):
        raise ConfigError(f"[remote] root deve essere assoluto: {root!r}")
    return RemoteConfig(root=root.rstrip("/"), machine=machine)


def normalize_directories(raw_entries: Iterable[str]) -> tuple[list[Path], list[str]]:
    """Expand ~, resolve to absolute, drop duplicates, absorb nested entries,
    reject nonexistent dirs (logged, not fatal). Returns (kept, rejected) paths."""
    resolved: list[Path] = []
    for raw in raw_entries:
        p = Path(raw).expanduser().resolve()
        if p not in resolved:
            resolved.append(p)

    kept: list[Path] = []
    for p in sorted(resolved, key=lambda x: len(x.parts)):
        if any(k == p or p.is_relative_to(k) for k in kept):
            logger.info("Directory %s assorbita da %s (voce annidata)", p, _absorbed_by(kept, p))
            continue
        if not p.is_dir():
            logger.warning("Directory %s inesistente: voce scartata, demone prosegue", p)
            continue
        # RF7-c decision (2026-12-06): a directory outside home would produce an
        # absurd remote mapping (relpath_home can't express it) — dropped with a
        # warning, daemon continues with the remaining ones (same policy as
        # nonexistent dirs).
        if not p.is_relative_to(Path.home()):
            logger.warning(
                "Directory %s fuori da home: voce scartata (mapping remoto non esprimibile), demone prosegue",
                p,
            )
            continue
        kept.append(p)
    rejected = [str(p) for p in resolved if str(p) not in {str(k) for k in kept}]
    return kept, rejected


def _absorbed_by(kept: list[Path], p: Path) -> Path:
    return next(k for k in kept if k == p or p.is_relative_to(k))


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> AppConfig:
    cfg_path = Path(path).expanduser()
    if not cfg_path.is_file():
        raise ConfigError(f"config non trovato: {cfg_path}")

    try:
        with open(cfg_path, "rb") as fh:
            data = tomllib.load(fh)
    except PermissionError as exc:
        raise ConfigError(f"config illeggibile (permessi): {exc}") from exc
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"config invalido (TOML): {exc}") from exc

    remote = _norm_remote(data.get("remote", {}))

    frugal = data.get("frugalita", {})
    debounce = int(frugal.get("debounce_seconds", DEFAULT_DEBOUNCE_SECONDS))
    min_interval = int(frugal.get("throttle_min_interval", DEFAULT_THROTTLE_MIN_INTERVAL))
    max_conc = int(frugal.get("throttle_max_concurrent", DEFAULT_THROTTLE_MAX_CONCURRENT))

    timeout_raw = frugal.get("upload_timeout_s", DEFAULT_UPLOAD_TIMEOUT_S)
    try:
        upload_timeout = int(timeout_raw)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"upload_timeout_s non è un intero: {timeout_raw!r}") from exc
    if upload_timeout <= 0:
        raise ConfigError(f"upload_timeout_s deve essere > 0, trovato {upload_timeout}")

    directories_raw = data.get("backup", {}).get("directories", [])
    if not isinstance(directories_raw, list):
        raise ConfigError("[backup] directories deve essere una lista")

    kept, _rejected = normalize_directories(directories_raw)
    return AppConfig(
        directories=tuple(kept),
        debounce_seconds=debounce,
        throttle_min_interval=min_interval,
        throttle_max_concurrent=max_conc,
        remote=remote,
        upload_timeout_s=upload_timeout,
    )


def relpath_home(directory: Path) -> str:
    """Path relative to home for the fixed remote mapping."""
    home = Path.home()
    try:
        return str(directory.relative_to(home))
    except ValueError:
        return str(directory).lstrip("/")
