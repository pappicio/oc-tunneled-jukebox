#!/bin/sh
# Removes only what this plugin wrote: the menu entry and the page on the touchscreen. Songs and settings stay.
set -u
PLUGIN_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
# shellcheck source=/dev/null
. "$PLUGIN_DIR/scripts/env.sh"
menu remove
echo "Songs and settings kept in $DATA_DIR"
exit 0
