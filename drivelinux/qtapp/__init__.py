"""drivelinux.qtapp — Qt configuration window (design.md ②, change us2-qt-config-window).

UI-only package: importing it must never be required by the daemon or the core
test suite (the daemon stays Qt-free). Runtime dependency PySide6 lives in the
`[qt]` extras of pyproject.toml.
"""
