#!/bin/sh
# Derive the package version from pyproject.toml (single source of truth,
# change ts1-deb-package decision 3). Used by scripts/build-deb.sh.
set -e
python3 -c "import tomllib;print(tomllib.load(open('pyproject.toml','rb'))['project']['version'])"
