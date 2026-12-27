#!/usr/bin/env sh
set -eu

SELF=$(readlink -f -- "$0")
HERE=$(CDPATH= cd -- "$(dirname -- "$SELF")" && pwd)
exec "$HERE/clippiz" "$@"
