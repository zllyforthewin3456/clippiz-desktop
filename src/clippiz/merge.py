"""Merge selected clips into one H.264/AAC MP4 with ffmpeg.

Clips are normalized to the first clip's resolution and frame rate (letterboxed
if needed), silent audio is generated for clips without an audio track, and the
result is written as a new collision-safe ``<first-stem>-merged.mp4`` next to
the first clip. Source clips are never modified.
"""

from __future__ import annotations

import json
import math
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Optional

from . import paths, safe_fs

DEFAULT_MERGE_TIMEOUT = 900.0
MIN_MERGE_CLIPS = 2
MAX_MERGE_CLIPS = 32
_MAX_STEM_BYTES = 180


class MergeError(RuntimeError):
    """Raised when clips cannot be merged."""


def output_name(first_clip: Path | str) -> str:
    """Return the default output filename for a merged clip."""
    source = Path(first_clip)
    stem = str(source.stem or "clip").strip(" .") or "clip"
    while len(stem.encode("utf-8", "ignore")) > _MAX_STEM_BYTES:
        stem = stem[:-1]
    return f"{stem}-merged.mp4"


def _validate_source(source: Path) -> None:
    try:
        st = os.lstat(source)
    except OSError as exc:
        raise MergeError(f"Clip file no longer exists: {source.name}") from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise MergeError(f"Clip is not a regular file: {source.name}")
    try:
        if source.parent.is_symlink():
            raise MergeError(f"Clip folder cannot be a symlink: {source.parent}")
    except OSError as exc:
        raise MergeError(f"Clip folder is no longer available: {source.name}") from exc


def _parse_frame_rate(value: Any) -> float:
    raw = str(value or "").strip()
    if not raw:
        return 0.0
    try:
        if "/" in raw:
            numerator, denominator = raw.split("/", 1)
            num = float(numerator)
            den = float(denominator)
            if den <= 0:
                return 0.0
            rate = num / den
        else:
            rate = float(raw)
    except (TypeError, ValueError, ZeroDivisionError):
        return 0.0
    return rate if math.isfinite(rate) and rate > 0 else 0.0


def _parse_positive_float(value: Any) -> float:
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return 0.0
    return parsed if math.isfinite(parsed) and parsed > 0 else 0.0


def probe_clip(
    path: Path | str,
    *,
    timeout: float = 15.0,
    ffprobe_finder=None,
    run_command=None,
) -> dict[str, Any]:
    """Return video/audio parameters needed to normalize one input clip."""
    source = Path(path)
    if ffprobe_finder is not None:
        found = ffprobe_finder("")
        ffprobe = str(found) if found is not None else None
    else:
        ffprobe = shutil.which(paths.FFPROBE)
    if not ffprobe:
        raise MergeError("ffprobe is not installed; install ffmpeg to merge clips.")
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_streams",
        "-show_format",
        str(source),
    ]
    try:
        effective_timeout = max(1.0, float(timeout))
        if run_command is not None:
            result = run_command(cmd, timeout=effective_timeout)
        else:
            result = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                stdin=subprocess.DEVNULL,
                timeout=effective_timeout,
                check=False,
            )
    except subprocess.TimeoutExpired as exc:
        raise MergeError(f"Reading {source.name} timed out.") from exc
    except OSError as exc:
        raise MergeError(f"Could not run ffprobe: {exc}") from exc
    if result.returncode != 0:
        detail = str(result.stderr or "").strip().splitlines()
        suffix = f": {detail[-1][:200]}" if detail else ""
        raise MergeError(f"Could not read {source.name}{suffix}")
    try:
        data = json.loads(result.stdout or "{}")
    except (ValueError, TypeError) as exc:
        raise MergeError(f"Could not read media info for {source.name}") from exc
    streams = data.get("streams") if isinstance(data, dict) else []
    if not isinstance(streams, list):
        streams = []
    video = next(
        (
            stream
            for stream in streams
            if isinstance(stream, dict)
            and stream.get("codec_type") == "video"
            and not (stream.get("disposition") or {}).get("attached_pic")
        ),
        None,
    )
    if video is None:
        raise MergeError(f"{source.name} has no video stream.")
    try:
        width = int(video.get("width") or 0)
        height = int(video.get("height") or 0)
    except (TypeError, ValueError):
        width = height = 0
    if width <= 0 or height <= 0:
        raise MergeError(f"{source.name} has invalid video dimensions.")
    fps = _parse_frame_rate(video.get("avg_frame_rate")) or _parse_frame_rate(
        video.get("r_frame_rate")
    )
    if fps <= 0:
        fps = 30.0
    fmt = data.get("format") if isinstance(data.get("format"), dict) else {}
    duration = _parse_positive_float(fmt.get("duration")) or _parse_positive_float(
        video.get("duration")
    )
    if duration <= 0:
        raise MergeError(f"{source.name} has no readable duration.")
    has_audio = any(
        isinstance(stream, dict) and stream.get("codec_type") == "audio"
        for stream in streams
    )
    return {
        "width": width,
        "height": height,
        "fps": fps,
        "duration": duration,
        "has_audio": has_audio,
    }


