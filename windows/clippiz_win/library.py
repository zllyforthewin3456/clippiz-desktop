"""Clip library helpers for the Windows Clippiz build.

Reuses the shared category/file logic from the main Clippiz package and adds
Windows-friendly clip scanning, metadata probing, and thumbnail extraction.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import stat
import sys
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime
import time
from pathlib import Path
from typing import Any, Iterable, Optional

from . import auto_category, paths, winutil

_REPO_ROOT = Path(__file__).resolve().parents[2]
_SRC = _REPO_ROOT / "src"
if not getattr(sys, "frozen", False) and _SRC.is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))
try:
    from clippiz import categories as _categories
    from clippiz import frame as _shared_frame
    from clippiz import merge as _shared_merge
    from clippiz import safe_fs as _safe_fs
    from clippiz import trim as _shared_trim
except ImportError:  # pragma: no cover - helpful error only in broken bundles
    _categories = None  # type: ignore[assignment]
    _shared_frame = None  # type: ignore[assignment]
    _shared_merge = None  # type: ignore[assignment]
    _safe_fs = None  # type: ignore[assignment]
    _shared_trim = None  # type: ignore[assignment]

VIDEO_EXTENSIONS = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".flv", ".ts", ".m4v"}
ALL_CATEGORIES = None
UNCATEGORIZED = ""
SORT_MODES = (
    "newest",
    "oldest",
    "name_asc",
    "name_desc",
    "largest",
    "smallest",
    "longest",
    "shortest",
)
_RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}

_metadata_cache: dict[tuple[str, int, int], Optional[float]] = {}
_fps_cache: dict[tuple[str, int, int], Optional[float]] = {}
_metadata_disk_loaded = False
_metadata_lock = threading.RLock()


def _require_categories():
    if _categories is None:
        raise RuntimeError("Shared Clippiz categories module is unavailable")
    return _categories


def _require_safe_fs():
    if _safe_fs is None:
        raise RuntimeError("Shared Clippiz safe_fs module is unavailable")
    return _safe_fs


def _require_trim():
    if _shared_trim is None:
        raise RuntimeError("Shared Clippiz trim module is unavailable")
    return _shared_trim


def _require_frame():
    if _shared_frame is None:
        raise RuntimeError("Shared Clippiz frame module is unavailable")
    return _shared_frame


def _require_merge():
    if _shared_merge is None:
        raise RuntimeError("Shared Clippiz merge module is unavailable")
    return _shared_merge


def merge_output_name(first_clip: Path) -> str:
    return _require_merge().output_name(first_clip)


def merge_clips(
    clip_paths: list[Path],
    *,
    output_dir: Optional[Path] = None,
    timeout: float = 900.0,
    run_command=None,
) -> Path:
    """Merge clips with the shared FFmpeg merge implementation."""
    module = _require_merge()
    runner = run_command or winutil.run_hidden

    def ffprobe_finder(_configured: str):
        ffmpeg = winutil.find_ffmpeg_executable()
        return winutil.find_sibling_tool(ffmpeg, "ffprobe")

    return module.merge_clips(
        clip_paths,
        output_dir=output_dir,
        timeout=timeout,
        ffmpeg_finder=winutil.find_ffmpeg_executable,
        ffprobe_finder=ffprobe_finder,
        run_command=runner,
    )


def _category_meta_path(meta_path: Optional[Path]) -> Path:
    # Shared categories.py defaults to the Linux package paths module; on
    # Windows metadata belongs beside config.json in %LOCALAPPDATA%\Clippiz.
    return Path(meta_path) if meta_path is not None else paths.category_meta_file()


def load_category_meta(meta_path: Optional[Path] = None):
    return _require_categories().load_category_meta(_category_meta_path(meta_path))


def save_category_meta(meta: dict, meta_path: Optional[Path] = None) -> bool:
    return _require_categories().save_category_meta(meta, _category_meta_path(meta_path))


def set_category_meta(
    name: str,
    color: str = "",
    icon: str = "",
    meta_path: Optional[Path] = None,
) -> bool:
    return _require_categories().set_category_meta(
        name, color, icon, _category_meta_path(meta_path)
    )


def delete_category_meta(name: str, meta_path: Optional[Path] = None) -> bool:
    return _require_categories().delete_category_meta(name, _category_meta_path(meta_path))


def rename_category_meta(
    old_name: str, new_name: str, meta_path: Optional[Path] = None
) -> bool:
    return _require_categories().rename_category_meta(
        old_name, new_name, _category_meta_path(meta_path)
    )


def category_style(meta: dict, name: str) -> tuple[str, str]:
    return _require_categories().category_style(meta, name)


def validate_category_name(name: object) -> str:
    return _require_categories().validate_category_name(
        name, windows_safe=True
    )


def category_colors():
    return getattr(_require_categories(), "CATEGORY_COLORS", ())


def category_color_hex(color_key: str) -> str:
    return getattr(_require_categories(), "CATEGORY_COLOR_HEX", {}).get(
        color_key, "#2f69ad"
    )


def category_icons():
    return getattr(_require_categories(), "CATEGORY_ICONS", ())


def category_icon_glyph(icon_key: str) -> str:
    return {
        "folder": "▸",
        "star": "★",
        "video": "▶",
        "game": "◆",
        "favorite": "♥",
        "record": "●",
        "flag": "⚑",
        "important": "!",
        "bookmark": "▪",
        "music": "♪",
    }.get(str(icon_key or ""), "▸")


@dataclass(frozen=True)
class Clip:
    path: Path
    category: str
    size: int
    mtime: float
    duration: Optional[float] = None
    fps: Optional[float] = None

    @property
    def name(self) -> str:
        return self.path.name


def _clips_dir(clips_dir: Path | None) -> Path:
    return Path(clips_dir) if clips_dir is not None else paths.default_clips_dir()


def list_categories(clips_dir: Path | None = None) -> list[str]:
    return _require_categories().list_categories(_clips_dir(clips_dir))


def create_category(name: str, clips_dir: Path | None = None) -> str:
    return _require_categories().create_category(
        name, _clips_dir(clips_dir), windows_safe=True
    )


def import_clip(source: Path, category: str, clips_dir: Path) -> Path:
    return _require_categories().import_clip(
        source, category, clips_dir, windows_safe=True
    )


def rename_category(
    old_name: str, new_name: str, clips_dir: Path | None = None
) -> str:
    return _require_categories().rename_category(
        old_name, new_name, _clips_dir(clips_dir), windows_safe=True
    )


def delete_category(name: str, clips_dir: Path | None = None) -> list[Path]:
    return _require_categories().delete_category(
        name, _clips_dir(clips_dir), windows_safe=True
    )


def delete_category_with_map(
    name: str, clips_dir: Path | None = None
) -> dict[Path, Path]:
    return _require_categories().delete_category_with_map(
        name, _clips_dir(clips_dir), windows_safe=True
    )


def move_clip(
    clip_path: Path, category: Optional[str], clips_dir: Path | None = None
) -> Path:
    old_path = Path(clip_path)
    result = _require_categories().move_clip(
        clip_path, category, _clips_dir(clips_dir), windows_safe=True
    )
    if Path(result) != old_path:
        forget_clip_metadata(old_path)
    return result


def normalize_clip_filename(new_name: object, current_name: str) -> str:
    """Validate a renamed clip filename, preserving its video extension."""
    if not isinstance(new_name, str):
        raise ValueError("Clip name must be text")
    cleaned = new_name.strip()
    if not cleaned:
        raise ValueError("Clip name cannot be empty")
    if len(cleaned) > 240:
        raise ValueError("Clip name is too long")
    if cleaned in (".", "..") or cleaned.startswith("."):
        raise ValueError("Clip name cannot start with a dot or be . or ..")
    if cleaned.endswith((" ", ".")):
        raise ValueError("Clip name cannot end with a space or dot")
    if "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
        raise ValueError("Clip name cannot contain / or \\")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("Clip name cannot contain control characters")
    if any(ch in '<>:"|?*' for ch in cleaned):
        raise ValueError('Clip name cannot contain < > : " | ? *')
    old_suffix = Path(current_name).suffix
    if not Path(cleaned).suffix and old_suffix:
        cleaned += old_suffix
    suffix = Path(cleaned).suffix
    if suffix.lower() not in VIDEO_EXTENSIONS:
        raise ValueError(
            "Clip name must end with " + ", ".join(sorted(VIDEO_EXTENSIONS))
        )
    stem = cleaned[: -len(suffix)]
    if not stem or stem in (".", ".."):
        raise ValueError("Clip name cannot be empty")
    if stem.split(".", 1)[0].strip().upper() in _RESERVED_WINDOWS_NAMES:
        raise ValueError("Clip name is reserved on Windows")
    return cleaned


def safe_move_no_replace(
    source: Path, dest_dir: Path, filename: Optional[str] = None
) -> Path:
    """Move a clip file into a folder without overwriting an existing clip."""
    return _require_safe_fs().move_no_replace(source, dest_dir, filename)


def rename_clip(clip_path: Path, new_name: str, clips_dir: Path) -> Path:
    """Safely rename a clip inside the clips folder without overwriting."""
    root = Path(clips_dir).resolve()
    source = Path(clip_path)
    try:
        resolved_source = source.resolve()
    except OSError as exc:
        raise FileNotFoundError(f"Clip not found: {source}") from exc
    if root not in resolved_source.parents:
        raise ValueError("Refusing to rename a clip outside the clips folder")
    try:
        if source.is_symlink() or not source.is_file():
            raise FileNotFoundError(f"Clip not found: {source}")
        if source.parent.is_symlink():
            raise ValueError("Clip folder cannot be a symlink")
    except OSError as exc:
        raise FileNotFoundError(f"Clip not found: {source}") from exc
    cleaned = normalize_clip_filename(new_name, source.name)
    destination = source.with_name(cleaned)
    if destination == source:
        return source
    try:
        target = _require_safe_fs().rename_no_replace(source, cleaned)
    except FileExistsError as exc:
        raise FileExistsError(f'A clip named "{cleaned}" already exists here.') from exc
    forget_clip_metadata(source)
    return target


def trim_clip(
    clip_path: Path,
    *,
    start: float,
    end: float,
    duration: Optional[float] = None,
    timeout: float = 600.0,
    run_command=None,
) -> Path:
    """Trim a clip with the shared FFmpeg trim implementation."""
    module = _require_trim()
    runner = run_command or winutil.run_hidden
    return module.trim_clip(
        clip_path,
        start=start,
        end=end,
        duration=duration,
        timeout=timeout,
        ffmpeg_finder=winutil.find_ffmpeg_executable,
        run_command=runner,
    )


def trim_output_name(clip_path: Path) -> str:
    return _require_trim().output_name(clip_path)


def frame_output_name(clip_path: Path, position: float) -> str:
    return _require_frame().frame_output_name(clip_path, position)


def extract_frame(
    clip_path: Path,
    position: float,
    *,
    timeout: float = 60.0,
    run_command=None,
) -> Path:
    """Extract a still JPEG next to the clip with the shared frame module."""
    module = _require_frame()
    runner = run_command or winutil.run_hidden
    return module.extract_frame(
        clip_path,
        position,
        timeout=timeout,
        ffmpeg_finder=winutil.find_ffmpeg_executable,
        run_command=runner,
    )


def validate_trim_range(
    start: float, end: float, duration: Optional[float] = None
) -> tuple[float, float]:
    return _require_trim().validate_trim_range(start, end, duration)


def validate_clip_path(clip_path: Path, clips_dir: Path) -> Path:
    root = Path(clips_dir).resolve()
    source = Path(clip_path)
    try:
        if source.parent.is_symlink():
            raise ValueError("Clip folder cannot be a symlink")
        resolved = source.resolve(strict=True)
    except ValueError:
        raise
    except OSError as exc:
        raise FileNotFoundError(f"Clip not found: {source}") from exc
    if root not in resolved.parents:
        raise ValueError("Clip is outside the clips folder")
    if source.is_symlink() or not source.is_file():
        raise FileNotFoundError(f"Clip not found: {source}")
    return resolved


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return "--:--"
    total = max(0, int(round(float(seconds))))
    hours, remainder = divmod(total, 3600)
    minutes, secs = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def parse_frame_rate(value) -> Optional[float]:
    """Parse an ffprobe frame rate, including ratios like 30000/1001."""
    try:
        if isinstance(value, str) and "/" in value:
            numerator, denominator = value.split("/", 1)
            rate = float(numerator) / float(denominator)
        else:
            rate = float(value)
    except (TypeError, ValueError, ZeroDivisionError, OverflowError):
        return None
    if not math.isfinite(rate) or rate <= 0:
        return None
    return rate


def format_fps(fps: Optional[float]) -> str:
    """Match Linux's compact fps label."""
    if fps is None:
        return ""
    try:
        value = float(fps)
    except (TypeError, ValueError, OverflowError):
        return ""
    if not math.isfinite(value) or value <= 0:
        return ""
    rounded = round(value)
    if abs(value - rounded) < 0.02:
        return str(int(rounded))
    return f"{value:.3f}".rstrip("0").rstrip(".")


