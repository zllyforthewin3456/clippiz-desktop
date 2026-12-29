"""Persistent favorite-clip markers for the gallery.

Favorites are stored as paths relative to the clips folder in a small JSON file
under the app-private config directory (mode 0600, atomic writes).
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from . import paths

FAVORITES_FILE = paths.CONFIG_DIR / "favorites.json"


def clip_key(clip_path: Path, clips_dir: Path | None = None) -> str:
    """Return a stable clips-folder-relative POSIX key for *clip_path*."""
    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    target = Path(clip_path)
    try:
        return target.resolve().relative_to(root.resolve()).as_posix()
    except (OSError, ValueError):
        return target.name


def load_favorites() -> set[str]:
    try:
        raw = json.loads(FAVORITES_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return set()
    if not isinstance(raw, list):
        return set()
    result: set[str] = set()
    for item in raw:
        if isinstance(item, str):
            cleaned = item.strip()
            if cleaned and "\x00" not in cleaned and ".." not in Path(cleaned).parts:
                result.add(cleaned)
    return result


def save_favorites(keys: set[str]) -> bool:
    """Persist favorite clip keys atomically; returns True on success."""
    target = FAVORITES_FILE
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".favorites-", suffix=".json", dir=str(target.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(sorted(keys), fh, indent=2)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, target)
        finally:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
        return True
    except OSError:
        return False


def prune_missing(keys: set[str], clips_dir: Path | None = None) -> set[str]:
    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    return {
        key
        for key in keys
        if (root / key).is_file() and not (root / key).is_symlink()
    }


def toggle_favorite(clip_path: Path, clips_dir: Path | None = None) -> tuple[bool, bool]:
    """Toggle *clip_path* and save; returns (is_favorite, saved_ok)."""
    key = clip_key(clip_path, clips_dir)
    keys = load_favorites()
    if key in keys:
        keys.discard(key)
        state = False
    else:
        keys.add(key)
        state = True
    return state, save_favorites(keys)
