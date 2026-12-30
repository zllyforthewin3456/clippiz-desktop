"""Clip categories stored as one-level subfolders of ``clips/``.

Clips directly inside ``clips/`` are uncategorized. Category names are folder
names (validated to stay inside ``clips/``); moving a clip moves its file and
never overwrites an existing clip (a numeric suffix is added if needed).
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any, Optional

from . import paths, safe_fs

CLIP_EXTENSIONS = (".mp4", ".mkv", ".mov", ".webm")
MAX_CATEGORY_NAME = 48
MAX_STYLE_ENTRIES = 200
_RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}
_WINDOWS_INVALID_CATEGORY_CHARS = set('<>:"|?*')

# Curated palette/icon names keep category metadata safe for CSS and icons.
CATEGORY_COLORS = (
    ("blue", "Blue", "#2f69ad"),
    ("green", "Green", "#2e9e5b"),
    ("red", "Red", "#c94848"),
    ("orange", "Orange", "#d9822b"),
    ("purple", "Purple", "#8a5cd1"),
    ("pink", "Pink", "#c75b9b"),
    ("teal", "Teal", "#2b9c9c"),
    ("gray", "Gray", "#6b7a8f"),
)
CATEGORY_COLOR_HEX = {key: value for key, _label, value in CATEGORY_COLORS}
CATEGORY_COLOR_LABELS = {key: label for key, label, _value in CATEGORY_COLORS}
CATEGORY_ICONS = (
    ("folder", "Folder", "folder-symbolic"),
    ("star", "Star", "starred-symbolic"),
    ("video", "Video", "video-x-generic-symbolic"),
    ("game", "Game", "applications-games-symbolic"),
    ("favorite", "Favorite", "emblem-favorite-symbolic"),
    ("record", "Recording", "media-record-symbolic"),
    ("flag", "Flag", "flag-symbolic"),
    ("important", "Important", "emblem-important-symbolic"),
    ("bookmark", "Bookmark", "user-bookmarks-symbolic"),
    ("music", "Music", "audio-x-generic-symbolic"),
)
CATEGORY_ICON_NAMES = {key: icon for key, _label, icon in CATEGORY_ICONS}
CATEGORY_ICON_LABELS = {key: label for key, label, _icon in CATEGORY_ICONS}
DEFAULT_CATEGORY_COLOR = "blue"
DEFAULT_CATEGORY_ICON = "folder"


def meta_file() -> Path:
    """Path of the per-install category color/icon metadata file."""
    return paths.CONFIG_DIR / "category_meta.json"


def _valid_color(value: object) -> str:
    return value if isinstance(value, str) and value in CATEGORY_COLOR_HEX else ""


def _valid_icon(value: object) -> str:
    return value if isinstance(value, str) and value in CATEGORY_ICON_NAMES else ""


def category_style(
    meta: dict[str, dict[str, str]], name: str
) -> tuple[str, str]:
    """Return (color_key, icon_key) for *name* with safe defaults."""
    entry = meta.get(name) if isinstance(meta, dict) else None
    if not isinstance(entry, dict):
        return DEFAULT_CATEGORY_COLOR, DEFAULT_CATEGORY_ICON
    return (
        _valid_color(entry.get("color")) or DEFAULT_CATEGORY_COLOR,
        _valid_icon(entry.get("icon")) or DEFAULT_CATEGORY_ICON,
    )


def category_icon_name(icon_key: str) -> str:
    return CATEGORY_ICON_NAMES.get(icon_key, "folder-symbolic")


def _clean_meta(raw: object) -> dict[str, dict[str, str]]:
    if not isinstance(raw, dict):
        return {}
    cleaned: dict[str, dict[str, str]] = {}
    for name, entry in raw.items():
        if len(cleaned) >= MAX_STYLE_ENTRIES:
            break
        try:
            clean_name = validate_category_name(name)
        except ValueError:
            continue
        if not isinstance(entry, dict):
            continue
        item: dict[str, str] = {}
        color = _valid_color(entry.get("color"))
        icon = _valid_icon(entry.get("icon"))
        if color:
            item["color"] = color
        if icon:
            item["icon"] = icon
        if item:
            cleaned[clean_name] = item
    return cleaned


def load_category_meta(
    meta_path: Optional[Path] = None,
) -> dict[str, dict[str, str]]:
    """Load category colors/icons; invalid entries are ignored."""
    path = Path(meta_path) if meta_path is not None else meta_file()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {}
    return _clean_meta(raw)


def save_category_meta(
    meta: dict[str, dict[str, str]],
    meta_path: Optional[Path] = None,
) -> bool:
    """Persist category styles atomically (mode 0600); True on success."""
    path = Path(meta_path) if meta_path is not None else meta_file()
    cleaned = _clean_meta(meta)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".category-meta-", suffix=".json", dir=str(path.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(cleaned, fh, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_name, 0o600)
            os.replace(tmp_name, path)
        finally:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
        return True
    except OSError:
        return False


def set_category_meta(
    name: str,
    color: str = "",
    icon: str = "",
    meta_path: Optional[Path] = None,
) -> bool:
    """Set (or clear when both empty) one category's color/icon."""
    cleaned_name = validate_category_name(name)
    clean_color = _valid_color(color)
    clean_icon = _valid_icon(icon)
    if color and not clean_color:
        raise ValueError(f"Unknown category color: {color!r}")
    if icon and not clean_icon:
        raise ValueError(f"Unknown category icon: {icon!r}")
    path = Path(meta_path) if meta_path is not None else meta_file()
    meta = load_category_meta(path)
    if not clean_color and not clean_icon:
        meta.pop(cleaned_name, None)
    else:
        entry: dict[str, str] = {}
        if clean_color:
            entry["color"] = clean_color
        if clean_icon:
            entry["icon"] = clean_icon
        meta[cleaned_name] = entry
    return save_category_meta(meta, path)


