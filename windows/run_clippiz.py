#!/usr/bin/env python3
"""Launcher for the Windows Clippiz app (run from a source checkout)."""
from __future__ import annotations

import os
import sys

HERE = os.path.dirname(os.path.realpath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from clippiz_win.app import main  # noqa: E402

if __name__ == "__main__":
    raise SystemExit(main())
