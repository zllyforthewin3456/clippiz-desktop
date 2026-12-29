"""Storage maintenance: clip retention and disk-space warnings.

Retention only touches regular clip files directly in ``clips/`` or in a
one-level category folder. Symlinks and arbitrary folders are never removed.
"""
from __future__ import annotations

import os
import shutil
import stat
import time
from pathlib import Path
from typing import Optional

from . import config, paths

CLIP_EXTENSIONS = (".mp4", ".mkv", ".mov", ".webm")


def _iter_clips(clips_dir: Path) -> list[tuple[Path, float]]:
    root = Path(clips_dir)
    if not root.is_dir():
        return []
    entries: list[tuple[Path, float]] = []

    def add_folder(folder: Path) -> None:
        try:
            children = list(folder.iterdir())
        except OSError:
            return
        for child in children:
            try:
                if child.is_symlink() or not child.is_file():
                    continue
                if child.suffix.lower() not in CLIP_EXTENSIONS:
                    continue
                st = child.stat()
            except OSError:
                continue
            if st.st_size <= 0:
                continue
            entries.append((child, float(st.st_mtime)))

    add_folder(root)
    try:
        folders = list(root.iterdir())
    except OSError:
        folders = []
    for folder in folders:
        try:
            if (
                folder.is_symlink()
                or not folder.is_dir()
                or folder.name.startswith(".")
            ):
                continue
        except OSError:
            continue
        add_folder(folder)
    return entries


def preview_retention(
    cfg: Optional[dict] = None,
    clips_dir: Optional[Path] = None,
    *,
    now: Optional[float] = None,
) -> list[Path]:
    """Return clips that retention/max-clip rules would delete (no deletion)."""
    cfg = cfg if cfg is not None else config.load_config()
    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    try:
        retention_days = int(cfg.get("retention_days") or 0)
    except (TypeError, ValueError):
        retention_days = 0
    try:
        max_clips = int(cfg.get("max_clips") or 0)
    except (TypeError, ValueError):
        max_clips = 0
    if retention_days <= 0 and max_clips <= 0:
        return []
    entries = _iter_clips(root)
    if not entries:
        return []
    current = time.time() if now is None else float(now)
    to_delete: dict[str, Path] = {}
    if retention_days > 0:
        cutoff = current - retention_days * 86400
        for path, mtime in entries:
            if mtime < cutoff:
                to_delete[str(path)] = path
    if max_clips > 0:
        remaining = [(p, m) for p, m in entries if str(p) not in to_delete]
        if len(remaining) > max_clips:
            remaining.sort(key=lambda item: (item[1], item[0].name.casefold()), reverse=True)
            for path, _mtime in remaining[max_clips:]:
                to_delete[str(path)] = path
    return sorted(to_delete.values(), key=lambda p: str(p))


def enforce_retention(
    cfg: Optional[dict] = None,
    clips_dir: Optional[Path] = None,
    *,
    now: Optional[float] = None,
) -> list[Path]:
    """Delete clips beyond retention/max-clip limits. Returns deleted paths."""
    deleted: list[Path] = []
    for path in preview_retention(cfg, clips_dir, now=now):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            path.unlink()
            deleted.append(path)
        except OSError:
            continue
    return deleted


def cleanup_stale_temp_files(
    clips_dir: Optional[Path] = None,
    *,
    max_age_seconds: float = 3600.0,
    now: Optional[float] = None,
) -> list[Path]:
    """Remove abandoned hidden temp files left by interrupted clip operations.

    Only regular files named like Clippiz's own ``.trim-*``, ``.merge-*`` and
    ``.frame-*`` temporaries in the clips root or one-level categories are
    removed, and only when older than *max_age_seconds*.
    """
    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    try:
        if root.is_symlink() or not root.is_dir():
            return []
    except OSError:
        return []
    current = time.time() if now is None else float(now)
    try:
        cutoff_age = max(0.0, float(max_age_seconds))
    except (TypeError, ValueError):
        cutoff_age = 3600.0
    prefixes = (".trim-", ".merge-", ".frame-")
    folders: list[Path] = [root]
    try:
        children = list(root.iterdir())
    except OSError:
        children = []
    for entry in children:
        try:
            if entry.is_symlink() or not entry.is_dir() or entry.name.startswith("."):
                continue
        except OSError:
            continue
        folders.append(entry)
    removed: list[Path] = []
    for folder in folders:
        try:
            entries = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not entry.name.startswith(prefixes):
                continue
            try:
                st = os.lstat(entry)
            except OSError:
                continue
            if not stat.S_ISREG(st.st_mode):
                continue
            if current - st.st_mtime < cutoff_age:
                continue
            try:
                entry.unlink()
                removed.append(entry)
            except OSError:
                continue
    return removed


