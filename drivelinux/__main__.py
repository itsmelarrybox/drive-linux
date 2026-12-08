"""Demone di backup drive-linux: interpreta il package quando lanciato con ``python -m``."""

from .daemon import main

if __name__ == "__main__":
    raise SystemExit(main())
