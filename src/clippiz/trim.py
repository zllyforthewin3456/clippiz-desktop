"""Trim saved clips into new MP4 files with ffmpeg.

Trims are frame-accurate (the selected range is re-encoded to broadly
compatible H.264/AAC MP4) and always create a new clip next to the source
without overwriting anything. The original clip is never modified.
"""

from __future__ import annotations

import math
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from . import paths, safe_fs

DEFAULT_TRIM_TIMEOUT = 600.0
MIN_TRIM_SECONDS = 0.1
DURATION_TOLERANCE = 0.05
_OUTPUT_STEM_BYTES = 180


class TrimError(RuntimeError):
    """Raised when a clip cannot be trimmed."""


def validate_trim_range(
    start: float,
    end: float,
    duration: Optional[float] = None,
) -> tuple[float, float]:
    """Validate a trim range and return clean ``(start, end)`` seconds."""
    try:
        start_f = float(start)
        end_f = float(end)
    except (TypeError, ValueError) as exc:
        raise TrimError("Start and end times must be numbers.") from exc
    if not math.isfinite(start_f) or not math.isfinite(end_f):
        raise TrimError("Start and end times must be finite numbers.")
    if start_f < 0:
        raise TrimError("Start time cannot be negative.")
    if end_f <= start_f:
        raise TrimError("End time must be after the start time.")
    if end_f - start_f < MIN_TRIM_SECONDS:
        raise TrimError(
            f"Trim range must be at least {MIN_TRIM_SECONDS:g} seconds."
        )
    if duration is not None:
        try:
            duration_f = float(duration)
        except (TypeError, ValueError) as exc:
            raise TrimError("Clip duration is not valid.") from exc
        if not math.isfinite(duration_f) or duration_f <= 0:
            raise TrimError("Clip duration is not valid.")
        if start_f >= duration_f:
            raise TrimError("Start time must be before the end of the clip.")
        if end_f > duration_f:
            if end_f - duration_f > DURATION_TOLERANCE:
                raise TrimError("End time is beyond the end of the clip.")
            end_f = duration_f
        if start_f <= 0.01 and end_f >= duration_f - DURATION_TOLERANCE:
            raise TrimError("Adjust the start or end time to trim the clip.")
    return start_f, end_f


def output_name(source: Path | str) -> str:
    """Return the default output filename for a trimmed clip."""
    source = Path(source)
    stem = str(source.stem or "clip").strip(" .") or "clip"
    while len(stem.encode("utf-8", "ignore")) > _OUTPUT_STEM_BYTES:
        stem = stem[:-1]
    return f"{stem}-trimmed.mp4"


def _validate_source(source: Path) -> os.stat_result:
    try:
        st = os.lstat(source)
    except OSError as exc:
        raise TrimError("Clip file no longer exists.") from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise TrimError("Clip is not a regular file.")
    try:
        if source.parent.is_symlink():
            raise TrimError("Clip folder cannot be a symlink.")
    except OSError as exc:
        raise TrimError("Clip folder is no longer available.") from exc
    return st


def _last_error_line(result: subprocess.CompletedProcess[str]) -> str:
    for text in (result.stderr or "", result.stdout or ""):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if lines:
            return lines[-1][:300]
    return f"ffmpeg exited with code {result.returncode}"


def trim_clip(
    clip_path: Path | str,
    *,
    start: float,
    end: float,
    duration: Optional[float] = None,
    timeout: float = DEFAULT_TRIM_TIMEOUT,
    ffmpeg_finder=None,
    run_command=None,
    output_dir: Optional[Path | str] = None,
) -> Path:
    """Trim *clip_path* to ``[start, end]`` and return the new MP4 path.

    The returned clip is written to the same folder as the source with a
    ``-trimmed`` suffix (collisions get `` (2)`` etc.). The original clip is
    left untouched. ``ffmpeg_finder``/``run_command`` let other frontends
    supply a bundled FFmpeg executable and hidden subprocess runner.
    """
    start_f, end_f = validate_trim_range(start, end, duration)
    source = Path(clip_path)
    _validate_source(source)

    if ffmpeg_finder is not None:
        found = ffmpeg_finder("")
        ffmpeg = str(found) if found is not None else None
    else:
        ffmpeg = shutil.which(paths.FFMPEG)
    if not ffmpeg:
        raise TrimError(
            "ffmpeg is not installed; install it to trim clips."
        )

    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=".trim-", suffix=".mp4", dir=str(source.parent)
        )
        os.close(fd)
    except OSError as exc:
        raise TrimError(f"Could not create a temporary trim file: {exc}") from exc
    tmp_path = Path(tmp_name)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-ss",
        f"{start_f:.3f}",
        "-i",
        str(source),
        "-t",
        f"{end_f - start_f:.3f}",
        "-map",
        "0:v:0?",
        "-map",
        "0:a:0?",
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
        str(tmp_path),
    ]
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
            raise TrimError("Trimming the clip timed out.") from exc
        except OSError as exc:
            raise TrimError(f"Could not run ffmpeg: {exc}") from exc
        try:
            size = tmp_path.stat().st_size
        except OSError:
            size = 0
        if result.returncode != 0 or size <= 0:
            raise TrimError(
                "Could not trim clip: " + _last_error_line(result)
            )
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        target_dir = source.parent
        if output_dir is not None:
            candidate_dir = Path(output_dir)
            try:
                if candidate_dir.is_symlink() or not candidate_dir.is_dir():
                    raise TrimError("Output folder is not available.")
                target_dir = candidate_dir
            except OSError as exc:
                raise TrimError("Output folder is not available.") from exc
        try:
            destination = safe_fs.move_no_replace(
                tmp_path, target_dir, output_name(source)
            )
        except (OSError, ValueError) as exc:
            raise TrimError(f"Could not save the trimmed clip: {exc}") from exc
        return destination
    finally:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
