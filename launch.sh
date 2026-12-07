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

exec npm start -- "$@"
