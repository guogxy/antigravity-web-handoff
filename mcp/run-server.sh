#!/bin/bash
set -eu
script_dir="$(cd "$(dirname "$0")" && pwd -P)"
node_bin="$(command -v node || true)"
if [[ -z "$node_bin" ]]; then
  for candidate in \
    "$HOME/.local/bin/node" \
    /opt/homebrew/bin/node \
    /usr/local/bin/node \
    "$HOME/.volta/bin/node" \
    "$HOME"/.nvm/versions/node/*/bin/node; do
    if [[ -x "$candidate" ]]; then
      node_bin="$candidate"
      break
    fi
  done
fi
if [[ -z "$node_bin" ]]; then
  echo "web-handoff-ui: node binary not found" >&2
  exit 1
fi
exec "$node_bin" "$script_dir/server.mjs" "$@"
