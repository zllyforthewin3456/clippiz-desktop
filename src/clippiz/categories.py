"""Clip categories stored as one-level subfolders of ``clips/``.

Clips directly inside ``clips/`` are uncategorized. Category names are folder
names (validated to stay inside ``clips/``); moving a clip moves its file and
never overwrites an existing clip (a numeric suffix is added if needed).
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Optional

from . import paths

MAX_CATEGORY_NAME = 48


def clips_root(clips_dir: Optional[Path] = None) -> Path:
    return Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR


def validate_category_name(name: object) -> str:
    """Return a clean category name or raise ValueError with a readable reason."""
    if not isinstance(name, str):
        raise ValueError("Category name must be text")
    cleaned = name.strip()
    if not cleaned:
        raise ValueError("Category name cannot be empty")
    if len(cleaned) > MAX_CATEGORY_NAME:
        raise ValueError(
            f"Category name is too long (maximum {MAX_CATEGORY_NAME} characters)"
        )
    if cleaned in (".", "..") or cleaned.startswith("."):
        raise ValueError("Category name cannot start with a dot or be . or ..")
    if "/" in cleaned or "\\" in cleaned or "\0" in cleaned:
        raise ValueError("Category name cannot contain / or \\")
    if any(ord(ch) < 32 for ch in cleaned):
        raise ValueError("Category name cannot contain control characters")
    return cleaned


def list_categories(clips_dir: Optional[Path] = None) -> list[str]:
    """Return sorted category folder names under the clips directory."""
    root = clips_root(clips_dir)
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
    names: list[str] = []
    for entry in entries:
        try:
            if entry.is_symlink() or not entry.is_dir():
                continue
        except OSError:
            continue
        try:
            names.append(validate_category_name(entry.name))
        except ValueError:
            continue
    return sorted(names, key=str.casefold)


def category_dir(name: str, clips_dir: Optional[Path] = None) -> Path:
    return clips_root(clips_dir) / validate_category_name(name)


def create_category(name: object, clips_dir: Optional[Path] = None) -> str:
    """Create a new category folder and return its clean name."""
    cleaned = validate_category_name(name)
    root = clips_root(clips_dir)
    root.mkdir(parents=True, exist_ok=True)
    target = root / cleaned
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"Category '{cleaned}' already exists")
    target.mkdir()
    return cleaned


def rename_category(
    old_name: str, new_name: str, clips_dir: Optional[Path] = None
) -> str:
    """Rename a category folder; clips inside keep their filenames."""
    old_clean = validate_category_name(old_name)
    new_clean = validate_category_name(new_name)
    root = clips_root(clips_dir)
    source = root / old_clean
    if source.is_symlink() or not source.is_dir():
        raise FileNotFoundError(f"Category '{old_clean}' does not exist")
    if new_clean == old_clean:
        return old_clean
    dest = root / new_clean
    if dest.exists() or dest.is_symlink():
        raise FileExistsError(f"Category '{new_clean}' already exists")
    source.rename(dest)
    return new_clean


def delete_category(
    name: str, clips_dir: Optional[Path] = None
) -> list[Path]:
    """Delete a category folder, moving any clips inside to Uncategorized.

    Clips are never deleted here. Collisions use the same `` (2)`` suffix as
    :func:`move_clip`. Non-file entries (subfolders/symlinks) are refused so
    nothing unexpected is removed. Returns the list of clips' new paths.
    """
    cleaned = validate_category_name(name)
    root = clips_root(clips_dir)
    folder = root / cleaned
    if folder.is_symlink() or not folder.is_dir():
        raise FileNotFoundError(f"Category '{cleaned}' does not exist")
    entries = list(folder.iterdir())
    bad = [entry.name for entry in entries if entry.is_symlink() or not entry.is_file()]
    if bad:
        raise ValueError(
            f"Category '{cleaned}' contains non-file items: {', '.join(sorted(bad)[:5])}"
        )
    moved: list[Path] = []
    for entry in entries:
        moved.append(move_clip(entry, None, clips_dir=root))
    folder.rmdir()
    return moved


def move_clip(
    clip_path: Path, category: Optional[str], clips_dir: Optional[Path] = None
) -> Path:
    """Move *clip_path* into *category* (None/empty = uncategorized).

    Returns the clip's (possibly new) path. Missing categories raise
    FileNotFoundError; name collisions get a `` (2)`` style suffix so an
    existing clip is never overwritten.
    """
    root = clips_root(clips_dir)
    source = Path(clip_path)
    if not source.is_file():
        raise FileNotFoundError(f"Clip not found: {source}")
    if category is None or str(category).strip() == "":
        dest_dir = root
    else:
        cleaned = validate_category_name(category)
        dest_dir = root / cleaned
        if dest_dir.is_symlink() or not dest_dir.is_dir():
            raise FileNotFoundError(f"Category '{cleaned}' does not exist")
    root.mkdir(parents=True, exist_ok=True)
    try:
        if source.parent.resolve() == dest_dir.resolve():
            return source
    except OSError:
        if source.parent == dest_dir:
            return source
    dest = dest_dir / source.name
    if dest.exists() or dest.is_symlink():
        stem = source.stem
        suffix = source.suffix
        number = 2
        while True:
            candidate = dest_dir / f"{stem} ({number}){suffix}"
            if not candidate.exists() and not candidate.is_symlink():
                dest = candidate
                break
            number += 1
    shutil.move(str(source), str(dest))
    return dest