def format_iso_date(timestamp: float) -> str:
    try:
        return datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M")
    except (OverflowError, OSError, ValueError):
        return ""


def format_relative_when(timestamp: float) -> str:
    try:
        dt = datetime.fromtimestamp(timestamp)
    except (OverflowError, OSError, ValueError):
        return ""
    now = datetime.now()
    if dt.date() == now.date():
        return f"Today {dt.strftime('%H:%M')}"
    if dt.year == now.year:
        return dt.strftime("%b %d, %H:%M")
    return dt.strftime("%Y-%m-%d %H:%M")


def filter_recent_clips(
    clips: Iterable[Clip], days: int = 7, now: Optional[float] = None
) -> list[Clip]:
    try:
        current = time.time() if now is None else float(now)
        day_count = int(days)
    except (TypeError, ValueError, OverflowError):
        current = time.time()
        day_count = 7
    cutoff = current - max(0, day_count) * 86400.0
    return [clip for clip in clips if clip.mtime >= cutoff]


def filter_sort_clips(
    clips: Iterable[Clip],
    search: str = "",
    sort_mode: str = "newest",
    durations: Optional[dict[Any, Any]] = None,
) -> list[Clip]:
    """Filter by clip/category name and sort using a gallery sort mode."""
    items = list(clips)
    query = str(search or "").strip().casefold()
    if query:
        items = [
            clip
            for clip in items
            if query in clip.name.casefold() or query in clip.category.casefold()
        ]
    if sort_mode in ("longest", "shortest"):
        duration_map = durations or {}

        def key(c: Clip):
            known = duration_map.get(str(c.path))
            if known is None:
                known = c.duration
            try:
                seconds = float(known) if known is not None else None
            except (TypeError, ValueError, OverflowError):
                seconds = None
            if seconds is None or not math.isfinite(seconds) or seconds < 0:
                return (1, 0.0, -c.mtime, c.name.casefold())
            ordered = -seconds if sort_mode == "longest" else seconds
            return (0, ordered, -c.mtime, c.name.casefold())

        items.sort(key=key)
        return items
    if sort_mode == "oldest":
        items.sort(key=lambda clip: (clip.mtime, clip.name.casefold()))
    elif sort_mode == "name_asc":
        items.sort(key=lambda clip: (clip.name.casefold(), clip.category.casefold(), str(clip.path).casefold()))
    elif sort_mode == "name_desc":
        items.sort(key=lambda clip: (clip.name.casefold(), clip.category.casefold(), str(clip.path).casefold()), reverse=True)
    elif sort_mode == "largest":
        items.sort(key=lambda clip: (-clip.size, -clip.mtime, clip.name.casefold()))
    elif sort_mode == "smallest":
        items.sort(key=lambda clip: (clip.size, clip.mtime, clip.name.casefold()))
    else:
        items.sort(key=lambda clip: (-clip.mtime, clip.name.casefold()))
    return items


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


