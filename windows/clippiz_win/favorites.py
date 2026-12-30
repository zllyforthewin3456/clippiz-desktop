"""Persistent favorite-clip markers for the Windows gallery.

Favorites are stored as clips-folder-relative POSIX paths in
``favorites.json`` next to ``config.json``. Writes are atomic and the file is
kept private where the filesystem supports chmod.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Iterable

from . import paths

MAX_KEY_LENGTH = 512


def favorites_file() -> Path:
    return paths.favorites_file()


def _clean_key(item: object) -> str:
    if not isinstance(item, str):
        return ""
    cleaned = item.strip()
    if (
        not cleaned
        or len(cleaned) > MAX_KEY_LENGTH
        or "\x00" in cleaned
        or cleaned.startswith("/")
        or cleaned.startswith("\\")
        or ":" in cleaned
    ):
        return ""
    parts = Path(cleaned).parts
    if not parts or any(part in ("..", ".", "") for part in parts):
        return ""
    return "/".join(parts)


def is_clip_in_root(clip_path: Path | str, clips_dir: Path | str) -> bool:
    try:
        Path(clip_path).resolve().relative_to(Path(clips_dir).resolve())
    except (OSError, ValueError):
        return False
    return True


def clip_key(clip_path: Path | str, clips_dir: Path | str) -> str:
    """Return a stable clips-folder-relative POSIX key, or '' if outside."""
    root = Path(clips_dir)
    target = Path(clip_path)
    try:
        relative = target.resolve().relative_to(root.resolve())
    except (OSError, ValueError):
        return ""
    key = relative.as_posix()
    return _clean_key(key)


def load_favorites(favorites_path: Path | str | None = None) -> set[str]:
    target = Path(favorites_path) if favorites_path is not None else favorites_file()
    try:
        raw = json.loads(target.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return set()
    if not isinstance(raw, list):
        return set()
    result: set[str] = set()
    for item in raw:
        cleaned = _clean_key(item)
        if cleaned:
            result.add(cleaned)
    return result


def save_favorites(
    keys: Iterable[str], favorites_path: Path | str | None = None
) -> bool:
    """Persist favorite clip keys atomically; returns True on success."""
    target = (
        Path(favorites_path) if favorites_path is not None else favorites_file()
    )
    cleaned = sorted({key for key in (_clean_key(k) for k in keys) if key})
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".favorites-", suffix=".json", dir=str(target.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(cleaned, handle, indent=2)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            try:
                os.chmod(tmp_name, 0o600)
            except OSError:
                pass
            os.replace(tmp_name, target)
        finally:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
        return True
    except OSError:
        return False


def prune_missing(
    keys: Iterable[str], clips_dir: Path | str
) -> set[str]:
    """Keep only valid, existing, regular clip files inside *clips_dir*."""
    root = Path(clips_dir)
    keep: set[str] = set()
    for key in keys:
        cleaned = _clean_key(key)
        if not cleaned:
            continue
        candidate = root / cleaned
        try:
            if candidate.is_symlink() or not candidate.is_file():
                continue
            if not is_clip_in_root(candidate, root):
                continue
        except OSError:
            continue
        keep.add(cleaned)
    return keep
