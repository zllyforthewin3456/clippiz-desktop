"""FFmpeg-backed clip metadata and thumbnail helpers."""
from __future__ import annotations

import math
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Optional

from . import paths


def probe_duration(path: Path) -> Optional[float]:
    """Return media duration in seconds via ffprobe, or None."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "format=duration",
        "-of",
        "default=noprint_wrappers=1:nokey=1",
        str(path),
    ]
    try:
        result = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    for line in (result.stdout or "").splitlines():
        try:
            value = float(line.strip())
        except ValueError:
            continue
        if math.isfinite(value) and value > 0:
            return value
    return None


def generate_thumbnail(
    clip_path: Path, dest: Path, duration: Optional[float] = None
) -> Optional[Path]:
    """Extract a JPEG thumbnail with ffmpeg into *dest*. Returns dest or None."""
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return None
    try:
        dest.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        return None
    tmp = dest.with_name(f".{dest.stem}.{os.getpid()}.{threading.get_ident()}.jpg")
    seeks: list[float]
    if duration is not None and duration > 2.0:
        seeks = [min(1.0, max(0.2, duration * 0.25)), 0.0]
    elif duration is not None:
        seeks = [0.0]
    else:
        seeks = [0.5, 0.0]
    for seek in seeks:
        cmd = [ffmpeg, "-hide_banner", "-loglevel", "error", "-y"]
        if seek > 0:
            cmd += ["-ss", f"{seek:.3f}"]
        cmd += [
            "-i",
            str(clip_path),
            "-frames:v",
            "1",
            "-vf",
            "scale='min(320,iw)':-2",
            "-q:v",
            "3",
            str(tmp),
        ]
        try:
            result = subprocess.run(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=30,
                check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        try:
            if result.returncode == 0 and tmp.exists() and tmp.stat().st_size > 0:
                try:
                    os.chmod(tmp, 0o600)
                except OSError:
                    pass
                os.replace(tmp, dest)
                paths.tighten_file(dest, 0o600)
                return dest
        except OSError:
            pass
        try:
            tmp.unlink()
        except OSError:
            pass
    return None