def _metadata_cache_file() -> Path:
    return paths.cache_dir() / "media_metadata.json"


def _load_metadata_disk_cache() -> None:
    global _metadata_disk_loaded
    with _metadata_lock:
        if _metadata_disk_loaded:
            return
        _metadata_disk_loaded = True
        try:
            raw = json.loads(_metadata_cache_file().read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return
        entries = raw.get("entries") if isinstance(raw, dict) else None
        if not isinstance(entries, list):
            return
        for row in entries[-5000:]:
            if not isinstance(row, list) or len(row) != 5:
                continue
            path, mtime, size, duration, fps = row
            try:
                key = (str(path), int(mtime), int(size))
                duration_value = None if duration is None else float(duration)
                fps_value = None if fps is None else float(fps)
            except (TypeError, ValueError, OverflowError):
                continue
            if duration_value is not None and (
                not math.isfinite(duration_value) or duration_value < 0
            ):
                duration_value = None
            if fps_value is not None and (
                not math.isfinite(fps_value) or fps_value <= 0
            ):
                fps_value = None
            if duration_value is not None or fps_value is not None:
                _metadata_cache[key] = duration_value
                _fps_cache[key] = fps_value


def _persist_metadata_cache() -> None:
    with _metadata_lock:
        entries = [
            [
                key[0],
                int(key[1]),
                int(key[2]),
                _metadata_cache.get(key),
                _fps_cache.get(key),
            ]
            for key in _metadata_cache
            if _metadata_cache.get(key) is not None
            or _fps_cache.get(key) is not None
        ][-5000:]
    target = _metadata_cache_file()
    temp_name = ""
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp_name = tempfile.mkstemp(
            prefix=".media-meta-", suffix=".json", dir=str(target.parent)
        )
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            json.dump({"version": 1, "entries": entries}, handle)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_name, target)
    except OSError:
        if temp_name:
            try:
                os.unlink(temp_name)
            except OSError:
                pass


