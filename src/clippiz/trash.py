"""Safe, reversible clip deletion using a hidden clips/.trash folder."""
from __future__ import annotations

import json
import math
import os
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any, Optional

from . import paths, safe_fs

TRASH_DIR_NAME = ".trash"
MANIFEST_NAME = "manifest.json"


def trash_dir(clips_dir: Optional[Path] = None) -> Path:
    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    return root / TRASH_DIR_NAME


def manifest_path(clips_dir: Optional[Path] = None) -> Path:
    return trash_dir(clips_dir) / MANIFEST_NAME


def _load_manifest(clips_dir: Optional[Path] = None) -> list[dict[str, Any]]:
    path = manifest_path(clips_dir)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return []
    if not isinstance(raw, list):
        return []
    entries: list[dict[str, Any]] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        entry_id = str(item.get("id") or "").strip()
        original = str(item.get("original") or "").strip()
        stored = str(item.get("stored") or "").strip()
        if not entry_id or not original or not stored:
            continue
        if "/" in stored or "\\" in stored or stored in (".", ".."):
            continue
        if Path(original).is_absolute() or ".." in Path(original).parts:
            continue
        try:
            deleted_at = float(item.get("deleted_at") or 0.0)
        except (TypeError, ValueError):
            deleted_at = 0.0
        try:
            size = max(0, int(item.get("size") or 0))
        except (TypeError, ValueError):
            size = 0
        entries.append(
            {
                "id": entry_id,
                "original": original,
                "stored": stored,
                "deleted_at": deleted_at,
                "size": size,
            }
        )
    return entries


def _save_manifest(entries: list[dict[str, Any]], clips_dir: Optional[Path] = None) -> bool:
    folder = trash_dir(clips_dir)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        try:
            folder.chmod(0o700)
        except OSError:
            pass
        target = manifest_path(clips_dir)
        fd, tmp = tempfile.mkstemp(prefix=".manifest-", suffix=".json", dir=str(folder))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(entries, fh, indent=2, sort_keys=True)
                fh.write("\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp, 0o600)
            os.replace(tmp, target)
        finally:
            try:
                os.unlink(tmp)
            except FileNotFoundError:
                pass
        return True
    except OSError:
        return False


def move_clip_to_trash(
    clip_path: Path | str,
    *,
    clips_dir: Optional[Path] = None,
    now: Optional[float] = None,
) -> Optional[dict[str, Any]]:
    """Move one regular clip into the trash and record its original path."""
    root = (Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR).resolve()
    source = Path(clip_path)
    try:
        lst = os.lstat(source)
    except OSError:
        return None
    if source.is_symlink() or not source.is_file():
        return None
    try:
        relative = source.resolve(strict=True).relative_to(root).as_posix()
    except (OSError, ValueError):
        return None
    if not relative or relative.startswith("."):
        return None
    folder = trash_dir(root)
    try:
        folder.mkdir(parents=True, exist_ok=True)
        folder.chmod(0o700)
    except OSError:
        return None
    entry_id = uuid.uuid4().hex[:12]
    stored_name = f"{entry_id}-{source.name}"
    if len(stored_name.encode("utf-8", "ignore")) > 200:
        stored_name = f"{entry_id}-clip{source.suffix}"
    try:
        stored_path = safe_fs.move_no_replace(source, folder, stored_name)
    except (OSError, ValueError):
        return None
    entry = {
        "id": entry_id,
        "original": relative,
        "stored": stored_path.name,
        "deleted_at": time.time() if now is None else float(now),
        "size": int(lst.st_size),
    }
    entries = _load_manifest(root)
    entries.append(entry)
    if not _save_manifest(entries, root):
        # Best-effort rollback so the clip is not stranded if metadata fails.
        try:
            safe_fs.move_no_replace(stored_path, source.parent, source.name)
        except Exception:
            pass
        return None
    return entry


def list_trash(clips_dir: Optional[Path] = None) -> list[dict[str, Any]]:
    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    folder = trash_dir(root)
    entries = _load_manifest(root)
    visible: list[dict[str, Any]] = []
    for entry in entries:
        stored = folder / entry["stored"]
        try:
            if stored.is_symlink() or not stored.is_file():
                continue
        except OSError:
            continue
        visible.append(dict(entry, stored_path=str(stored), original_path=str(root / entry["original"])))
    visible.sort(key=lambda item: (item.get("deleted_at", 0.0), item.get("id", "")), reverse=True)
    return visible


def restore_trash_entry(
    entry_id: str, *, clips_dir: Optional[Path] = None
) -> Optional[Path]:
    root = (Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR).resolve()
    folder = trash_dir(root)
    entries = _load_manifest(root)
    match = next((item for item in entries if item["id"] == entry_id), None)
    if match is None:
        return None
    stored = folder / match["stored"]
    if stored.is_symlink() or not stored.is_file():
        return None
    original = root / match["original"]
    parent = original.parent
    if parent != root:
        try:
            if parent.is_symlink() or not parent.is_dir():
                parent = root
        except OSError:
            parent = root
    filename = original.name if parent == root else original.name
    try:
        restored = safe_fs.move_no_replace(stored, parent, filename)
    except (OSError, ValueError):
        return None
    remaining = [item for item in entries if item["id"] != entry_id]
    _save_manifest(remaining, root)
    return restored


def empty_trash(clips_dir: Optional[Path] = None) -> int:
    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    folder = trash_dir(root)
    entries = _load_manifest(root)
    removed = 0
    for entry in entries:
        stored = folder / entry["stored"]
        try:
            if stored.is_symlink() or not stored.is_file():
                continue
            stored.unlink()
            removed += 1
        except OSError:
            continue
    _save_manifest([], root)
    return removed


def prune_trash(
    max_age_days: float = 30.0,
    *,
    clips_dir: Optional[Path] = None,
    now: Optional[float] = None,
) -> int:
    """Permanently remove trash entries older than *max_age_days*."""
    try:
        age_days = max(0.0, float(max_age_days))
    except (TypeError, ValueError):
        age_days = 30.0
    current = time.time() if now is None else float(now)
    cutoff = current - age_days * 86400.0
    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    folder = trash_dir(root)
    entries = _load_manifest(root)
    kept: list[dict[str, Any]] = []
    removed = 0
    for entry in entries:
        if float(entry.get("deleted_at") or 0.0) >= cutoff:
            kept.append(entry)
            continue
        stored = folder / entry["stored"]
        try:
            if stored.is_symlink() or not stored.is_file():
                removed += 0  # drop stale manifest record below
            else:
                stored.unlink()
                removed += 1
        except OSError:
            kept.append(entry)
            continue
    _save_manifest(kept, root)
    return removed


def restore_all(clips_dir: Optional[Path] = None) -> list[Path]:
    """Restore every visible trash entry, oldest-first; returns restored paths."""
    entries = list(reversed(list_trash(clips_dir)))
    restored: list[Path] = []
    for entry in entries:
        path = restore_trash_entry(str(entry.get("id") or ""), clips_dir=clips_dir)
        if path is not None:
            restored.append(path)
    return restored
