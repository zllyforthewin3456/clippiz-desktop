#!/usr/bin/env bash
# Run the Clippiz test-suite.  All test data lives under tests/tmp and is
# isolated via CLIPPIZ_ROOT; the real app data and ~/.config/niri are
# never modified.
set -euo pipefail
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE"
mkdir -p tests/tmp
export PYTHONPATH="$HERE/src${PYTHONPATH:+:$PYTHONPATH}"
export CLIPPIZ_NO_AUTOSTART=1
exec python3 -m unittest discover -s tests -p 'test_*.py' -v "$@"
