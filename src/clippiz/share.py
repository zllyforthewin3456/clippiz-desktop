"""Prepare clips for clipboard sharing as MP4 files.

MP4 clips are shared as-is. Other container/codec combinations are converted
with ffmpeg into a private cache folder (``cache/share/``) so they can be
pasted as a file attachment from the system clipboard. Originals are never
modified or moved.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Iterable, Optional

from . import paths

SHARE_DIR_NAME = "share"
SHARE_MAX_FILES = 12
SHARE_MAX_AGE_DAYS = 7
DEFAULT_CONVERT_TIMEOUT = 300.0

_SAFE_STEM_RE = re.compile(r"[^A-Za-z0-9._ -]+")


class ShareError(RuntimeError):
    """Raised when a clip cannot be prepared for clipboard sharing."""


def file_uri(path: Path | str) -> str:
    """Return a file:// URI for *path* suitable for clipboard payloads."""
    return Path(path).resolve().as_uri()


def clipboard_mime_data_many(
    paths: Iterable[Path | str],
) -> list[tuple[str, bytes]]:
    """MIME payloads for one or more files (multi-file clipboard copy)."""
    uris = [file_uri(path) for path in paths]
    if not uris:
        raise ValueError("At least one file is required")
    uri_list = "\r\n".join(uris) + "\r\n"
    gnome = "copy\n" + "\n".join(uris)
    return [
        ("text/uri-list", uri_list.encode("utf-8")),
        ("x-special/gnome-copied-files", gnome.encode("utf-8")),
    ]


def clipboard_mime_data(path: Path | str) -> list[tuple[str, bytes]]:
    """MIME payloads understood by file managers and chat/email paste targets."""
    return clipboard_mime_data_many([path])


def _share_dir(share_dir: Optional[Path] = None) -> Path:
    target = (
        Path(share_dir)
        if share_dir is not None
        else paths.CACHE_DIR / SHARE_DIR_NAME
    )
    target.mkdir(parents=True, exist_ok=True)
    try:
        target.chmod(0o700)
    except OSError:
        pass
    return target


def _safe_stem(stem: str) -> str:
    cleaned = _SAFE_STEM_RE.sub("_", str(stem or "")).strip(" .")
    return (cleaned or "clip")[:80]


def _source_digest(source: Path, stat: os.stat_result) -> str:
    try:
        resolved = str(source.resolve())
    except OSError:
        resolved = str(source)
    material = f"{resolved}\0{stat.st_mtime_ns}\0{stat.st_size}".encode(
        "utf-8", "surrogateescape"
    )
    return hashlib.sha256(material).hexdigest()[:16]


def _last_error_line(result: subprocess.CompletedProcess[str]) -> str:
    for text in (result.stderr or "", result.stdout or ""):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if lines:
            return lines[-1][:300]
    return f"ffmpeg exited with code {result.returncode}"


def prune_share_cache(
    share_dir: Optional[Path] = None,
    *,
    keep: Optional[Path] = None,
    max_files: int = SHARE_MAX_FILES,
    max_age_days: float = SHARE_MAX_AGE_DAYS,
) -> list[Path]:
    """Delete old/extra cached MP4 conversions; never follows symlinks."""
    folder = (
        Path(share_dir)
        if share_dir is not None
        else paths.CACHE_DIR / SHARE_DIR_NAME
    )
    if not folder.is_dir():
        return []
    entries: list[tuple[Path, float]] = []
    try:
        children = list(folder.iterdir())
    except OSError:
        return []
    for child in children:
        try:
            if child.is_symlink() or not child.is_file():
                continue
            if child.suffix.lower() != ".mp4":
                continue
            entries.append((child, child.stat().st_mtime))
        except OSError:
            continue
    entries.sort(key=lambda item: item[1], reverse=True)
    now = time.time()
    removed: list[Path] = []
    for index, (entry, mtime) in enumerate(entries):
        if keep is not None and entry.name == Path(keep).name:
            continue
        too_many = index >= max_files
        too_old = max_age_days > 0 and now - mtime > max_age_days * 86400
        if not (too_many or too_old):
            continue
        try:
            entry.unlink()
            removed.append(entry)
        except OSError:
            continue
    return removed


def prepare_mp4_for_paste(
    clip_path: Path | str,
    *,
    share_dir: Optional[Path] = None,
    timeout: float = DEFAULT_CONVERT_TIMEOUT,
) -> Path:
    """Return a shareable MP4 path for *clip_path* (copying/converting if needed)."""
    source = Path(clip_path)
    try:
        if not source.is_file():
            raise ShareError("Clip file no longer exists")
        source_stat = source.stat()
    except OSError as exc:
        raise ShareError("Clip file is no longer available") from exc
    if source.suffix.lower() == ".mp4":
        return source

    ffmpeg = shutil.which(paths.FFMPEG)
    if not ffmpeg:
        raise ShareError(
            "ffmpeg is not installed; install it to convert this clip to MP4"
        )
    folder = _share_dir(share_dir)
    stem = _safe_stem(source.stem)
    digest = _source_digest(source, source_stat)
    destination = folder / f"{stem}-{digest}.mp4"
    try:
        if (
            destination.is_file()
            and not destination.is_symlink()
            and destination.stat().st_size > 0
        ):
            os.chmod(destination, 0o600)
            os.utime(destination, None)
            prune_share_cache(folder, keep=destination)
            return destination
    except OSError:
        pass

    fd, tmp_name = tempfile.mkstemp(
        prefix=f".{stem}-", suffix=".mp4", dir=str(folder)
    )
    os.close(fd)
    tmp_path = Path(tmp_name)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:v:0?",
        "-map",
        "0:a:0?",
        "-c:v",
        "libx264",
        "-preset",
        "veryfast",
        "-crf",
        "23",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-b:a",
        "160k",
        "-movflags",
        "+faststart",
        str(tmp_path),
    ]
    try:
        try:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=max(1.0, float(timeout)),
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise ShareError("Converting the clip to MP4 timed out") from exc
        except OSError as exc:
            raise ShareError(f"Could not run ffmpeg: {exc}") from exc
        try:
            size = tmp_path.stat().st_size
        except OSError:
            size = 0
        if result.returncode != 0 or size <= 0:
            raise ShareError(
                "Could not convert clip to MP4: " + _last_error_line(result)
            )
        os.chmod(tmp_path, 0o600)
        os.replace(tmp_path, destination)
    finally:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
    prune_share_cache(folder, keep=destination)
    return destination