def _timings_for(
    path: Path, st: os.stat_result, *, probe_missing: bool = True
) -> tuple[Optional[float], Optional[float]]:
    key = (str(path), int(st.st_mtime_ns), int(st.st_size))
    with _metadata_lock:
        if key in _metadata_cache and key in _fps_cache:
            return _metadata_cache[key], _fps_cache[key]
    _load_metadata_disk_cache()
    with _metadata_lock:
        if key in _metadata_cache and key in _fps_cache:
            return _metadata_cache[key], _fps_cache[key]
    if not probe_missing:
        return None, None
    duration, fps = probe_timing(path)
    with _metadata_lock:
        _metadata_cache[key] = duration
        _fps_cache[key] = fps
    if duration is not None or fps is not None:
        _persist_metadata_cache()
    return duration, fps


def _duration_for(path: Path, stat: os.stat_result) -> Optional[float]:
    return _timings_for(path, stat)[0]


def _fps_for(path: Path, stat: os.stat_result) -> Optional[float]:
    return _timings_for(path, stat)[1]


def clip_timing(path: Path) -> tuple[Optional[float], Optional[float]]:
    """Return cached (duration, fps), probing once only when needed."""
    target = Path(path)
    try:
        st = target.stat()
    except OSError:
        return None, None
    return _timings_for(target, st)