def build_merge_command(
    ffmpeg_path: Path | str,
    clip_paths: list[Path],
    probes: list[dict[str, Any]],
    output_path: Path | str,
) -> list[str]:
    """Build the ffmpeg command that normalizes and concatenates clips."""
    if not clip_paths or len(clip_paths) != len(probes):
        raise MergeError("Merge inputs and media probes do not match.")
    target_w = max(2, int(probes[0]["width"]) - int(probes[0]["width"]) % 2)
    target_h = max(2, int(probes[0]["height"]) - int(probes[0]["height"]) % 2)
    fps = max(1.0, min(240.0, float(probes[0].get("fps") or 30.0)))
    fps_text = f"{fps:.3f}".rstrip("0").rstrip(".") or "30"

    cmd: list[str] = [
        str(ffmpeg_path),
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
    ]
    for clip in clip_paths:
        cmd.extend(["-i", str(clip)])

    filters: list[str] = []
    concat_inputs: list[str] = []
    for index, probe in enumerate(probes):
        duration = max(0.01, float(probe.get("duration") or 0.0))
        filters.append(
            f"[{index}:v:0]scale={target_w}:{target_h}:"
            "force_original_aspect_ratio=decrease,"
            f"pad={target_w}:{target_h}:(ow-iw)/2:(oh-ih)/2:color=black,"
            f"setsar=1,fps={fps_text},format=yuv420p[v{index}]"
        )
        if probe.get("has_audio"):
            filters.append(
                f"[{index}:a:0]aresample=async=1:first_pts=0,"
                "aformat=sample_rates=48000:channel_layouts=stereo,"
                f"apad,atrim=duration={duration:.3f}[a{index}]"
            )
        else:
            filters.append(
                f"aevalsrc=0:d={duration:.3f}:s=48000:c=stereo[a{index}]"
            )
        concat_inputs.append(f"[v{index}][a{index}]")

    filters.append(
        "".join(concat_inputs)
        + f"concat=n={len(clip_paths)}:v=1:a=1[vout][aout]"
    )
    cmd.extend(
        [
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[vout]",
            "-map",
            "[aout]",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "20",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "160k",
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(output_path),
        ]
    )
    return cmd


def _last_error_line(result: subprocess.CompletedProcess[str]) -> str:
    for text in (result.stderr or "", result.stdout or ""):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if lines:
            return lines[-1][:300]
    return f"ffmpeg exited with code {result.returncode}"


def merge_clips(
    clip_paths: list[Path | str],
    *,
    output_dir: Optional[Path | str] = None,
    output_filename: Optional[str] = None,
    timeout: float = DEFAULT_MERGE_TIMEOUT,
    ffmpeg_finder=None,
    ffprobe_finder=None,
    run_command=None,
) -> Path:
    """Merge *clip_paths* in order into a new MP4 and return its path."""
    sources = [Path(item) for item in clip_paths]
    if len(sources) < MIN_MERGE_CLIPS:
        raise MergeError("Select at least two clips to merge.")
    if len(sources) > MAX_MERGE_CLIPS:
        raise MergeError(
            f"Cannot merge more than {MAX_MERGE_CLIPS} clips at once."
        )
    for source in sources:
        _validate_source(source)

    if ffmpeg_finder is not None:
        found = ffmpeg_finder("")
        ffmpeg = str(found) if found is not None else None
    else:
        ffmpeg = shutil.which(paths.FFMPEG)
    if not ffmpeg:
        raise MergeError("ffmpeg is not installed; install it to merge clips.")
    probes: list[dict[str, Any]] = []
    for source in sources:
        probe = probe_clip(
            source,
            timeout=min(30.0, max(1.0, float(timeout))),
            ffprobe_finder=ffprobe_finder,
            run_command=run_command,
        )
        if not isinstance(probe, dict):
            raise MergeError(f"Could not read media info for {source.name}")
        probes.append(probe)

    folder = Path(output_dir) if output_dir is not None else sources[0].parent
    try:
        if folder.is_symlink() or not folder.is_dir():
            raise MergeError("Output folder is not available.")
    except OSError as exc:
        raise MergeError("Output folder is not available.") from exc
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=".merge-", suffix=".mp4", dir=str(folder)
        )
        os.close(fd)
    except OSError as exc:
        raise MergeError(f"Could not create a temporary merge file: {exc}") from exc
    tmp_path = Path(tmp_name)
    cmd = build_merge_command(ffmpeg, sources, probes, tmp_path)
    try:
        try:
            effective_timeout = max(1.0, float(timeout))
            if run_command is not None:
                result = run_command(cmd, timeout=effective_timeout)
            else:
                result = subprocess.run(
                    cmd,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    stdin=subprocess.DEVNULL,
                    timeout=effective_timeout,
                    check=False,
                )
        except subprocess.TimeoutExpired as exc:
            raise MergeError("Merging clips timed out.") from exc
        except OSError as exc:
            raise MergeError(f"Could not run ffmpeg: {exc}") from exc
        try:
            size = tmp_path.stat().st_size
        except OSError:
            size = 0
        if result.returncode != 0 or size <= 0:
            raise MergeError(
                "Could not merge clips: " + _last_error_line(result)
            )
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        target_name = (
            output_filename
            if isinstance(output_filename, str) and output_filename.strip()
            else output_name(sources[0])
        )
        target_name = Path(target_name).name
        if not target_name or target_name in (".", "..") or not target_name.lower().endswith(".mp4"):
            raise MergeError("Merged output name must end with .mp4")
        try:
            return safe_fs.move_no_replace(tmp_path, folder, target_name)
        except (OSError, ValueError) as exc:
            raise MergeError(f"Could not save the merged clip: {exc}") from exc
    finally:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
