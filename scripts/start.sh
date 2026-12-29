#!/bin/sh
# OC Tunneled Jukebox - loader of the service (Python, standard library)
set -eu
PLUGIN_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
# shellcheck source=/dev/null
. "$PLUGIN_DIR/scripts/env.sh"
exec "$PYTHON" "$PLUGIN_DIR/app/jukebox.py"