def prune_category_meta(
    valid_names: Optional[set[str]] = None,
    clips_dir: Optional[Path] = None,
    meta_path: Optional[Path] = None,
) -> list[str]:
    """Remove stored color/icon styles for categories no longer on disk.

    Returns the sorted list of removed category names. Does not write the meta
    file when nothing needs pruning.
    """
    if valid_names is None:
        valid_names = set(list_categories(clips_dir))
    path = Path(meta_path) if meta_path is not None else meta_file()
    meta = load_category_meta(path)
    stale = sorted(name for name in meta if name not in valid_names)
    if not stale:
        return []
    for name in stale:
        meta.pop(name, None)
    if not save_category_meta(meta, path):
        return []
    return stale


def delete_category_meta(
    name: str, meta_path: Optional[Path] = None
) -> bool:
    cleaned_name = validate_category_name(name)
    path = Path(meta_path) if meta_path is not None else meta_file()
    meta = load_category_meta(path)
    if cleaned_name in meta:
        meta.pop(cleaned_name, None)
        return save_category_meta(meta, path)
    return True


def rename_category_meta(
    old_name: str, new_name: str, meta_path: Optional[Path] = None
) -> bool:
    old_clean = validate_category_name(old_name)
    new_clean = validate_category_name(new_name)
    path = Path(meta_path) if meta_path is not None else meta_file()
    meta = load_category_meta(path)
    if old_clean not in meta:
        return True
    meta[new_clean] = meta.pop(old_clean)
    return save_category_meta(meta, path)


def clips_root(clips_dir: Optional[Path] = None) -> Path:
    return Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR


def validate_category_name(name: object, *, windows_safe: bool = False) -> str:
    """Return a clean category name or raise ValueError with a readable reason.

    ``windows_safe`` enables Windows filesystem restrictions (reserved device
    names, trailing dots/spaces, and characters illegal on NTFS). The Windows
    frontend passes it explicitly so Linux category names such as ``A:B`` stay
    compatible with existing libraries.
    """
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
    if windows_safe:
        if any(ch in _WINDOWS_INVALID_CATEGORY_CHARS for ch in cleaned):
            raise ValueError('Category name cannot contain < > : " | ? *')
        if cleaned.endswith((" ", ".")):
            raise ValueError("Category name cannot end with a space or dot")
        if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
            raise ValueError("Category name cannot contain control characters")
        if cleaned.split(".", 1)[0].strip().upper() in _RESERVED_WINDOWS_NAMES:
            raise ValueError("Category name is reserved on Windows")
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


def category_dir(
    name: str, clips_dir: Optional[Path] = None, *, windows_safe: bool = False
) -> Path:
    return clips_root(clips_dir) / validate_category_name(name, windows_safe=windows_safe)


