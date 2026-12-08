"""Systray runtime diagnostics (change ts1-deb-package, spec systray ADDED
requirement "Diagnostica al posto della morte silenziosa").

At tray startup the `proton-drive` binary is checked on the PATH (shutil.which,
WA-3 compatible: it never invokes the CLI). When missing, the process exits
with a dedicated exit code and a single readable stderr message naming the
binary and the official download link - instead of dying silently.
"""

from __future__ import annotations

import shutil
from typing import Callable

from drivelinux.invoker import CLI_NAME

CLI_MISSING_EXIT_CODE = 4  # distinct from 2 (PySide6 missing) and 3 (single instance)
CLI_DOWNLOAD_URL = "https://proton.me/download/drive/cli"


def check_cli_available(
    cli_name: str = CLI_NAME,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> bool:
    """True if the CLI binary is reachable on the PATH."""
    return which_fn(cli_name) is not None


def cli_missing_message(cli_name: str = CLI_NAME) -> str:
    """Readable stderr message: binary name + official download link."""
    return (
        f"ERROR: '{cli_name}' (Proton Drive CLI) not found in PATH. "
        f"The systray cannot start without it. "
        f"Download: {CLI_DOWNLOAD_URL}"
    )
