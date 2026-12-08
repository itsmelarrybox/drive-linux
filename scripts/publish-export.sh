#!/bin/bash
# Publish export — sync the PUBLIC subset of this repo to the public GitLab repo.
# WA-4 (processo.md): snapshot export only, NEVER history filtering.
# What is exported is decided HERE, once; the public repo is a faithful
# mirror of this whitelist at HEAD (--delete keeps it exact).
set -eu
cd "$(dirname "$0")/.."

PUB="${PUB_DIR:-$HOME/Workspace/drive-linux-public}"
REMOTE="${PUB_REMOTE:-origin}"

# ---- 1. whitelist (everything else stays private) ----
LIST=(
  drivelinux
  tests
  assets
  scripts
  man
  pyproject.toml
  .gitignore
  .gitlab-ci.yml
  CODING.md
  CONTRIBUTING.md
  README.md
  LICENSE
)
LIST+=(debian-control.in debian-postinst debian-install-files.txt)

WORK=$(mktemp -d)
trap 'rm -rf "$WORK"' EXIT

# ---- 2. extract HEAD content ----
git archive HEAD -- "${LIST[@]}" | tar -x -C "$WORK"

# ---- 3. privacy renames (export-only, never in this repo) ----
grep -rl 'host1' "$WORK" | while read -r f; do
  sed -i 's/host1/host1/g' "$f"
done

# ---- 4. sync into the public clone ----
if [ ! -d "$PUB/.git" ]; then
  git clone "git@gitlab.com:LarryBros/drive-linux.git" "$PUB"
fi
rsync -a --delete "$WORK/" "$PUB/" --exclude .git
cd "$PUB"

# ---- 5. commit snapshot if anything changed ----
SRC_HASH=$(git -C "$(dirname "$0")/.." rev-parse --short HEAD)
if ! git diff --quiet || [ -n "$(git ls-files --others --exclude-standard)" ]; then
  git add -A
  git commit -q -m "chore(export): sync public subset @ ${SRC_HASH} (private repo HEAD)"
fi
git push "$REMOTE" master
echo "OK — public repo at $(git rev-parse --short HEAD), synced from private @ ${SRC_HASH}"
