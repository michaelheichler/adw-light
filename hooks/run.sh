#!/bin/sh
set -eu
root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
python=$("$root/hooks/resolve-python.sh" "$(cat "$root/.python-version")") || exit 2
export CLAUDE_PLUGIN_ROOT="$root"
export PLUGIN_ROOT="${PLUGIN_ROOT:-$root}"
exec "$python" -I -S -B "$root/adw_light.py" "$@" --state-dir "${ADW_STATE_ROOT:-$HOME/.adw-lite/state}"
