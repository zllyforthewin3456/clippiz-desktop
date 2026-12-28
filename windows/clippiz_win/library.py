"""Clip library helpers for the Windows Clippiz build.

Reuses the shared category/file logic from the main Clippiz package and adds
Windows-friendly clip scanning, metadata probing, and thumbnail extraction.
"""
from __future__ import annotations

import hashlib
import os
import sys
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Iterable, Optional

from . import auto_category, paths, winutil

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC = _REPO_ROOT / "src"
if not getattr(sys, "frozen", False) and _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
try:
    from clippiz import categories as _categories
except ImportError:  # pragma: no cover - helpful error only in broken bundles
    _categories = None  # type: ignore[assignment]

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv", ".ts", ".m4v"}
ALL_CATEGORIES = None
UNCATEGORIZED = ""

_metadata_cache: dict[tuple[str, int, int], Optional[float]] = {}


def _require_categories():
    if _categories is None:
        raise RuntimeError("Shared Clippiz categories module is unavailable")
    return _categories


@dataclass(frozen=True)
class Clip:
    path: Path
    category: str
    size: int
    mtime: float
    duration: Optional[float] = None

    @property
    def name(self) -> str:
        return self.path.name


def list_categories(clips_dir: Path) -> list[str]:
    return _require_categories().list_categories(clips_dir)


def create_category(name: str, clips_dir: Path) -> str:
    return _require_categories().create_category(name, clips_dir)


def rename_category(old_name: str, new_name: str, clips_dir: Path) -> str:
    return _require_categories().rename_category(old_name, new_name, clips_dir)


def delete_category(name: str, clips_dir: Path) -> list[Path]:
    return _require_categories().delete_category(name, clips_dir)


def move_clip(clip_path: Path, category: Optional[str], clips_dir: Path) -> Path:
    return _require_categories().move_clip(clip_path, category, clips_dir)


def organize_saved_clip(
    clip_path: Path,
    clips_dir: Path,
    process_name: str,
    window_title: str,
    *,
    enabled: bool = True,
) -> Path:
    """Move a freshly saved OBS clip into a foreground game/app category.

    Returns the final path (original path when disabled, not applicable, or
    if the file is outside the configured clips folder).
    """
    source = Path(clip_path)
    root = Path(clips_dir)
    if not enabled:
        return source
    try:
        if source.is_symlink() or not source.is_file():
            return source
        resolved_source = source.resolve()
        resolved_root = root.resolve()
        if not resolved_source.is_relative_to(resolved_root):
            return source
    except (OSError, ValueError):
        return source
    category = auto_category.category_name_for_process(
        process_name, window_title
    )
    if not category:
        return source
    try:
        root.mkdir(parents=True, exist_ok=True)
        target_dir = root / category
        if target_dir.is_symlink():
            return source
        if not target_dir.is_dir():
            try:
                create_category(category, root)
            except FileExistsError:
                pass
        if not target_dir.is_dir() or target_dir.is_symlink():
            return source
        return move_clip(source, category, root)
    except (OSError, ValueError, FileExistsError):
        return source


def _is_video(path: Path) -> bool:
    try:
        return (
            not path.is_symlink()
            and path.is_file()
            and path.suffix.lower() in VIDEO_EXTENSIONS
        )
    except OSError:
        return False


def _duration_for(path: Path, stat: os.stat_result) -> Optional[float]:
    key = (str(path), int(stat.st_mtime_ns), int(stat.st_size))
    if key in _metadata_cache:
        return _metadata_cache[key]
    duration = probe_duration(path)
    _metadata_cache[key] = duration
    return duration


def probe_duration(path: Path) -> Optional[float]:
    ffmpeg_exe = winutil.find_ffmpeg_executable()
    ffprobe_path = winutil.find_sibling_tool(ffmpeg_exe, "ffprobe")
    if ffprobe_path is None:
        return None
    ffprobe = str(ffprobe_path)
    try:
        result = winutil.run_hidden(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            timeout=6.0,
        )
    except (OSError, Exception):
        return None
    if result.returncode != 0:
        return None
    lines = [line.strip() for line in (result.stdout or "").splitlines() if line.strip()]
    if not lines:
        return None
    try:
        value = float(lines[0])
    except ValueError:
        return None
    if value < 0 or value != value:
        return None
    return value