def probe_timing(path: Path) -> tuple[Optional[float], Optional[float]]:
    """Probe duration and frame rate together in one ffprobe process."""
    ffmpeg_exe = winutil.find_ffmpeg_executable()
    ffprobe_path = winutil.find_sibling_tool(ffmpeg_exe, "ffprobe")
    if ffprobe_path is None:
        return None, None
    try:
        result = winutil.run_hidden(
            [
                str(ffprobe_path),
                "-v",
                "error",
                "-select_streams",
                "v:0",
                "-show_entries",
                "format=duration:stream=duration,avg_frame_rate,r_frame_rate",
                "-of",
                "json",
                str(path),
            ],
            timeout=6.0,
        )
    except Exception:
        return None, None
    if result.returncode != 0:
        return None, None
    try:
        data = json.loads(result.stdout or "{}")
    except (TypeError, ValueError, json.JSONDecodeError):
        return None, None
    if not isinstance(data, dict):
        return None, None
    streams = data.get("streams")
    stream = streams[0] if isinstance(streams, list) and streams else {}
    if not isinstance(stream, dict):
        stream = {}
    fps = parse_frame_rate(stream.get("avg_frame_rate")) or parse_frame_rate(
        stream.get("r_frame_rate")
    )
    duration: Optional[float] = None
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    for entry in (fmt, stream):
        try:
            value = float(entry.get("duration"))
        except (TypeError, ValueError, OverflowError):
            continue
        if math.isfinite(value) and value >= 0:
            duration = value
            break
    return duration, fps


