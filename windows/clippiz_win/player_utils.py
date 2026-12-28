"""Pure helpers for the Windows Qt Multimedia clip player."""
from __future__ import annotations

import json
import math
import shutil
from pathlib import Path
from typing import Any

from . import winutil

PLAYBACK_SPEEDS = (0.25, 0.5, 1.0, 1.5, 2.0)
DEFAULT_PLAYBACK_SPEED = 1.0
FALLBACK_FPS = 30.0

_CODEC_LABELS = {
    "h264": "H.264",
    "avc1": "H.264",
    "hevc": "HEVC",
    "h265": "HEVC",
    "av1": "AV1",
    "vp8": "VP8",
    "vp9": "VP9",
    "mpeg4": "MPEG-4",
    "aac": "AAC",
    "mp3": "MP3",
    "opus": "Opus",
    "vorbis": "Vorbis",
    "flac": "FLAC",
}


def parse_frame_rate(value: Any) -> float:
    """Parse an ffprobe frame-rate value like ``30000/1001`` into fps."""
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        rate = float(value)
        return rate if math.isfinite(rate) and rate > 0 else 0.0
    if not isinstance(value, str):
        return 0.0
    text = value.strip()
    if not text:
        return 0.0
    try:
        if "/" in text:
            numerator_text, denominator_text = text.split("/", 1)
            numerator = float(numerator_text)
            denominator = float(denominator_text)
            if denominator == 0 or not math.isfinite(numerator):
                return 0.0
            rate = numerator / denominator
        else:
            rate = float(text)
    except (TypeError, ValueError, OverflowError):
        return 0.0
    if not math.isfinite(rate) or rate <= 0:
        return 0.0
    return rate


def format_fps(fps: float) -> str:
    if not math.isfinite(fps) or fps <= 0:
        return ""
    rounded = round(fps)
    if abs(fps - rounded) < 0.02:
        return str(int(rounded))
    return f"{fps:.3f}".rstrip("0").rstrip(".")


def format_codec_name(name: Any) -> str:
    if not isinstance(name, str):
        return ""
    cleaned = name.strip()
    if not cleaned:
        return ""
    return _CODEC_LABELS.get(
        cleaned.lower(),
        cleaned.upper() if len(cleaned) <= 4 else cleaned,
    )


def format_media_info(info: dict[str, Any]) -> str:
    parts: list[str] = []
    try:
        width = int(info.get("width") or 0)
        height = int(info.get("height") or 0)
    except (TypeError, ValueError):
        width = height = 0
    if width > 0 and height > 0:
        parts.append(f"{width}×{height}")
    fps = parse_frame_rate(info.get("fps"))
    if fps > 0:
        parts.append(f"{format_fps(fps)} fps")
    for key in ("video_codec", "audio_codec"):
        label = format_codec_name(info.get(key))
        if label:
            parts.append(label)
    return " · ".join(parts)


def format_playback_speed(speed: float) -> str:
    return f"{float(speed):g}×"


def next_playback_speed(speed: float) -> float:
    try:
        index = PLAYBACK_SPEEDS.index(float(speed))
    except ValueError:
        index = min(
            range(len(PLAYBACK_SPEEDS)),
            key=lambda idx: abs(PLAYBACK_SPEEDS[idx] - float(speed)),
        )
    return PLAYBACK_SPEEDS[(index + 1) % len(PLAYBACK_SPEEDS)]


def probe_media(
    path: Path | str,
    *,
    ffprobe_finder=None,
    run_command=None,
    timeout: float = 10.0,
) -> dict[str, Any]:
    """Probe a clip with ffprobe for duration, audio, geometry, fps and codecs."""
    if ffprobe_finder is not None:
        found = ffprobe_finder("")
        ffprobe = str(found) if found is not None else None
    else:
        ffmpeg = winutil.find_ffmpeg_executable()
        sibling = winutil.find_sibling_tool(ffmpeg, "ffprobe")
        ffprobe = str(sibling) if sibling is not None else shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe was not found")
    runner = run_command or winutil.run_hidden
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,codec_name,width,height,duration,avg_frame_rate,"
        "r_frame_rate:format=duration",
        "-of",
        "json",
        str(path),
    ]
    try:
        result = runner(cmd, timeout=max(1.0, float(timeout)))
    except Exception as exc:
        raise RuntimeError(f"Could not run ffprobe: {exc}") from exc
    if int(getattr(result, "returncode", 1)) != 0:
        message = (
            str(getattr(result, "stderr", "") or getattr(result, "stdout", ""))
            .strip()
        )
        if message:
            message = message.splitlines()[-1][:240]
        raise RuntimeError(message or "ffprobe failed")
    try:
        data = json.loads(str(getattr(result, "stdout", "") or "{}"))
    except (TypeError, ValueError, json.JSONDecodeError) as exc:
        raise RuntimeError("ffprobe returned invalid data") from exc
    width = 0
    height = 0
    has_audio = False
    fps = 0.0
    video_codec = ""
    audio_codec = ""
    stream_duration = 0.0
    for stream in data.get("streams") or []:
        if not isinstance(stream, dict):
            continue
        kind = stream.get("codec_type")
        if kind == "video" and width <= 0:
            try:
                width = int(stream.get("width") or 0)
                height = int(stream.get("height") or 0)
            except (TypeError, ValueError):
                width = height = 0
            raw_codec = stream.get("codec_name")
            if isinstance(raw_codec, str) and not video_codec:
                video_codec = raw_codec.strip()
            if fps <= 0:
                fps = parse_frame_rate(stream.get("avg_frame_rate"))
                if fps <= 0:
                    fps = parse_frame_rate(stream.get("r_frame_rate"))
            try:
                stream_duration = max(
                    stream_duration, float(stream.get("duration") or 0.0)
                )
            except (TypeError, ValueError):
                pass
        elif kind == "audio":
            has_audio = True
            raw_codec = stream.get("codec_name")
            if isinstance(raw_codec, str) and not audio_codec:
                audio_codec = raw_codec.strip()
    if width <= 0 or height <= 0:
        raise RuntimeError("The clip has no video stream")
    duration = 0.0
    try:
        raw_duration = float(
            (data.get("format") or {}).get("duration") or 0.0
        )
        if math.isfinite(raw_duration) and raw_duration > 0:
            duration = raw_duration
    except (TypeError, ValueError):
        pass
    if duration <= 0 and math.isfinite(stream_duration) and stream_duration > 0:
        duration = stream_duration
    return {
        "width": width,
        "height": height,
        "duration": max(0.0, duration),
        "has_audio": has_audio,
        "fps": fps,
        "video_codec": video_codec,
        "audio_codec": audio_codec,
    }
