"""Small persistent state for the built-in clip player.

Only per-clip resume positions live here. They are kept in a private JSON file
under the app's config directory (owner-only, atomic writes) so a player window
can resume where the user left off across opens and restarts.
"""

from __future__ import annotations

import json
import logging
import math
import os
import tempfile
import threading
from pathlib import Path
from typing import Any

from . import paths

log = logging.getLogger("clippiz.player")

POSITIONS_FILENAME = "player_positions.json"
MAX_POSITIONS = 500

# Positions very close to either end are not worth resuming from.
RESUME_START_THRESHOLD = 1.0
RESUME_END_THRESHOLD = 1.5

_lock = threading.RLock()


def positions_file() -> Path:
    """Path of the resume-position store (inside the private config dir)."""
    return paths.CONFIG_DIR / POSITIONS_FILENAME


def clip_key(clip_path: Any) -> str:
    """Stable map key for one clip path."""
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


def _read_positions_unlocked() -> dict[str, float]:
    path = positions_file()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return {}
    if not isinstance(raw, dict):
        return {}
    positions: dict[str, float] = {}
    for key, value in raw.items():
        if not isinstance(key, str) or isinstance(value, bool):
            continue
        try:
            position = float(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(position) and position >= 0.0:
            positions[key] = position
    return positions


def _write_positions_unlocked(positions: dict[str, float]) -> None:
    directory = positions_file().parent
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    target = directory / POSITIONS_FILENAME
    fd, tmp_name = tempfile.mkstemp(
        prefix=".player_positions-", suffix=".tmp", dir=str(directory)
    )
    try:
        try:
            os.fchmod(fd, 0o600)
        except OSError:
            pass
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(positions, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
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


def load_positions() -> dict[str, float]:
    """Load all saved resume positions; corrupt/missing files yield ``{}``."""
    with _lock:
        return _read_positions_unlocked()


def save_position(clip_path: Any, seconds: Any) -> bool:
    """Persist one clip's resume position atomically (mode 0600)."""
    try:
        position = float(seconds)
    except (TypeError, ValueError, OverflowError):
        return False
    if not math.isfinite(position) or position < 0.0:
        return False
    key = clip_key(clip_path)
    with _lock:
        positions = _read_positions_unlocked()
        positions.pop(key, None)
        positions[key] = position
        if len(positions) > MAX_POSITIONS:
            for old_key in list(positions)[: len(positions) - MAX_POSITIONS]:
                positions.pop(old_key, None)
        try:
            _write_positions_unlocked(positions)
        except OSError as exc:
            log.warning("Could not save player position: %s", exc)
            return False
    return True


def clear_position(clip_path: Any) -> bool:
    """Remove one clip's saved resume position."""
    key = clip_key(clip_path)
    with _lock:
        positions = _read_positions_unlocked()
        if key not in positions:
            return True
        positions.pop(key, None)
        try:
            _write_positions_unlocked(positions)
        except OSError as exc:
            log.warning("Could not clear player position: %s", exc)
            return False
    return True


def get_position(clip_path: Any) -> float:
    """Return the raw saved position for a clip (0.0 when absent)."""
    return load_positions().get(clip_key(clip_path), 0.0)


def resume_position_for(clip_path: Any, duration: Any) -> float:
    """Return the saved position if resuming makes sense for this clip."""
    return resume_position(get_position(clip_path), duration)
