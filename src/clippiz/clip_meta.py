"""Persistent clip metadata helpers shared by the gallery and CLI."""
from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path

from . import paths

DURATION_CACHE_NAME = "clip_meta.json"
DURATION_CACHE_MAX = 3000


def duration_cache_file() -> Path:
    return paths.CACHE_DIR / DURATION_CACHE_NAME


def load_duration_cache() -> dict[tuple[str, int, int], float]:
    """Load cached clip durations (best-effort, never raises)."""
    path = duration_cache_file()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {}
    if not isinstance(raw, list):
        return {}
    result: dict[tuple[str, int, int], float] = {}
    for entry in raw[-DURATION_CACHE_MAX:]:
        if not isinstance(entry, dict):
            continue
        try:
            clip_path = str(entry["path"])
            mtime_ns = int(entry["mtime_ns"])
            size = int(entry["size"])
            duration = float(entry["duration"])
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
        if (
            not clip_path
            or mtime_ns <= 0
            or size <= 0
            or not math.isfinite(duration)
            or duration <= 0
        ):
            continue
        result[(clip_path, mtime_ns, size)] = duration
    return result


def save_duration_cache(cache: dict[tuple[str, int, int], float]) -> bool:
    """Persist cached durations atomically as a private cache file."""
    entries = []
    for (clip_path, mtime_ns, size), duration in list(cache.items())[-DURATION_CACHE_MAX:]:
        if not math.isfinite(duration) or duration <= 0:
            continue
        entries.append(
            {
                "path": clip_path,
                "mtime_ns": int(mtime_ns),
                "size": int(size),
                "duration": round(float(duration), 3),
            }
        )
    path = duration_cache_file()
    tmp_name = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".clip-meta-", suffix=".tmp", dir=str(path.parent)
        )
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(entries, fh, separators=(",", ":"))
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_name, 0o600)
        os.replace(tmp_name, path)
        return True
    except OSError:
        try:
            if tmp_name is not None:
                os.unlink(tmp_name)
        except OSError:
            pass
        return False


def duration_for_path(
    path: Path | str,
    *,
    mtime_ns: int | None = None,
    size: int | None = None,
    cache: dict[tuple[str, int, int], float] | None = None,
) -> float | None:
    """Look up a cached duration for a path, checking stat identity if given."""
    source = Path(path)
    if mtime_ns is None or size is None:
        try:
            st = source.stat()
        except OSError:
            return None
        mtime_ns = st.st_mtime_ns
        size = st.st_size
    data = load_duration_cache() if cache is None else cache
    return data.get((str(source), int(mtime_ns), int(size)))


def prune_duration_cache(valid_keys: set[tuple[str, int, int]]) -> int:
    """Drop cached durations whose clip path/mtime/size is no longer valid."""
    cache = load_duration_cache()
    stale = [key for key in cache if key not in valid_keys]
    if not stale:
        return 0
    for key in stale:
        cache.pop(key, None)
    return len(stale) if save_duration_cache(cache) else 0


def thumbnail_cache_name(path: Path | str, mtime_ns: int, size: int) -> str:
    """Stable JPEG cache basename for one clip version."""
    digest = hashlib.sha1(
        f"{path}|{int(mtime_ns)}|{int(size)}".encode("utf-8", "replace")
    ).hexdigest()[:20]
    return f"{digest}.jpg"


def prune_thumbnail_cache(
    valid_names: set[str], thumb_dir: Path | None = None
) -> int:
    """Delete orphan JPEG thumbnails from *thumb_dir*; return removed count."""
    folder = Path(thumb_dir) if thumb_dir is not None else paths.THUMB_DIR
    try:
        if folder.is_symlink() or not folder.is_dir():
            return 0
        entries = list(folder.iterdir())
    except OSError:
        return 0
    removed = 0
    for entry in entries:
        try:
            if entry.name.startswith(".") or entry.suffix.lower() != ".jpg":
                continue
            if entry.name in valid_names:
                continue
            if entry.is_symlink() or not entry.is_file():
                continue
            entry.unlink()
            removed += 1
        except OSError:
            continue
    return removed
