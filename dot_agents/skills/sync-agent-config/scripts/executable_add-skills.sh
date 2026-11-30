#!/usr/bin/env bash
# Run from a harness's global skills directory (or pass a target directory as $1).
# Creates/updates relative symlinks for all skills in ~/.agents/skills without
# deleting any existing or legacy symlinks.
set -euo pipefail

SRC="${AGENTS_SKILLS_DIR:-$HOME/.agents/skills}"
DEST="${1:-$PWD}"

if [[ ! -d "$SRC" ]]; then
  echo "Source skills directory does not exist: $SRC" >&2
  exit 1
fi

if [[ ! -d "$DEST" ]]; then
  echo "Target skills directory does not exist: $DEST" >&2
  exit 1
fi

SRC="$(realpath "$SRC")"
DEST="$(realpath "$DEST")"

if [[ "$SRC" == "$DEST" ]]; then
  echo "Refusing to run inside the source skills directory: $SRC" >&2
  exit 1
fi

for skill in "$SRC"/*/; do
  [[ -d "$skill" ]] || continue
  name="$(basename "$skill")"
  link="$DEST/$name"
  target="$(realpath --relative-to="$DEST" "$SRC/$name")"

  if [[ -e "$link" && ! -L "$link" ]]; then
    echo "Skipped $name: target already exists and is not a symlink ($link)" >&2
    continue
  fi

  ln -sfn "$target" "$link"
  echo "Linked $name -> $target"
done
