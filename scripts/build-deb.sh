#!/bin/bash
# Lightweight local .deb build (change ts1-deb-package task 1.3).
# Equivalent to dpkg-buildpackage for this project's needs: no debian/
# scaffolding, direct dpkg-deb --build over a staged root.
# Architecture decision (delivered per diary "Approvazione spec packaging"):
# Architecture: all — pure Python code + assets, no compiled artifacts.
set -eu
cd "$(dirname "$0")/.."
VERSION="$(scripts/derive-version.sh)"
REV=1
PKG="build/deb-root"
OUT="dist"
rm -rf "$PKG" "$OUT"
mkdir -p "$PKG/DEBIAN" "$OUT"

# --- code: python sources under the system dist-packages dir ---
CODE="$PKG/usr/lib/python3/dist-packages/drivelinux"
install -d "$CODE"
# pure python sources (exclude caches)
find drivelinux -name '*.py' -not -path '*__pycache__*' | while read -r f; do
  install -D -m 0644 "$f" "$CODE/${f#drivelinux/}"
done
# package-data copy of icons: repo-layout candidates resolve assets via
# trayapp/icon.py (parents[1]/assets/icons = wheelside candidate) and the
# window app icon via qtapp/__main__.py parents[2] - both hit with this layout:
ASSETS_IN_PKG="$CODE/assets"
mkdir -p "$ASSETS_IN_PKG/icons/app" "$ASSETS_IN_PKG/icons"
cp assets/icons/*.svg "$ASSETS_IN_PKG/icons/"
cp assets/icons/app/* "$ASSETS_IN_PKG/icons/app/"

# --- desktop entry ---
install -D -m 0644 assets/drivelinux-tray.desktop \
  "$PKG/usr/share/applications/drivelinux-tray.desktop"

# --- icons in hicolor (spec packaging requirement) ---
for size in 24x24 48x48 128x128; do
  case $size in 24x24) n=24;; 48x48) n=48;; 128x128) n=128;; esac
  install -D -m 0644 "assets/icons/app/drivelinux-$n.png" \
    "$PKG/usr/share/icons/hicolor/$size/apps/drivelinux.png"
done
install -D -m 0644 assets/icons/app/drivelinux.svg \
  "$PKG/usr/share/icons/hicolor/scalable/apps/drivelinux.svg"
# state icons in hicolor status context (12 SVGs, spec packaging)
for f in assets/icons/*.svg; do
  install -D -m 0644 "$f" \
    "$PKG/usr/share/icons/hicolor/scalable/status/$(basename "$f")"
done

# --- man page (task 4.1) ---
install -D -m 0644 man/drivelinux.1 "$PKG/usr/share/man/man1/drivelinux.1"

# --- control + postinst ---
sed "s/@VERSION@/$VERSION/" debian-control.in > "$PKG/DEBIAN/control"
install -D -m 0755 debian-postinst "$PKG/DEBIAN/postinst"

dpkg-deb --build --root-owner-group "$PKG" \
  "$OUT/drivelinux_${VERSION}-${REV}_all.deb"
echo "Built: $OUT/drivelinux_${VERSION}-${REV}_all.deb"