def library_usage(clips_dir: Optional[Path] = None) -> dict[str, int]:
    """Return clip count, total clip bytes and free bytes for the library."""
    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    entries = _iter_clips(root)
    total_size = 0
    for _path, _mtime in entries:
        try:
            total_size += int(_path.stat().st_size)
        except OSError:
            pass
    usage = disk_space(root)
    return {
        "clips": len(entries),
        "total_size": total_size,
        "free_bytes": int(usage.free) if usage is not None else -1,
    }


def disk_space(clips_dir: Optional[Path] = None) -> Optional[shutil._ntuple_diskusage]:
    """Return shutil.disk_usage for the clips folder (or nearest parent)."""
    target = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    probe = target
    try:
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        return shutil.disk_usage(str(probe))
    except OSError:
        return None


def disk_space_warning(
    cfg: Optional[dict] = None, clips_dir: Optional[Path] = None
) -> Optional[str]:
    """Return a human-readable low-disk warning, or None when space is fine."""
    cfg = cfg if cfg is not None else config.load_config()
    try:
        threshold_gb = int(cfg.get("min_free_space_gb") or 0)
    except (TypeError, ValueError):
        threshold_gb = 0
    if threshold_gb <= 0:
        return None
    usage = disk_space(clips_dir)
    if usage is None:
        return None
    free_gb = usage.free / (1024 ** 3)
    if free_gb < threshold_gb:
        return (
            f"Low disk space: {free_gb:.1f} GB free "
            f"(warning below {threshold_gb} GB)"
        )
    return None


def safe_cleanup(
    *, clips_dir: Optional[Path] = None, trash_days: float = 30.0
) -> dict[str, object]:
    """Run all safe housekeeping tasks and return removed-item summary."""
    from . import categories, clip_meta, favorites, player_state, share, trash

    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    removed_temps = cleanup_stale_temp_files(root)
    removed_shares = share.prune_share_cache()
    removed_trash = trash.prune_trash(trash_days, clips_dir=root)
    pruned_categories = categories.prune_category_meta(clips_dir=root)
    removed_empty = categories.prune_empty_categories(root)
    if removed_empty:
        extra_styles = categories.prune_category_meta(clips_dir=root)
        pruned_categories = sorted(set(pruned_categories) | set(extra_styles))
    entries: list[tuple[Path, os.stat_result]] = []
    try:
        for entry in root.iterdir():
            try:
                st = os.lstat(entry)
            except OSError:
                continue
            if stat.S_ISREG(st.st_mode):
                entries.append((entry, st))
            elif stat.S_ISDIR(st.st_mode) and not entry.name.startswith("."):
                try:
                    children = list(entry.iterdir())
                except OSError:
                    continue
                for child in children:
                    try:
                        cst = os.lstat(child)
                    except OSError:
                        continue
                    if stat.S_ISREG(cst.st_mode):
                        entries.append((child, cst))
    except OSError:
        entries = []
    clip_paths = [path for path, _st in entries]
    pruned_positions = player_state.prune_missing_positions(clip_paths)
    entry_keys = {(str(path), st.st_mtime_ns, st.st_size) for path, st in entries}
    valid_thumbs = {
        clip_meta.thumbnail_cache_name(path, st.st_mtime_ns, st.st_size)
        for path, st in entries
    }
    pruned_thumbnails = clip_meta.prune_thumbnail_cache(valid_thumbs, paths.THUMB_DIR)
    pruned_durations = clip_meta.prune_duration_cache(entry_keys)
    fav_before = favorites.load_favorites()
    fav_after = favorites.prune_missing(fav_before, root)
    pruned_favorites = sorted(fav_before - fav_after)
    if pruned_favorites:
        favorites.save_favorites(fav_after)
    result = {
        "temp_files": [str(path) for path in removed_temps],
        "share_cache": [str(path) for path in removed_shares],
        "trash_expired": removed_trash,
        "category_styles": pruned_categories,
        "empty_categories": removed_empty,
        "player_positions": pruned_positions,
        "thumbnails": pruned_thumbnails,
        "duration_entries": pruned_durations,
        "favorites": pruned_favorites,
    }
    result["total_removed"] = (
        len(removed_temps)
        + len(removed_shares)
        + removed_trash
        + len(pruned_categories)
        + len(removed_empty)
        + len(pruned_positions)
        + pruned_thumbnails
        + pruned_durations
        + len(pruned_favorites)
    )
    return result
