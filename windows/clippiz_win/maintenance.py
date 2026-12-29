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
) -> dict[str, int]:
    """Clean stale hidden temp files, expired trash, orphan thumbnail/cache files."""
    import stat
    from . import trash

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
    try:
        counts["trash"] = trash.prune_trash(30.0, clips_dir=root, now=current)
    except Exception:
        pass
    try:
        clips = _iter_clips(root)
        from . import player_state
        player_state.prune_missing_positions(
            [path for path, _mtime in clips], positions_path
        )
    except Exception:
        pass
    return counts
