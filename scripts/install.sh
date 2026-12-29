#!/bin/sh
# OC Tunneled Jukebox - run by oc-plugin on the SBC.   install.sh [--update]
set -eu
PLUGIN_DIR="$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)"
# shellcheck source=/dev/null
. "$PLUGIN_DIR/scripts/env.sh"
[ ! -d /usr/data/opencreator ] || { say "ERROR: this is the printer, and this plugin is for the SBC."; exit 1; }
[ "$(id -u)" != 0 ] || { say "ERROR: log in as the normal user (for example pi), not as root."; exit 1; }
"$PYTHON" -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { say "ERROR: Python 3.9 or newer is needed."; exit 1; }

# the songs of the one on the printer, if this one has none: done now, because that one must be removed
COPIED="$("$PYTHON" "$PLUGIN_DIR/app/jukebox.py" --import || true)"
[ -z "$COPIED" ] || say "$COPIED"
sh "$PLUGIN_DIR/scripts/oc-side.sh" only oc-jukebox "OpenCreator Jukebox" 8794 "${1:-}"

say "[1/2] The printer and the SBC: mDNS, API Server, Mode Monitor"
sh "$PLUGIN_DIR/scripts/oc-peer.sh" sbc "${1:-}" || true
say "[2/2] Menu of Mainsail"
menu add
say "Done. Page: http://$MY_NAME:8794/"
