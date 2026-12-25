#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."

# --pdf: also PDFs and images in the app, with Docling's models and PyTorch (about 1.5 GB in all).
pdf=false
for argument in "$@"; do
  case "$argument" in
    --pdf) pdf=true ;;
    *) printf 'Unknown option: %s. Use: npm run setup [-- --pdf]\n' "$argument" >&2; exit 1 ;;
  esac
done
# uv sync removes what the chosen groups don't have: keep the models' packages if they are there already.
python=src/backend/.venv/bin/python
if [[ -x "$python" ]] && "$python" -c 'import importlib.util, sys; sys.exit(importlib.util.find_spec("docling_ibm_models") is None)' 2>/dev/null; then
  pdf=true
fi
groups=()
steps=4
if [[ "$pdf" == true ]]; then
  groups=(--group pdf)
  steps=5
fi

if ! command -v uv >/dev/null 2>&1; then
  printf 'Install uv as described in README.md and run setup again.\n' >&2
  exit 1
fi

printf '\n[1/%s] Installing npm dependencies from the lockfile...\n' "$steps"
npm ci

printf '\n[2/%s] Verifying Electron and Cesium...\n' "$steps"
./node_modules/.bin/electron --version
for file in node_modules/cesium/Build/Cesium/{Cesium.js,Widgets/widgets.css}; do
  if [[ ! -f "$file" ]]; then
    printf 'Missing Cesium asset: %s\n' "$file" >&2
    exit 1
  fi
done

printf '\n[3/%s] Syncing the Python desktop backend from the lockfile...\n' "$steps"
uv sync --project src/backend --locked ${groups[@]+"${groups[@]}"}

printf '\n[4/%s] Fetching the DocLang viewer...\n' "$steps"
./src/scripts/fetch-doclang-viewer.sh

if [[ "$pdf" == true ]]; then
  printf '\n[5/5] Downloading Docling'"'"'s models for PDFs and images (once)...\n'
  (cd src/backend && uv run --no-sync python -m earth_explorer.pdf_models)
fi

printf '\nSetup complete. Run npm start.\n'
