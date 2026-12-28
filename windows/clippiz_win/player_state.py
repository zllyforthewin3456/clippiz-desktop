"""Per-clip resume positions for the Windows built-in clip player.

Positions live in a private atomic JSON file under the Windows app data folder
(``%LOCALAPPDATA%\\Clippiz\\player_positions.json`` by default). The store is
bounded, validates finite non-negative values, ignores positions near the start
or end of a clip, and is cleared when a clip plays to its natural end.
"""
from __future__ import annotations

import json
import math
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

POSITIONS_FILENAME = "player_positions.json"
MAX_POSITIONS = 500
RESUME_START_THRESHOLD = 1.0
RESUME_END_THRESHOLD = 1.5

_lock = threading.RLock()


def _default_path() -> Path:
    from . import paths

    return paths.player_positions_file()


def _resolve_path(positions_path: Path | str | None) -> Path:
    return Path(positions_path) if positions_path is not None else _default_path()


def positions_file(positions_path: Path | str | None = None) -> Path:
    return _resolve_path(positions_path)


def clip_key(clip_path: Any) -> str:
    return str(Path(clip_path))


def resume_position(
    saved: Any,
    duration: Any,
    *,
    start_threshold: float = RESUME_START_THRESHOLD,
    end_threshold: float = RESUME_END_THRESHOLD,
) -> float:
    """Return a resumable saved position, or 0.0 if it is not meaningful."""
    try:
        position = float(saved)
        length = float(duration)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not (math.isfinite(position) and math.isfinite(length)):
        return 0.0
    if position <= start_threshold or length <= 0.0:
        return 0.0
    if position >= length - end_threshold:
        return 0.0
    return max(0.0, position)


def _read_positions_unlocked(target: Path) -> dict[str, float]:
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    positions: dict[str, float] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or not key or isinstance(value, bool):
            continue
        try:
            position = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(position) and position >= 0.0:
            positions[key] = position
    return positions


def _write_positions_unlocked(target: Path, positions: dict[str, float]) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".player_positions-", suffix=".tmp", dir=str(target.parent)
    )
    try:
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump(positions, handle, indent=2, sort_keys=True)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_name, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def load_positions(positions_path: Path | str | None = None) -> dict[str, float]:
    target = _resolve_path(positions_path)
    with _lock:
        return _read_positions_unlocked(target)


def save_position(
    clip_path: Any, seconds: Any, positions_path: Path | str | None = None
) -> bool:
    try:
        position = float(seconds)
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isfinite(position) or position < 0.0:
        return False
    target = _resolve_path(positions_path)
    key = clip_key(clip_path)
    with _lock:
        positions = _read_positions_unlocked(target)
        positions.pop(key, None)
        positions[key] = position
        if len(positions) > MAX_POSITIONS:
            for old_key in list(positions)[: len(positions) - MAX_POSITIONS]:
                positions.pop(old_key, None)
        try:
            _write_positions_unlocked(target, positions)
        except OSError:
            return False
    return True


def clear_position(
    clip_path: Any, positions_path: Path | str | None = None
) -> bool:
    target = _resolve_path(positions_path)
    key = clip_key(clip_path)
    with _lock:
        positions = _read_positions_unlocked(target)
        if key not in positions:
            return True
        positions.pop(key, None)
        try:
            _write_positions_unlocked(target, positions)
        except OSError:
            return False
    return True


def get_position(
    clip_path: Any, positions_path: Path | str | None = None
) -> float:
    return load_positions(positions_path).get(clip_key(clip_path), 0.0)


def resume_position_for(
    clip_path: Any,
    duration: Any,
    positions_path: Path | str | None = None,
) -> float:
    return resume_position(
        get_position(clip_path, positions_path), duration
    )
