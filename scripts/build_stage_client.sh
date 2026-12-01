#!/usr/bin/env bash
# Build the SyntH Stage client (stage_client/, a Vue 3 app) into the Stage extension package,
# which is what the extension serves (extensions/synth_stage/web/, never committed).
#
#   scripts/build_stage_client.sh
#
# Needs Node 22 and corepack (pnpm); the CI sets both up. The client lives outside
# extensions/ so that its sources and node_modules are not packed into the extension.
set -euo pipefail
root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
dest="$root/extensions/synth_stage"
[ -f "$dest/synth-extension.toml" ] || { echo "$dest is not an extension directory"; exit 1; }
cd "$root/stage_client"
export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
corepack enable
pnpm install --frozen-lockfile
pnpm build
rm -rf "$dest/web"
cp -r dist "$dest/web"
echo "Stage client built into $dest/web"
