"""UI-side config store (design.md ① ConfigStore, change us2-qt-config-window).

Reads config.toml, keeps the verbatim text of the sections it must preserve on
write ([frugalita], [remote]), and normalizes the directory list UI-side.

Deliberate divergence from the US1 normalizer (drivelinux.config), declared in
design.md §6 (option B, decision 2026-12-07): the UI deduplicates and absorbs
nested entries like US1, but does NOT drop nonexistent or out-of-home
directories — the window must show a configured directory that vanished from
disk ("non trovata su disco", spec Req 1); the daemon keeps its own filtering.
Parity with drivelinux.config on the shared behaviour is asserted by tests.
"""

from __future__ import annotations

import os
import re
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable


class QtConfigError(Exception):
    """Unrecoverable read problem: the window shows the message, list stays empty."""


@dataclass(frozen=True)
class StoredConfig:
    """Result of one config read. `sections` maps section name -> verbatim chunk
    (header line included), suitable for byte-per-byte preservation on write."""

    directories: tuple[Path, ...]
    sections: dict[str, str]
    raw_text: str
    first_install: bool = False
    preamble: str = ""  # lines before the first header, prepended on rewrite


def _split_top_level_sections(text: str) -> tuple[dict[str, str], str]:
    """Split a TOML document into verbatim top-level section chunks, plus the
    preamble (lines before the first header, e.g. blank lines or leading
    comments). Comment lines directly preceding a header belong to the section
    they introduce, so they are preserved verbatim on rewrite.

    Limitation, declared: a `[name]` line inside a multi-line TOML string would
    be mistaken for a header. The drive-linux config uses only scalar keys, so
    this is safe here; asserted in tests on the real shapes.
    """
    sections: dict[str, str] = {}
    preamble: list[str] = []
    current: str | None = None
    buf: list[str] = []
    header_re = re.compile(r"^\[([A-Za-z0-9_.-]+)\][ \t]*(?:#.*)?$")
    for line in text.splitlines(keepends=True):
        match = header_re.match(line)
        if match:
            if current is not None:
                sections[current] = "".join(buf)
            current = match.group(1)
            buf = [line]
        elif current is None:
            # Before any header: everything is preamble; writer prepends it,
            # so concatenating preamble + chunks reproduces the original file.
            preamble.append(line)
        else:
            buf.append(line)
    if current is not None:
        sections[current] = "".join(buf)
    return sections, "".join(preamble)


def normalize_ui_directories(raw_entries: Iterable[str]) -> list[Path]:
    """US1 hygiene WITHOUT the disk/home filters (see module docstring):
    expand ~, resolve, drop duplicates, absorb nested entries into their parent.
    Nonexistent and out-of-home paths are kept — the window diagnoses them."""
    resolved: list[Path] = []
    for raw in raw_entries:
        p = Path(raw).expanduser().resolve()
        if p not in resolved:
            resolved.append(p)

    kept: list[Path] = []
    for p in sorted(resolved, key=lambda x: len(x.parts)):
        if any(k == p or p.is_relative_to(k) for k in kept):
            continue
        kept.append(p)
    return kept


def read_stored_config(path: str | Path) -> StoredConfig:
    """Read the config file. Missing file -> empty first-install snapshot (the
    window stays usable, spec Req 1/design §3); unreadable/invalid -> QtConfigError."""
    cfg_path = Path(path).expanduser()

    if not cfg_path.exists():
        return StoredConfig(directories=(), sections={}, raw_text="", first_install=True)

    try:
        text = cfg_path.read_text(encoding="utf-8")
    except PermissionError as exc:
        raise QtConfigError(f"config illeggibile (permessi): {exc}") from exc
    except OSError as exc:
        raise QtConfigError(f"config illeggibile: {exc}") from exc

    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise QtConfigError(f"config invalido (TOML): {exc}") from exc

    _sections, _preamble = _split_top_level_sections(text)

    directories_raw = data.get("backup", {}).get("directories", [])
    if not isinstance(directories_raw, list):
        raise QtConfigError("[backup] directories deve essere una lista")

    return StoredConfig(
        directories=tuple(normalize_ui_directories(str(e) for e in directories_raw)),
        sections=_sections,
        raw_text=text,
        preamble=_preamble,
    )


# ------------------------------------------------------------------ pending state


@dataclass(frozen=True)
class AddRejected:
    """Why an addition was refused; the window shows it as a contextual warning."""

    reason: str  # "out_of_home" | "already_present"