def create_category(
    name: object, clips_dir: Optional[Path] = None, *, windows_safe: bool = False
) -> str:
    """Create a new category folder and return its clean name."""
    cleaned = validate_category_name(name, windows_safe=windows_safe)
    root = clips_root(clips_dir)
    root.mkdir(parents=True, exist_ok=True)
    target = root / cleaned
    if target.exists() or target.is_symlink():
        raise FileExistsError(f"Category '{cleaned}' already exists")
    target.mkdir()
    return cleaned


def rename_category(
    old_name: str,
    new_name: str,
    clips_dir: Optional[Path] = None,
    *,
    windows_safe: bool = False,
) -> str:
    """Rename a category folder; clips inside keep their filenames."""
    old_clean = validate_category_name(old_name, windows_safe=windows_safe)
    new_clean = validate_category_name(new_name, windows_safe=windows_safe)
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


def prune_empty_categories(clips_dir: Optional[Path] = None) -> list[str]:
    """Remove empty top-level category folders (never symlinks/hidden dirs)."""
    root = clips_root(clips_dir)
    try:
        entries = list(root.iterdir())
    except OSError:
        return []
    removed: list[str] = []
    for entry in entries:
        try:
            if entry.is_symlink() or not entry.is_dir() or entry.name.startswith("."):
                continue
            validate_category_name(entry.name)
            if any(entry.iterdir()):
                continue
            entry.rmdir()
            removed.append(entry.name)
        except (OSError, ValueError):
            continue
    return sorted(removed, key=str.casefold)


def delete_category_with_map(
    name: str,
    clips_dir: Optional[Path] = None,
    *,
    windows_safe: bool = False,
) -> dict[Path, Path]:
    """Delete a category and return ``{old_path: new_path}`` for its clips.

    Clips are never deleted here. Collisions use the same `` (2)`` suffix as
    :func:`move_clip`. Non-file entries (subfolders/symlinks) are refused so
    nothing unexpected is removed.
    """
    cleaned = validate_category_name(name, windows_safe=windows_safe)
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
    moved: dict[Path, Path] = {}
    for entry in entries:
        moved[entry] = move_clip(entry, None, clips_dir=root)
    folder.rmdir()
    return moved


def delete_category(
    name: str,
    clips_dir: Optional[Path] = None,
    *,
    windows_safe: bool = False,
) -> list[Path]:
    """Delete a category folder, moving any clips inside to Uncategorized."""
    return list(
        delete_category_with_map(
            name, clips_dir, windows_safe=windows_safe
        ).values()
    )


def import_clip(
    source_path: Path | str,
    category: Optional[str] = None,
    clips_dir: Optional[Path] = None,
    *,
    move: bool = False,
    windows_safe: bool = False,
) -> Path:
    """Copy an external video clip into clips/ (or a category) safely.

    Symlinked sources, non-video files, missing categories and symlinked
    category folders are rejected. Existing files are never overwritten.
    """
    source = Path(source_path)
    if source.is_symlink():
        raise ValueError(f"Clip cannot be a symlink: {source.name}")
    if not source.is_file():
        raise FileNotFoundError(f"Clip not found: {source}")
    if source.suffix.lower() not in CLIP_EXTENSIONS:
        raise ValueError("Only MP4, MKV, MOV and WebM clips can be imported")
    root = clips_root(clips_dir)
    if category is None or str(category).strip() == "":
        dest_dir = root
    else:
        cleaned = validate_category_name(category, windows_safe=windows_safe)
        dest_dir = root / cleaned
        if dest_dir.is_symlink() or not dest_dir.is_dir():
            raise FileNotFoundError(f"Category '{cleaned}' does not exist")
    root.mkdir(parents=True, exist_ok=True)
    if move:
        return safe_fs.move_no_replace(source, dest_dir)
    return safe_fs.copy_no_replace(source, dest_dir)


def move_clip(
    clip_path: Path,
    category: Optional[str],
    clips_dir: Optional[Path] = None,
    *,
    windows_safe: bool = False,
) -> Path:
    """Move *clip_path* into *category* (None/empty = uncategorized).

    Returns the clip's (possibly new) path. Missing categories raise
    FileNotFoundError; name collisions get a `` (2)`` style suffix so an
    existing clip is never overwritten.
    """
    root = clips_root(clips_dir)
    source = Path(clip_path)
    if source.is_symlink() or not source.is_file():
        raise FileNotFoundError(f"Clip not found: {source}")
    if category is None or str(category).strip() == "":
        dest_dir = root
    else:
        cleaned = validate_category_name(category, windows_safe=windows_safe)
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
    return safe_fs.move_no_replace(source, dest_dir)
