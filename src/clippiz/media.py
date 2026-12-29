"""FFmpeg-backed clip metadata and thumbnail helpers."""
from __future__ import annotations

import json
import math
import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Any, Optional

from . import paths


def format_size(num: int) -> str:
    value = float(max(0, int(num)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{int(value)} B" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{num} B"


def probe_duration(path: Path) -> Optional[float]:
    """Return container duration, falling back to the first video stream."""
    return probe_clip_timing(path)[0]


def parse_frame_rate(value: Any) -> float:
    """Parse an ffprobe frame rate, including values like 30000/1001."""
    try:
        if isinstance(value, str) and "/" in value:
            numerator, denominator = value.split("/", 1)
            rate = float(numerator) / float(denominator)
        elif isinstance(value, (str, int, float)) and not isinstance(value, bool):
            rate = float(value)
        else:
            return 0.0
    except (TypeError, ValueError, OverflowError, ZeroDivisionError):
        return 0.0
    return rate if math.isfinite(rate) and rate > 0 else 0.0


def format_fps(fps: float) -> str:
    if not math.isfinite(fps) or fps <= 0:
        return ""
    rounded = round(fps)
    if abs(fps - rounded) < 0.02:
        return str(int(rounded))
    return f"{fps:.3f}".rstrip("0").rstrip(".")


def probe_clip_timing(path: Path) -> tuple[Optional[float], float]:
    """Return duration and nominal fps in one lightweight ffprobe call."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return None, 0.0
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-select_streams",
        "v:0",
        "-show_entries",
        "format=duration:stream=duration,avg_frame_rate,r_frame_rate",
        "-of",
        "json",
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
        return None, 0.0
    if result.returncode != 0:
        return None, 0.0
    try:
        data = json.loads(result.stdout)
    except json.JSONDecodeError:
        return None, 0.0
    streams = data.get("streams", [])
    stream = streams[0] if streams else {}
    fps = parse_frame_rate(stream.get("avg_frame_rate")) or parse_frame_rate(
        stream.get("r_frame_rate")
    )
    for entry in (data.get("format", {}), stream):
        try:
            value = float(entry.get("duration"))
        except (TypeError, ValueError):
            continue
        if math.isfinite(value) and value > 0:
            return value, fps
    return None, fps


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
        cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-threads",
            "1",
            "-filter_threads",
            "1",
        ]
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
