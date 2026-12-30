"""Storage retention and low-disk warnings for the Windows Clippiz build.

Only regular clip files directly in ``clips_dir`` or one level deep inside a
real category folder are considered. Symlinks, folders, hidden folders and
non-video files are never touched.
"""
from __future__ import annotations

import os
import shutil
import time
from pathlib import Path
from typing import Any, Optional

CLIP_EXTENSIONS = (
    ".mp4",
    ".mkv",
    ".mov",
    ".webm",
    ".avi",
    ".flv",
    ".ts",
    ".m4v",
)


def _iter_clips(clips_dir: Path) -> list[tuple[Path, float]]:
    root = Path(clips_dir)
    if root.is_symlink() or not root.is_dir():
        return []
    entries: list[tuple[Path, float]] = []

    def add_folder(folder: Path) -> None:
        try:
            if folder.is_symlink() or not folder.is_dir():
                return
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


def enforce_retention(
    cfg: dict[str, Any],
    clips_dir: Path | str,
    *,
    now: Optional[float] = None,
) -> list[Path]:
    """Delete clips beyond retention/max-clip limits. Returns deleted paths."""
    root = Path(clips_dir)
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
        remaining = [
            (path, mtime)
            for path, mtime in entries
            if str(path) not in to_delete
        ]
        if len(remaining) > max_clips:
            remaining.sort(
                key=lambda item: (item[1], item[0].name.casefold()),
                reverse=True,
            )
            for path, _mtime in remaining[max_clips:]:
                to_delete[str(path)] = path

    root_resolved = root.resolve()
    deleted: list[Path] = []
    for path in sorted(to_delete.values(), key=lambda item: str(item)):
        try:
            if path.is_symlink() or not path.is_file():
                continue
            resolved = path.resolve()
            if root_resolved not in resolved.parents:
                continue
            relative = resolved.relative_to(root_resolved)
            if len(relative.parts) > 2:
                continue
            path.unlink()
            deleted.append(path)
        except (OSError, ValueError):
            continue
    return deleted


def disk_space(clips_dir: Path | str):
    """Return shutil.disk_usage for the clips folder (or nearest parent)."""
    target = Path(clips_dir)
    probe = target
    try:
        while not probe.exists() and probe.parent != probe:
            probe = probe.parent
        return shutil.disk_usage(str(probe))
    except OSError:
        return None


def disk_space_warning(
    cfg: dict[str, Any], clips_dir: Path | str
) -> Optional[str]:
    """Return a human-readable low-disk warning, or None when space is fine."""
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


def preview_retention(
    cfg: dict[str, Any],
    clips_dir: Path | str,
    *,
    now: Optional[float] = None,
) -> list[Path]:
    """Return clips that retention/max-count rules would delete without deleting."""
    root = Path(clips_dir)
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
        remaining = [
            (path, mtime) for path, mtime in entries if str(path) not in to_delete
        ]
        if len(remaining) > max_clips:
            remaining.sort(key=lambda item: (item[1], item[0].name.casefold()), reverse=True)
            for path, _mtime in remaining[max_clips:]:
                to_delete[str(path)] = path
    return sorted(to_delete.values(), key=lambda p: str(p))


def library_usage(clips_dir: Path | str) -> dict[str, int]:
    root = Path(clips_dir)
    entries = _iter_clips(root)
    total_size = 0
    for path, _mtime in entries:
        try:
            total_size += int(path.stat().st_size)
        except OSError:
            pass
    usage = disk_space(root)
    return {
        "clips": len(entries),
        "total_size": total_size,
        "free_bytes": int(usage.free) if usage is not None else -1,
    }


