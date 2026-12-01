#!/usr/bin/env bash
# Build the Stage client (client/, a Vue 3 app) into web/, which is what this extension serves.
# web/ is not committed; the release build runs this when web/index.html is missing.
# Needs Node 22 and corepack (pnpm); the CI sets both up. client/ and this script are listed in
# .packignore: they are not packed.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$here/client"
export PLAYWRIGHT_SKIP_BROWSER_DOWNLOAD=1
corepack enable
pnpm install --frozen-lockfile
pnpm build
rm -rf "$here/web"
cp -r dist "$here/web"
echo "Stage client built into $here/web"
