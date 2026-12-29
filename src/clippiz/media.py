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


def _parse_probe_rate(value: Any) -> float:
    """Parse an ffprobe rational/integer frame-rate value."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        rate = float(value)
        return rate if math.isfinite(rate) and rate > 0 else 0.0
    if not isinstance(value, str):
        return 0.0
    raw = value.strip()
    if not raw:
        return 0.0
    try:
        if "/" in raw:
            num, den = raw.split("/", 1)
            numerator = float(num)
            denominator = float(den)
            rate = numerator / denominator if denominator else 0.0
        else:
            rate = float(raw)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0
    return rate if math.isfinite(rate) and rate > 0 else 0.0


def probe_clip_info(path: Path) -> dict[str, Any]:
    """Return best-effort duration, resolution and frame rate for a clip."""
    result: dict[str, Any] = {"duration": None, "width": 0, "height": 0, "fps": 0.0}
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        return result
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,width,height,duration,avg_frame_rate,r_frame_rate:format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        outcome = subprocess.run(
            cmd, capture_output=True, text=True, timeout=15, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return result
    if outcome.returncode != 0:
        return result
    try:
        data = json.loads(outcome.stdout or "{}")
    except json.JSONDecodeError:
        return result
    width = height = 0
    fps = 0.0
    stream_duration = 0.0
    for stream in data.get("streams") or []:
        if not isinstance(stream, dict) or stream.get("codec_type") != "video":
            continue
        try:
            width = int(stream.get("width") or 0)
            height = int(stream.get("height") or 0)
        except (TypeError, ValueError):
            width = height = 0
        fps = _parse_probe_rate(stream.get("avg_frame_rate"))
        if fps <= 0:
            fps = _parse_probe_rate(stream.get("r_frame_rate"))
        try:
            stream_duration = max(
                stream_duration, float(stream.get("duration") or 0.0)
            )
        except (TypeError, ValueError):
            pass
        if width > 0 and height > 0:
            break
    duration = 0.0
    try:
        raw_duration = float((data.get("format") or {}).get("duration") or 0.0)
        if math.isfinite(raw_duration) and raw_duration > 0:
            duration = raw_duration
    except (TypeError, ValueError):
        pass
    if duration <= 0 and math.isfinite(stream_duration) and stream_duration > 0:
        duration = stream_duration
    result["duration"] = duration if duration > 0 else None
    result["width"] = max(0, width)
    result["height"] = max(0, height)
    result["fps"] = fps if math.isfinite(fps) and fps > 0 else 0.0
    return result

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
