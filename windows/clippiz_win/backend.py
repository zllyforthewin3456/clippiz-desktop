"""Selects the capture backend for the configured Clippiz capture engine."""
from __future__ import annotations

from typing import Any

from .controller import ObsController
from .native_capture import NativeController


def create_controller(cfg: dict[str, Any]):
    """Return the controller for ``capture_engine`` (built-in by default)."""
    engine = str(cfg.get("capture_engine") or "builtin").strip().lower()
    if engine == "obs":
        return ObsController()
    return NativeController()