def probe_fps(path: Path) -> Optional[float]:
    return probe_timing(path)[1]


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
    probe_missing: bool = True,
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
        try:
            clean_category = _require_categories().validate_category_name(
                category, windows_safe=True
            )
        except (ValueError, RuntimeError):
            clean_category = ""
        if clean_category:
            folder = root / clean_category
            if folder.is_dir() and not folder.is_symlink():
                folders = [(folder, clean_category)]
            else:
                folders = []
        else:
            folders = []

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
            duration: Optional[float] = None
            fps: Optional[float] = None
            if include_metadata:
                duration, fps = _timings_for(
                    entry, st, probe_missing=probe_missing
                )
            clips.append(
                Clip(
                    path=entry,
                    category=cat,
                    size=int(st.st_size),
                    mtime=float(st.st_mtime),
                    duration=duration,
                    fps=fps,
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


def _thumbnail_target(
    clip_path: Path, thumbs_dir: Path, width: int = 320
) -> Optional[Path]:
    path = Path(clip_path)
    try:
        st = path.stat()
        key_data = f"{path.resolve()}|{st.st_mtime_ns}|{st.st_size}|{width}"
    except OSError:
        return None
    key = hashlib.sha1(key_data.encode("utf-8")).hexdigest()
    return Path(thumbs_dir) / f"{key}.jpg"


def forget_clip_metadata(clip_path: Path) -> None:
    path_key = str(Path(clip_path))
    try:
        resolved_key = str(Path(clip_path).resolve())
    except OSError:
        resolved_key = path_key
    stale = [
        key
        for key in _metadata_cache
        if key[0] in (path_key, resolved_key)
    ]
    for key in stale:
        _metadata_cache.pop(key, None)
    stale_fps = [
        key
        for key in _fps_cache
        if key[0] in (path_key, resolved_key)
    ]
    for key in stale_fps:
        _fps_cache.pop(key, None)
    if stale or stale_fps:
        _persist_metadata_cache()


def invalidate_clip_cache(clip_path: Path, thumbs_dir: Optional[Path] = None) -> None:
    """Drop metadata and cached thumbnail entries for *clip_path*."""
    path = Path(clip_path)
    if thumbs_dir is not None:
        target = _thumbnail_target(path, Path(thumbs_dir))
        if target is not None:
            try:
                target.unlink()
            except OSError:
                pass
    forget_clip_metadata(path)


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
    target = _thumbnail_target(path, thumbs_dir, width=width)
    if target is None:
        return None
    if target.is_file():
        try:
            if target.stat().st_size > 0:
                return target
        except OSError:
            pass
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
    """Delete one clip from inside *clips_dir* (never folders or outside paths).

    Mirrors the shared Linux delete guard: reject symlink clips and symlinked
    category parents before resolving/unlinking so a link inside the clips
    folder can never redirect deletion to another file.
    """
    root = Path(clips_dir)
    try:
        resolved_root = root.resolve()
    except OSError as exc:
        raise FileNotFoundError(f"Clips folder not found: {root}") from exc
    target = Path(clip_path)
    try:
        if target.is_symlink():
            raise ValueError("Refusing to delete a symlink")
        resolved = target.resolve(strict=True)
    except ValueError:
        raise
    except OSError as exc:
        raise FileNotFoundError(f"Clip not found: {target}") from exc
    if resolved == resolved_root or resolved_root not in resolved.parents:
        raise ValueError("Refusing to delete a file outside the clips folder")
    try:
        if (
            target.parent.resolve() != resolved_root
            and target.parent.is_symlink()
        ):
            raise ValueError("Refusing to delete through a symlinked folder")
        target_stat = os.lstat(target)
    except OSError as exc:
        raise FileNotFoundError(f"Clip not found: {target}") from exc
    if (
        stat.S_ISREG(target_stat.st_mode)
        and resolved.suffix.lower() in VIDEO_EXTENSIONS
    ):
        target.unlink()
        forget_clip_metadata(target)
        return
    raise FileNotFoundError(f"Clip not found: {target}")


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
    global _metadata_disk_loaded
    with _metadata_lock:
        _metadata_cache.clear()
        _fps_cache.clear()
        _metadata_disk_loaded = True
