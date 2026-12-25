#!/usr/bin/env bash
# Moves the data of the layout before .local/ out of the way, once (docs/data.md):
#   assets/ and sessions/         -> <home>/_legacy/<date>/   (kept as they are; the app no longer reads them)
#   models.yaml and services.yaml -> <home>/config/            (settings, same format, still used)
# <home> is .local/ in the repository, or EARTH_EXPLORER_HOME. The old data is looked for at the top of the
# repository, or in the folder given as the first argument. Nothing is deleted, and nothing is overwritten.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/../.."
source_dir="${1:-$PWD}"
home="${EARTH_EXPLORER_HOME:-$PWD/.local}"
if [[ "$home" != /* ]]; then
  printf 'EARTH_EXPLORER_HOME must be an absolute path, not %s.\n' "$home" >&2
  exit 1
fi

# A running app would go on writing in the old folders, or in the new ones.
if pgrep -f -- "-m (earth_explorer|backend)\.main" >/dev/null 2>&1 \
  || { [[ -e "$home/app.lock" ]] && lsof -t -- "$home/app.lock" >/dev/null 2>&1; }; then
  printf 'Close Earth Explorer first.\n' >&2
  exit 1
fi

legacy="$home/_legacy/$(date +%Y-%m-%d)"
planned=()
for name in assets sessions; do
  if [[ -e "$source_dir/$name" ]]; then
    if [[ -e "$legacy/$name" ]]; then
      printf '%s already exists. Move it away first.\n' "$legacy/$name" >&2
      exit 1
    fi
    planned+=("$source_dir/$name|$legacy/$name")
  fi
done
for name in models.yaml services.yaml; do
  if [[ -e "$source_dir/$name" ]]; then
    if [[ -e "$home/config/$name" ]]; then
      printf '%s already exists. Compare it with %s by hand.\n' "$home/config/$name" "$source_dir/$name" >&2
      exit 1
    fi
    planned+=("$source_dir/$name|$home/config/$name")
  fi
done
if [[ ${#planned[@]} -eq 0 ]]; then
  printf 'There is no old data in %s.\n' "$source_dir"
  exit 0
fi

umask 077
mkdir -p "$home/config" "$legacy"
chmod 700 "$home" "$home/config" "$home/_legacy" "$legacy"
for move in "${planned[@]}"; do
  from="${move%%|*}"
  to="${move#*|}"
  mv -n -- "$from" "$to"
  if [[ -e "$from" ]]; then
    printf 'Could not move %s.\n' "$from" >&2
    exit 1
  fi
  if [[ "$to" == *.yaml ]]; then
    chmod 600 "$to"
  fi
  printf 'Moved %s to %s\n' "$from" "$to"
done
