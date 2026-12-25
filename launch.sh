#!/usr/bin/env bash
set -euo pipefail

cd -- "$(dirname -- "${BASH_SOURCE[0]}")"

platform="$(uname -s | tr '[:upper:]' '[:lower:]')"
arch="$(uname -m)"
case "$arch" in
  x86_64) arch=x64 ;;
  aarch64) arch=arm64 ;;
esac

node_bin="$PWD/.tools/node-v$(<.node-version)-$platform-$arch/bin"
if [[ -x "$PWD/.tools/uv" ]]; then
  export PATH="$PWD/.tools:$PATH"
fi
if [[ -x "$node_bin/node" && -x "$node_bin/npm" ]]; then
  export PATH="$node_bin:$PATH"
fi

# Only one Earth Explorer at a time can use the same data. If another one does, offer to close it.
# app.lock has the process id of the backend that holds the data; the app that started it is a few processes up.
home="${EARTH_EXPLORER_HOME:-$PWD/.local}"
close_other() {
  local backend command app="" pid answer
  backend="$(head -n 1 "$home/app.lock" 2>/dev/null | tr -dc '0-9' || true)"
  [[ -n "$backend" ]] || return 0
  command="$(ps -o command= -p "$backend" 2>/dev/null)" || return 0
  [[ "$command" == *earth_explorer* ]] || return 0
  if [[ "$command" == *earth_explorer.store* ]]; then
    printf 'The trash command (process %s) uses the data in %s. Wait for it to finish.\n' "$backend" "$home" >&2
    exit 1
  fi
  pid="$backend"
  for _ in 1 2 3 4 5; do
    pid="$(ps -o ppid= -p "$pid" 2>/dev/null | tr -d ' ' || true)"
    [[ -n "$pid" && "$pid" != 1 ]] || break
    if [[ "$(ps -o command= -p "$pid" 2>/dev/null || true)" == *[Ee]lectron* ]]; then
      app="$pid"
      break
    fi
  done

  printf 'Another Earth Explorer (process %s) uses the data in %s.\n' "${app:-$backend}" "$home"
  if [[ ! -t 0 ]]; then
    printf 'Close it first, or run this in a terminal to close it from here.\n' >&2
    exit 1
  fi
  read -r -p 'Close it and start this one? [y/N] ' answer || answer=""
  if [[ ! "$answer" =~ ^[Yy] ]]; then
    printf 'Not started.\n'
    exit 0
  fi

  # The app writes what its sessions still have, then stops its backend. The data is free when the backend ends.
  kill -TERM "${app:-$backend}" 2>/dev/null || true
  for step in $(seq 1 150); do
    kill -0 "$backend" 2>/dev/null || { printf 'Closed.\n'; return 0; }
    # A backend whose app is gone, such as after a crash of the app, is stopped too.
    if [[ "$step" == 50 && -n "$app" ]] && ! kill -0 "$app" 2>/dev/null; then
      kill -TERM "$backend" 2>/dev/null || true
    fi
    sleep 0.1
  done
  printf 'It did not close within 15 seconds. Close its window, or stop process %s.\n' "${app:-$backend}" >&2
  exit 1
}
close_other

exec npm start -- "$@"
