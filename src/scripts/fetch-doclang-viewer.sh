#!/usr/bin/env bash
# Fetches the DocLang viewer (https://github.com/doclang-project/viewer, Apache 2.0) at a fixed commit,
# and copies what the Library needs into vendor/doclang-viewer/. Git checks the commit by its id.
# Left out: the samples, and the OCR, which downloads a model from a CDN.
set -euo pipefail

COMMIT="4eccf162f5fe40b0bb69005d94b8d57875e0b604"
REPOSITORY="https://github.com/doclang-project/viewer.git"

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
target="vendor/doclang-viewer"
if [[ -f "$target/COMMIT" && "$(cat "$target/COMMIT")" == "$COMMIT" ]]; then
  cp src/frontend/renderer/viewer/doclang-viewer-config.js "$target/config.js"
  printf 'The DocLang viewer is up to date.\n'
  exit 0
fi

work="$(mktemp -d)"
trap 'mv "$work" "$work-done" 2>/dev/null || true' EXIT
git -C "$work" init -q
git -C "$work" fetch -q --depth 1 "$REPOSITORY" "$COMMIT"
git -C "$work" checkout -q FETCH_HEAD
if [[ "$(git -C "$work" rev-parse HEAD)" != "$COMMIT" ]]; then
  printf 'The DocLang viewer is not at commit %s.\n' "$COMMIT" >&2
  exit 1
fi

fresh="$target.new"
if [[ -e "$fresh" ]]; then mv "$fresh" "$fresh.$(date +%s)"; fi
mkdir -p "$fresh/assets"
cp -R "$work"/{index.html,viewer.js,viewer.css,demo-data.js,tokenizer.js,validator-worker.mjs,manifest.webmanifest,LICENSE,schema,vendor} "$fresh/"
cp "$work"/assets/{doclang_v3_sail.svg,favicon.ico,favicon-16x16.png,favicon-32x32.png,icon-192.png,icon-512.png,tokenizer-std.json,tokenizer-std-ext-added.json} "$fresh/assets/"
cp src/frontend/renderer/viewer/doclang-viewer-config.js "$fresh/config.js"

# The app is a file:// page, whose origin is "null", and postMessage refuses "null" as a target. The viewer then
# answers its host, which it already knows by its window, with "*". Stops if the viewer's code is not as expected.
python3 - "$fresh/viewer.js" <<'PATCH'
import sys
from pathlib import Path

path = Path(sys.argv[1])
code = path.read_text(encoding="utf-8")
changes = [
    ("hostLink = { window: host, origin: event.origin };",
     'hostLink = { window: host, origin: event.origin === "null" ? "*" : event.origin };'),
    ('host.postMessage({ type: "doclang-viewer:ready", api: HOST_API_VERSION }, event.origin);',
     'host.postMessage({ type: "doclang-viewer:ready", api: HOST_API_VERSION }, hostLink.origin);'),
]
for old, new in changes:
    if code.count(old) != 1:
        sys.exit(f"The DocLang viewer changed; update the patch in fetch-doclang-viewer.sh: {old}")
    code = code.replace(old, new)
path.write_text(code, encoding="utf-8")
PATCH
printf '%s\n' "$COMMIT" > "$fresh/COMMIT"

# An older copy is moved aside, not deleted.
if [[ -e "$target" ]]; then mv "$target" "$target.old.$(date +%s)"; fi
mv "$fresh" "$target"
printf 'Fetched the DocLang viewer at %s.\n' "${COMMIT:0:7}"
