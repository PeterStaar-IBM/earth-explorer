#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."

if ! command -v uv >/dev/null 2>&1; then
  printf 'Install uv as described in README.md and run setup again.\n' >&2
  exit 1
fi

printf '\n[1/4] Installing npm dependencies from the lockfile...\n'
npm ci

printf '\n[2/4] Verifying Electron and Cesium...\n'
./node_modules/.bin/electron --version
for file in node_modules/cesium/Build/Cesium/{Cesium.js,Widgets/widgets.css}; do
  if [[ ! -f "$file" ]]; then
    printf 'Missing Cesium asset: %s\n' "$file" >&2
    exit 1
  fi
done

printf '\n[3/4] Syncing the Python desktop backend from the lockfile...\n'
uv sync --project src/backend --locked

printf '\n[4/4] Fetching the DocLang viewer...\n'
./src/scripts/fetch-doclang-viewer.sh

printf '\nSetup complete. Run npm start.\n'
