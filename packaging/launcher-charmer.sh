#!/bin/sh
set -eu
# Keep the logical path through install/current for session callbacks after an update.
root=$(CDPATH='' cd -L "$(dirname "$0")/.." && pwd -L)
CHARMER_LAUNCHER=$root/bin/charmer
TERMINFO_DIRS=${TERMINFO_DIRS:-}:$root/runtime/python/share/terminfo
export CHARMER_LAUNCHER TERMINFO_DIRS
exec "$root/runtime/python/bin/python3" -I -B -m charmer "$@"