def safe_cleanup(
    clips_dir: Path | str,
    *,
    max_temp_age_seconds: float = 3600.0,
    now: Optional[float] = None,
    positions_path: Optional[Path | str] = None,
    category_meta_path: Optional[Path | str] = None,
    favorites_path: Optional[Path | str] = None,
    share_dir: Optional[Path | str] = None,
    thumbs_dir: Optional[Path | str] = None,
) -> dict[str, int]:
    """Run safe housekeeping: temp files, share cache, trash, metadata/caches."""
    import hashlib
    import stat
    from . import favorites, library, paths, player_state, share, trash

    root = Path(clips_dir)
    counts = {"temp_files": 0, "trash": 0}
    try:
        if root.is_symlink() or not root.is_dir():
            return counts
    except OSError:
        return counts
    current = time.time() if now is None else float(now)
    cutoff = current - max(0.0, float(max_temp_age_seconds))
    prefixes = (".trim-", ".merge-", ".frame-", ".import-", ".clippiz-")
    folders = [root]
    try:
        for child in root.iterdir():
            if child.is_symlink() or not child.is_dir() or child.name.startswith("."):
                continue
            folders.append(child)
    except OSError:
        pass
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
                if not stat.S_ISREG(st.st_mode) or current - st.st_mtime < float(max_temp_age_seconds):
                    continue
                entry.unlink()
                counts["temp_files"] += 1
            except OSError:
                continue
    counts["share_files"] = 0
    if share_dir is not None:
        try:
            counts["share_files"] = len(
                share.prune_share_cache(Path(share_dir))
            )
        except Exception:
            counts["share_files"] = 0
    try:
        counts["trash"] = trash.prune_trash(30.0, clips_dir=root, now=current)
    except Exception:
        counts["trash"] = 0

    # Prune stale category styles, then remove empty category folders and
    # their now-orphaned style entries (matches Linux safe_cleanup).
    counts["category_styles"] = 0
    counts["empty_categories"] = 0
    try:
        shared_categories = library._require_categories()
        removed_styles: list[str] = []
        if category_meta_path is not None:
            meta_path = Path(category_meta_path)
            valid_categories = set(library.list_categories(root))
            removed_styles = shared_categories.prune_category_meta(
                valid_names=valid_categories,
                clips_dir=root,
                meta_path=meta_path,
            )
        removed_empty = shared_categories.prune_empty_categories(root)
        counts["empty_categories"] = len(removed_empty)
        if removed_empty and category_meta_path is not None:
            remaining = set(library.list_categories(root))
            removed_styles = sorted(
                set(removed_styles)
                | set(
                    shared_categories.prune_category_meta(
                        valid_names=remaining,
                        clips_dir=root,
                        meta_path=Path(category_meta_path),
                    )
                )
            )
        counts["category_styles"] = len(removed_styles)
    except Exception:
        pass

    entries = _iter_clips(root)
    clip_paths = [path for path, _mtime in entries]
    counts["positions"] = 0
    if positions_path is not None:
        try:
            counts["positions"] = len(
                player_state.prune_missing_positions(clip_paths, positions_path)
            )
        except Exception:
            counts["positions"] = 0

    # Orphan thumbnail JPEGs.
    counts["thumbnails"] = 0
    if thumbs_dir is not None:
        valid_thumbs: set[str] = set()
        for clip_path, _mtime in entries:
            try:
                st = clip_path.stat()
                key_data = (
                    f"{clip_path.resolve()}|{st.st_mtime_ns}|{st.st_size}|320"
                )
                valid_thumbs.add(
                    hashlib.sha1(key_data.encode("utf-8")).hexdigest() + ".jpg"
                )
            except OSError:
                continue
        thumb_folder = Path(thumbs_dir)
        try:
            if not thumb_folder.is_symlink() and thumb_folder.is_dir():
                for entry in list(thumb_folder.iterdir()):
                    try:
                        if (
                            entry.is_symlink()
                            or not entry.is_file()
                            or entry.suffix.lower() != ".jpg"
                        ):
                            continue
                        if entry.name in valid_thumbs:
                            continue
                        entry.unlink()
                        counts["thumbnails"] += 1
                    except OSError:
                        continue
        except OSError:
            pass

    # Missing favorites entries.
    counts["favorites"] = 0
    if favorites_path is not None:
        try:
            fav_path = Path(favorites_path)
            fav_before = favorites.load_favorites(fav_path)
            fav_after = favorites.prune_missing(fav_before, root)
            pruned = sorted(fav_before - fav_after)
            if pruned:
                favorites.save_favorites(fav_after, fav_path)
            counts["favorites"] = len(pruned)
        except Exception:
            pass
    return counts
