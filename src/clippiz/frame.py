"""Save a still frame from a clip as a JPEG image using ffmpeg.

The frame is written next to the source clip with a collision-safe
``<stem>-frame-<minutes>m<seconds>s.jpg`` name. The original clip is never
modified.
"""

from __future__ import annotations

import math
import os
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from . import paths, safe_fs

DEFAULT_FRAME_TIMEOUT = 60.0
_MAX_STEM_BYTES = 180


class FrameError(RuntimeError):
    """Raised when a still frame cannot be extracted from a clip."""


def frame_output_name(clip_path: Path | str, position: float) -> str:
    """Return the default JPEG filename for a frame at *position* seconds."""
    source = Path(clip_path)
    stem = str(source.stem or "clip").strip(" .") or "clip"
    while len(stem.encode("utf-8", "ignore")) > _MAX_STEM_BYTES:
        stem = stem[:-1]
    try:
        seconds = max(0.0, float(position))
    except (TypeError, ValueError):
        seconds = 0.0
    if not math.isfinite(seconds):
        seconds = 0.0
    whole = int(seconds)
    minutes, secs = divmod(whole, 60)
    return f"{stem}-frame-{minutes}m{secs:02d}s.jpg"


def _validate_source(source: Path) -> None:
    try:
        st = os.lstat(source)
    except OSError as exc:
        raise FrameError("Clip file no longer exists.") from exc
    if stat.S_ISLNK(st.st_mode) or not stat.S_ISREG(st.st_mode):
        raise FrameError("Clip is not a regular file.")
    try:
        if source.parent.is_symlink():
            raise FrameError("Clip folder cannot be a symlink.")
    except OSError as exc:
        raise FrameError("Clip folder is no longer available.") from exc


def _last_error_line(result: subprocess.CompletedProcess[str]) -> str:
    for text in (result.stderr or "", result.stdout or ""):
        lines = [line.strip() for line in text.splitlines() if line.strip()]
        if lines:
            return lines[-1][:300]
    return f"ffmpeg exited with code {result.returncode}"


def extract_frame(
    clip_path: Path | str,
    position: float,
    *,
    timeout: float = DEFAULT_FRAME_TIMEOUT,
    ffmpeg_finder=None,
    run_command=None,
    output_dir: Path | str | None = None,
) -> Path:
    """Extract the frame at *position* seconds into a new JPEG next to the clip.

    ``ffmpeg_finder``/``run_command`` let other frontends supply a bundled
    FFmpeg executable and hidden subprocess runner.
    """
    try:
        position_f = float(position)
    except (TypeError, ValueError) as exc:
        raise FrameError("Frame position must be a number.") from exc
    if not math.isfinite(position_f) or position_f < 0:
        raise FrameError("Frame position must be a non-negative number.")

    source = Path(clip_path)
    _validate_source(source)
    if ffmpeg_finder is not None:
        found = ffmpeg_finder("")
        ffmpeg = str(found) if found is not None else None
    else:
        ffmpeg = shutil.which(paths.FFMPEG)
    if not ffmpeg:
        raise FrameError(
            "ffmpeg is not installed; install it to save a frame."
        )

    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=".frame-", suffix=".jpg", dir=str(source.parent)
        )
        os.close(fd)
    except OSError as exc:
        raise FrameError(f"Could not create a temporary frame file: {exc}") from exc
    tmp_path = Path(tmp_name)
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-ss",
        f"{position_f:.3f}",
        "-i",
        str(source),
        "-frames:v",
        "1",
        "-q:v",
        "2",
        "-an",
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
            raise FrameError("Saving the frame timed out.") from exc
        except OSError as exc:
            raise FrameError(f"Could not run ffmpeg: {exc}") from exc
        try:
            size = tmp_path.stat().st_size
        except OSError:
            size = 0
        if result.returncode != 0:
            detail = _last_error_line(result)
            if "Nothing was written" in detail:
                raise FrameError("No video frame is available at that position.")
            raise FrameError("Could not save frame: " + detail)
        if size <= 0:
            raise FrameError("No video frame is available at that position.")
        try:
            os.chmod(tmp_path, 0o600)
        except OSError:
            pass
        target_dir = source.parent
        if output_dir is not None:
            candidate_dir = Path(output_dir)
            try:
                if candidate_dir.is_symlink() or not candidate_dir.is_dir():
                    raise FrameError("Output folder is not available.")
                target_dir = candidate_dir
            except OSError as exc:
                raise FrameError("Output folder is not available.") from exc
        try:
            return safe_fs.move_no_replace(
                tmp_path, target_dir, frame_output_name(source, position_f)
            )
        except (OSError, ValueError) as exc:
            raise FrameError(f"Could not save the frame image: {exc}") from exc
    finally:
        try:
            tmp_path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass
