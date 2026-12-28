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
