#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."

# --pdf: also PDFs and images in the app, with Docling's models and PyTorch (about 1.2 GB in all).
# --vlm [preset]: also PDFs and images with one of Docling's vision-language models (default granite_docling_v2_500m),
# with MLX on a Mac with Apple Silicon, else transformers. The weights of each preset are downloaded once.
usage='Use: npm run setup [-- --pdf] [--vlm [preset]]'
pdf=false
vlm=false
preset=""
while [[ $# -gt 0 ]]; do
  case "$1" in
    --pdf) pdf=true ;;
    --vlm)
      vlm=true
      if [[ $# -gt 1 && "$2" != --* ]]; then
        preset="$2"
        shift
      fi
      ;;
    *) printf 'Unknown option: %s. %s\n' "$1" "$usage" >&2; exit 1 ;;
  esac
  shift
done
# uv sync removes what the chosen groups don't have: keep the models' packages if they are there already.
python=src/backend/.venv/bin/python
installed() {
  [[ -x "$python" ]] && "$python" -c "import importlib.util, sys; sys.exit(importlib.util.find_spec('$1') is None)" 2>/dev/null
}
installed docling_ibm_models && pdf=true
# peft comes only with the group vlm.
keep_vlm=false
installed peft && keep_vlm=true
groups=()
steps=4
if [[ "$pdf" == true ]]; then
  groups+=(--group pdf)
  steps=$((steps + 1))
fi
if [[ "$vlm" == true || "$keep_vlm" == true ]]; then
  groups+=(--group vlm)
fi
if [[ "$vlm" == true ]]; then
  steps=$((steps + 1))
fi
step=4

if ! command -v uv >/dev/null 2>&1; then
  printf 'Install uv as described in README.md and run setup again.\n' >&2
  exit 1
fi

# The backend compiles DocLang's engine (src/backend/pyproject.toml): C++20 and LibXml2. On a Mac, c++ is always there, but
# it only works with the command line tools.
if [[ "$(uname -s)" == Darwin ]]; then
  if ! xcode-select -p >/dev/null 2>&1; then
    printf 'A C++ compiler is needed. Run xcode-select --install, and run setup again.\n' >&2
    exit 1
  fi
elif ! command -v c++ >/dev/null 2>&1; then
  printf 'A C++ compiler and LibXml2 are needed, such as the packages build-essential and libxml2-dev. Install them, and run setup again.\n' >&2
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
  step=$((step + 1))
  printf '\n[%s/%s] Downloading Docling'"'"'s models for PDFs and images (once)...\n' "$step" "$steps"
  (cd src/backend && uv run --no-sync python -m earth_explorer.pdf_models)
fi

if [[ "$vlm" == true ]]; then
  step=$((step + 1))
  printf '\n[%s/%s] Downloading the weights of %s (once)...\n' "$step" "$steps" "${preset:-granite_docling_v2_500m}"
  (cd src/backend && uv run --no-sync python -m earth_explorer.vlm_models ${preset:+"$preset"})
fi

printf '\nSetup complete. Run npm start.\n'
