"""Componente ④ Invoker CLI — subprocess verso proton-drive-cli (design.md).

Every CLI call in the codebase goes through here (CODING.md, WA-3).

Verified against the real CLI (session 1, task 1.4; corrected in block 3, see diary):
- Syntax is `filesystem upload localPath... parentPath`: the LOCAL path comes
  FIRST, the REMOTE path LAST. **`parentPath` is the CONTAINING parent**: the
  CLI uploads the local directory INTO it, creating a subdirectory named after
  the local basename (block-3 finding: `/home/u/dl-e2e` + parent
  `.../host1/dl-e2e` produced `.../dl-e2e/dl-e2e`). The scheduler therefore
  passes the parent (target minus last component) and the remote mirror ends
  up at `<parent>/<basename>`.
- `-d merge` does NOT create the parent: a missing parent fails with
  "Node not found". The invoker ensures the parent chain exists first
  (`ensure_remote_parent`, one `create-folder` per missing level, verified).
- The CLI filesystem namespace hangs under `/my-files` (not `/`): a configured
  remote root of `/drive-linux-backup` resolves to `/my-files/drive-linux-backup`.
  This mapping is done HERE, once, so config.toml keeps the value approved in
  discovery (`/drive-linux-backup`).
- Failure exits are printed by the CLI but returncode is NOT always non-zero
  ("Node not found" printed, exit 0): treat printed errors in stdout as failures.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

CLI_NAME = "proton-drive"
CLI_FS_ROOT = "/my-files"
_FILESYSTEM_NS_ERROR = re.compile(r"Path .* not supported|Node not found")


@dataclass(frozen=True)
class UploadResult:
    exit_code: int
    duration_s: float
    stdout: str
    stderr: str

    @property
    def ok(self) -> bool:
        return self.exit_code == 0 and not _FILESYSTEM_NS_ERROR.search(self.stdout)


def map_remote_root(root: str) -> str:
    """/drive-linux-backup → /my-files/drive-linux-backup (CLI filesystem namespace)."""
    root = "/" + root.strip("/")
    return root if root.startswith(CLI_FS_ROOT) else CLI_FS_ROOT + root


def ensure_remote_parent(
    parent: str,
    run_fn: Callable[..., UploadResult] | None = None,
) -> UploadResult | None:
    """Ensure the remote parent chain exists, creating missing folders.

    Block-3 finding: `-d merge` does NOT create the parent — a missing parent
    fails with "Node not found". Walks the mapped path from the remote root
    down, creating one missing level at a time. `filesystem create-folder` on
    an existing folder is NOT idempotent-friendly in output but is verified
    harmless (does not duplicate); we probe with `info` first (QUIRK: prints
    "Node not found" with exit 0 — detection must match stdout, not the code).
    """
    run = run_fn or _cli_run
    parts = [p for p in Path(map_remote_root(parent)).parts if p not in ("/",)]
    # walk from the first level below /my-files that exists; the FS root itself
    # always exists, so start from the first component after it.
    walked = CLI_FS_ROOT
    for part in parts[1:]:  # parts[0] is "my-files"
        candidate = f"{walked}/{part}"
        probe = run([_cli_executable(), "filesystem", "info", candidate])
        if probe.exit_code != 0 or _FILESYSTEM_NS_ERROR.search(probe.stdout):
            created = run([_cli_executable(), "filesystem", "create-folder", walked, part])
            if created.exit_code != 0 or _FILESYSTEM_NS_ERROR.search(created.stdout):
                return created
        walked = candidate
    return None


def _cli_executable() -> str:
    exe = shutil.which(CLI_NAME)
    if exe is None:
        raise FileNotFoundError(f"'{CLI_NAME}' non trovato in PATH (~/.local/bin); CLI non installato?")
    return exe


def _cli_run(argv: list[str]) -> UploadResult:
    """Minimal CLI runner for the helper calls (no timeout needed: fast calls)."""
    start = time.monotonic()
    proc = subprocess.run(  # noqa: S603 — fixed argv, no shell
        argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    return UploadResult(
        exit_code=proc.returncode,
        duration_s=time.monotonic() - start,
        stdout=proc.stdout,
        stderr=proc.stderr,
    )


def build_upload_command(local: str, remote_target: str, cli_name: str | None = None) -> list[str]:
    """`proton-drive filesystem upload <local> <parent> -d merge -f create-new-revision`.

    remote_target = the full remote path the CONTENTS should mirror; the CLI
    uploads the local directory INTO its parent, so the caller passes
    `remote_parent(remote_target)` as the parent argument and the mirror
    materializes at `<parent>/<basename(local)>` = remote_target exactly.
    """
    return [
        cli_name,
        "filesystem",
        "upload",
        local,
        map_remote_root(remote_parent(remote_target)),
        "-d",
        "merge",
        "-f",
        "create-new-revision",
    ]


def remote_parent(target: str) -> str:
    """/a/b/c → /a/b (the containing parent)."""
    p = Path(map_remote_root(target))
    return str(p.parent)


def run_upload(
    local: str,
    remote_target: str,
    cli_name: str | None = None,
    timeout_s: float | None = None,
    on_spawn: Callable[[subprocess.Popen], None] | None = None,
) -> UploadResult:
    """Run one CLI upload with an optional hard timeout (review F.3).

    The upload lands the local directory inside the parent, producing the
    mirror at `remote_target`. Before spawning, the parent chain is ensured
    (block-3 finding: merge does not create parents).

    `on_spawn`, when given, is called with the Popen right after spawn: the
    scheduler registers the child so `stop()` can terminate it on shutdown.
    On timeout the child is killed here (communicate already reaped it) and a
    synthetic failed UploadResult is returned; the scheduler treats it like
    any other failure (backoff + error state).
    """
    cli = cli_name or CLI_NAME
    ensure_remote_parent(remote_parent(remote_target))
    cmd = build_upload_command(local, remote_target, cli)
    executable = shutil.which(cli)
    if executable is None:
        raise FileNotFoundError(f"'{cli}' non trovato in PATH (~/.local/bin); CLI non installato?")
    start = time.monotonic()
    proc = subprocess.Popen(  # noqa: S603 — fixed argv, no shell
        [executable] + cmd[1:],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    if on_spawn is not None:
        on_spawn(proc)
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
        duration = time.monotonic() - start
        return UploadResult(
            exit_code=proc.returncode,
            duration_s=duration,
            stdout=stdout,
            stderr=stderr,
        )
    except subprocess.TimeoutExpired:
        proc.kill()
        stdout, stderr = proc.communicate()
        duration = time.monotonic() - start
        return UploadResult(
            exit_code=-2,
            duration_s=duration,
            stdout=stdout,
            stderr=(stderr or "") + f"\n[drive-linux] killed after timeout {timeout_s}s",
        )