class ConfigStore:
    """Pending modifications kept separately from the file on disk (design §3,
    spec Req 4-5). The file is touched only by write_config (task 1.4)."""

    def __init__(self, stored: StoredConfig, home: Path | None = None):
        self._stored = stored
        self._home = Path(home) if home else Path.home()
        self.pending_adds: list[Path] = []
        self.pending_removes: set[Path] = set()

    @property
    def stored(self) -> StoredConfig:
        return self._stored

    @property
    def dirty(self) -> bool:
        return bool(self.pending_adds) or bool(self.pending_removes)

    def _displayed_set(self) -> list[Path]:
        """Disk list minus pending removals (adds are validated against this too)."""
        return [d for d in self._stored.directories if d not in self.pending_removes]

    def add_directory(self, raw: str) -> Path | AddRejected:
        """Validate and queue an addition. Rejections mirror the US1 normalizer
        (spec Req 4): out-of-home and already-present produce a warning and NO
        pending entry. Nested-in-configured counts as already present."""
        p = Path(raw).expanduser().resolve()

        if not p.is_relative_to(self._home):
            return AddRejected(reason="out_of_home")

        displayed = normalize_ui_directories(
            [str(d) for d in self._displayed_set()] + [str(a) for a in self.pending_adds]
        )
        if any(k == p or p.is_relative_to(k) for k in displayed):
            return AddRejected(reason="already_present")

        # If the new dir is the parent of existing ones, queueing it alone is
        # enough: on the resulting list the children are absorbed (design §5).
        self.pending_adds.append(p)
        return p

    def mark_removed(self, paths: Iterable[Path]) -> list[Path]:
        """Queue removals of selected rows (pending until Apply, spec Req 5)."""
        removed = []
        for p in paths:
            p = Path(p)
            if p in self.pending_adds:
                # Removing a just-added row cancels the pending add outright.
                self.pending_adds.remove(p)
            elif p in self._displayed_set():
                self.pending_removes.add(p)
            removed.append(p)
        return removed

    def cancel_pending(self) -> None:
        """Discard every pending modification; the list returns to the disk
        normalized view (spec Req 7)."""
        self.pending_adds.clear()
        self.pending_removes.clear()

    def resulting_directories(self) -> list[Path]:
        """Disk + adds - removes, normalized (design §5: the content the window
        will write and display after Apply)."""
        raw = [str(d) for d in self._displayed_set()] + [str(a) for a in self.pending_adds]
        return normalize_ui_directories(raw)

    # ------------------------------------------------------------------ write (1.4)

    def write_config(self, path: str | Path) -> None:
        """Atomic write (tmp + fsync + rename) of the resulting set into
        [backup]; [frugalita] and [remote] are reproduced verbatim as read
        (design §3). Raises QtConfigError on failure, leaving any pre-existing
        file intact (tmp file discarded, rename never happened).

        Note on preserved sections: write_config preserves the chunks **as read
        by this store** (the read done at window opening or last Apply). If the
        user edits [remote] by hand while the window is open, those edits land
        at the next Apply anyway — the store rewrites the whole file from its
        snapshot; they survive only because Apply re-reads the config first in
        the real flow (controller, task 2.2). Unit tests exercise this class in
        isolation, where the snapshot is the input."""
        if not self._stored.sections.get("remote"):
            raise QtConfigError("[remote] assente: scrittura bloccata (design §3)")

        lines: list[str] = [self._stored.preamble]
        # Rebuild [backup] from scratch (only rewritten section, design §3).
        # Limitation, declared: comment lines living inside the original
        # [backup] chunk are lost on rewrite (the chunk is regenerated); blank
        # separators between sections survive via the chunk tails. Comments
        # directly preceding [frugalita]/[remote] headers are appended to the
        # [backup] chunk by the splitter, so they would be lost too — the real
        # drive-linux config (US1 writer) carries no inter-section comments.
        dirs = "\n".join(f'    "{d}",' for d in self.resulting_directories())
        lines.append("[backup]\ndirectories = [\n" + dirs + "\n]\n")

        for name in self._stored.sections:
            if name != "backup":
                lines.append(self._stored.sections[name])

        body = "".join(lines)

        target = Path(path).expanduser()
        tmp = target.with_suffix(target.suffix + ".tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
            try:
                os.write(fd, body.encode("utf-8"))
                os.fsync(fd)
            finally:
                os.close(fd)
            os.rename(tmp, target)
            # fsync the directory so the rename itself is durable (statelog US1 pattern).
            dfd = os.open(target.parent, os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        except OSError as exc:
            # Tmp file may linger; best-effort cleanup, never corrupt the target.
            tmp.unlink(missing_ok=True)
            raise QtConfigError(f"scrittura config fallita: {exc}") from exc

    def remote_subtitle(self, directory: Path, path: str | Path | None = None) -> str | None:
        """Local path -> `/<root>/<machine>/<relative-to-home>` subtitle via the
        US1 mapping (drivelinux.config), reused without importing the daemon
        (design §6, task 2.3). The remote section is taken from the stored
        config; returns None when absent (window shows no subtitle)."""
        remote = self._stored.sections.get("remote")
        if not remote:
            return None
        from drivelinux.config import RemoteConfig, relpath_home

        import tomllib as _toml

        data = _toml.loads(remote)
        entry = data.get("remote", {})
        try:
            rc = RemoteConfig(root=entry["root"], machine=entry["machine"])
        except (KeyError, TypeError):
            return None
        return rc.remote_path(relpath_home(directory))
