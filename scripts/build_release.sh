#!/usr/bin/env bash
# Build the assets of a rolling release: one zip per extension plus the signed catalog.
#
#   SYNTH_CORE=~/gits/Synthetic_Heart scripts/build_release.sh [OUTPUT_DIR]
#
# The extensions' sources are in this repository (extensions/), each one self-contained.
# The packer (core/extensions) is in the SyntH repository, checked out at
# SYNTH_CORE. The output directory (default: dist/) is exactly what the release carries:
#   scarlet-raine-<name>.zip   one package per extension (its version is in its manifest)
#   synth-repo.json       the catalog: every package with its SHA-256, size and platform
#   synth-repo.json.sig   the catalog's Ed25519 signature
# The signing key is SYNTH_PUBLISHER_KEY_FILE (default ~/.config/synth/publisher.key); a
# build without it is not signed, and SyntH refuses an unsigned catalog from this repository.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
CORE="${SYNTH_CORE:?set SYNTH_CORE to a checkout of the SyntH repository}"
OUT="${1:-$ROOT/dist}"
# The name of this repository's catalog and of its packages (scarlet-raine-<name>.zip).
NAME="scarlet-raine"
KEY="${SYNTH_PUBLISHER_KEY_FILE:-$HOME/.config/synth/publisher.key}"

# What is published: every extension in extensions/. Nothing here names an extension. A repository
# that is not the official one has no default install: SyntH refuses it, so there is no list of it.
EXTENSIONS=()
for manifest in "$ROOT"/extensions/*/synth-extension.toml; do
  [ -f "$manifest" ] && EXTENSIONS+=("$(basename "$(dirname "$manifest")")")
done
[ ${#EXTENSIONS[@]} -gt 0 ] || { echo "no extension in $ROOT/extensions"; exit 1; }

# An extension that has files to build says how in its own build.sh (listed in its .packignore).
for name in "${EXTENSIONS[@]}"; do
  if [ -x "$ROOT/extensions/$name/build.sh" ]; then
    echo "building $name"
    "$ROOT/extensions/$name/build.sh"
  fi
done

sources=()
for name in "${EXTENSIONS[@]}"; do
  sources+=("$ROOT/extensions/$name")
done

sign=()
if [ -f "$KEY" ]; then
  sign=(--sign "$KEY")
else
  echo "WARNING: no publisher key at $KEY: the catalog will NOT be signed"
fi

# The packer needs only these libraries, not SyntH's own dependencies (Pillow shrinks a
# skin's preview that is bigger than a catalog picture may be). Python 3.12
# is the version SyntH's image runs: packages with native code are tagged with it.
run() {
  PYTHONPATH="$CORE" uv run --no-project --python 3.12 \
    --with cryptography --with packaging --with httpx --with pillow python "$@"
}

rm -rf "$OUT"
run -m core.extensions.cli release "${sources[@]}" --out "$OUT" --name "$NAME" \
  "${sign[@]}"

if [ ${#sign[@]} -gt 0 ]; then
  run "$ROOT/scripts/verify_release.py" "$OUT" "$ROOT/public.key"
fi