def scan_clips(
    clips_dir: Path,
    category: Optional[str] = ALL_CATEGORIES,
    *,
    include_metadata: bool = True,
) -> list[Clip]:
    root = Path(clips_dir)
    if not root.is_dir():
        return []
    clips: list[Clip] = []
    folders: list[tuple[Path, str]] = [(root, UNCATEGORIZED)]
    if category is ALL_CATEGORIES:
        for name in list_categories(root):
            folders.append((root / name, name))
    elif category == UNCATEGORIZED:
        folders = [(root, UNCATEGORIZED)]
    elif category:
        if (root / str(category)).is_dir() and not (root / str(category)).is_symlink():
            folders = [(root / str(category), str(category))]

    for folder, cat in folders:
        try:
            entries: Iterable[Path] = list(folder.iterdir())
        except OSError:
            continue
        for entry in entries:
            if not _is_video(entry):
                continue
            try:
                st = entry.stat()
            except OSError:
                continue
            if st.st_size <= 0:
                continue
            duration = _duration_for(entry, st) if include_metadata else None
            clips.append(
                Clip(
                    path=entry,
                    category=cat,
                    size=int(st.st_size),
                    mtime=float(st.st_mtime),
                    duration=duration,
                )
            )
    clips.sort(key=lambda c: (-c.mtime, str(c.path).casefold()))
    return clips


def clips_signature(clips_dir: Path, category: Optional[str] = ALL_CATEGORIES) -> tuple:
    """Cheap signature to decide when the gallery needs rescanning."""
    root = Path(clips_dir)
    if not root.is_dir():
        return (str(root), category, ())
    items: list[tuple[str, int, int]] = []
    try:
        root_stat = (str(root), int(root.stat().st_mtime_ns))
    except OSError:
        root_stat = (str(root), 0)
    for clip in scan_clips(clips_dir, category, include_metadata=False):
        try:
            st = clip.path.stat()
            items.append((str(clip.path), int(st.st_mtime_ns), int(st.st_size)))
        except OSError:
            continue
    # Include category directory mtimes so empty/new folders trigger a refresh.
    try:
        folders = [(str(root), root_stat[1])]
        for name in list_categories(root):
            folder = root / name
            try:
                folders.append((str(folder), int(folder.stat().st_mtime_ns)))
            except OSError:
                pass
        return (str(root), category, tuple(sorted(folders)), tuple(items))
    except OSError:
        return (str(root), category, tuple(items))


def thumbnail_path(
    clip_path: Path,
    thumbs_dir: Path,
    *,
    width: int = 320,
    timeout: float = 10.0,
) -> Optional[Path]:
    path = Path(clip_path)
    try:
        st = path.stat()
    except OSError:
        return None
    key_data = f"{path.resolve()}|{st.st_mtime_ns}|{st.st_size}|{width}"
    key = hashlib.sha1(key_data.encode("utf-8")).hexdigest()
    target = Path(thumbs_dir) / f"{key}.jpg"
    if target.is_file() and target.stat().st_size > 0:
        return target
    ffmpeg_path = winutil.find_ffmpeg_executable()
    if ffmpeg_path is None:
        return None
    ffmpeg = str(ffmpeg_path)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    tmp = target.with_name(f".{ target.stem }.tmp.jpg")
    try:
        result = winutil.run_hidden(
            [
                ffmpeg,
                "-y",
                "-loglevel",
                "error",
                "-i",
                str(path),
                "-frames:v",
                "1",
                "-vf",
                f"scale={int(width)}:-2",
                str(tmp),
            ],
            timeout=timeout,
        )
        if result.returncode != 0 or not tmp.is_file() or tmp.stat().st_size <= 0:
            return None
        os.replace(tmp, target)
        return target
    except Exception:
        return None
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


def delete_clip(clip_path: Path, clips_dir: Path) -> None:
    """Delete one clip from inside *clips_dir* (never folders or outside paths)."""
    root = Path(clips_dir).resolve()
    target = Path(clip_path)
    try:
        resolved = target.resolve()
    except OSError as exc:
        raise FileNotFoundError(f"Clip not found: {target}") from exc
    if resolved == root or root not in resolved.parents:
        raise ValueError("Refusing to delete a file outside the clips folder")
    if not resolved.is_file() or resolved.suffix.lower() not in VIDEO_EXTENSIONS:
        raise FileNotFoundError(f"Clip not found: {target}")
    resolved.unlink()


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "--:--"
    total = max(0, int(round(float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_size(num_bytes: int) -> str:
    size = float(max(0, num_bytes))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if size < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(size)} B"
            return f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} TB"


def format_date(timestamp: float) -> str:
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


def clear_metadata_cache() -> None:
    _metadata_cache.clear()
