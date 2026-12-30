"""Built-in Windows capture backend using FFmpeg (no OBS required).

Clippiz records the desktop with FFmpeg's ``gdigrab`` input into short MPEG-TS
segments inside a private ring directory. When Save Clip is pressed, the most
recent finalized segments are concatenated losslessly into an MP4 clip.

The controller mirrors :class:`clippiz_win.controller.ObsController` so the UI
and CLI can use either backend interchangeably. All external processes are
injectable so the state machine can be tested on non-Windows systems.
"""
from __future__ import annotations

import math
import os
import re
import shutil
import stat
import subprocess
import tempfile
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from . import capture_process, config, paths, winutil
from .obs import ObsError

_SEGMENT_RE = re.compile(r"^seg_(\d+)\.ts$", re.IGNORECASE)
_SESSION_RE = re.compile(r"session_[a-z0-9_]{8}")


def discard_abandoned_buffers() -> None:
    """Remove unsaved replay segments after acquiring the app's instance lock."""
    root = paths.ring_dir()
    try:
        metadata = root.lstat()
        if (
            not stat.S_ISDIR(metadata.st_mode)
            or getattr(metadata, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            return
        for session in root.iterdir():
            if _SESSION_RE.fullmatch(session.name):
                metadata = session.lstat()
                if (
                    stat.S_ISDIR(metadata.st_mode)
                    and not getattr(metadata, "st_file_attributes", 0)
                    & stat.FILE_ATTRIBUTE_REPARSE_POINT
                ):
                    shutil.rmtree(session, ignore_errors=True)
    except OSError:
        pass


def _format_number(value: float) -> str:
    if float(value).is_integer():
        return str(int(value))
    return f"{float(value):g}"


def _dshow_audio_spec(value: Any) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw.lower().startswith("audio="):
        name = raw[6:].strip()
        if len(name) >= 2 and name[0] == name[-1] and name[0] in ('"', "'"):
            name = name[1:-1].strip()
        return f"audio={name}" if name else ""
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        raw = raw[1:-1].strip()
    return f"audio={raw}" if raw else ""


def _audio_devices(cfg: dict[str, Any]) -> list[str]:
    devices: list[str] = []
    for key, enabled_key in (
        ("capture_audio_device", "audio_output"),
        ("capture_mic_device", "audio_mic"),
    ):
        spec = _dshow_audio_spec(cfg.get(key))
        enabled = bool(cfg.get(enabled_key, bool(spec)))
        if spec and enabled and spec not in devices:
            devices.append(spec)
    return devices


def _max_buffer_segments(cfg: dict[str, Any], segment_seconds: float) -> int:
    buffer_seconds = max(1.0, float(cfg.get("buffer_seconds") or 60))
    segment = max(0.1, float(segment_seconds))
    return max(1, int(math.ceil(buffer_seconds / segment)))


def _keep_segment_count(cfg: dict[str, Any], segment_seconds: float) -> int:
    return max(4, _max_buffer_segments(cfg, segment_seconds) + 3)


def _window_id(cfg: dict[str, Any]) -> int:
    try:
        value = int(cfg.get("capture_window_id") or 0)
    except (TypeError, ValueError, OverflowError):
        value = 0
    return max(0, value)


def capture_input_spec(cfg: dict[str, Any]) -> str:
    """Return the gdigrab input argument for the exact selected window."""
    mode = str(cfg.get("capture_mode") or "fullscreen").strip().lower()
    if mode == "window":
        title = str(cfg.get("capture_window_title") or "").strip()
        hwnd = _window_id(cfg)
        if not hwnd or not title:
            raise ValueError(
                "Select an open window in Settings before starting window capture."
            )
        return f"hwnd={hwnd}"
    return "desktop"


def build_capture_command(
    cfg: dict[str, Any],
    ffmpeg_path: Path | str,
    session_dir: Path | str,
    *,
    segment_seconds: float = 2.0,
) -> list[str]:
    """Build the FFmpeg command that records the segmented replay ring."""
    fps = int(cfg.get("capture_fps") or 60)
    bitrate = int(cfg.get("capture_bitrate_kbps") or 12000)
    audio = _audio_devices(cfg)
    segment = max(0.1, float(segment_seconds))
    segment_text = _format_number(segment)
    gop = max(1, int(round(fps * segment)))
    keep = _keep_segment_count(cfg, segment)
    session = Path(session_dir)
    input_spec = capture_input_spec(cfg)
    rate_mode = str(cfg.get("capture_rate_mode") or "cbr").strip().lower()
    quality = str(cfg.get("capture_quality") or "high").strip().lower()
    crf_by_quality = {"medium": 23, "high": 20, "very_high": 18, "ultra": 16}

    cmd: list[str] = [
        str(ffmpeg_path),
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-f",
        "gdigrab",
        "-framerate",
        str(fps),
        "-draw_mouse",
        "1" if bool(cfg.get("record_cursor", True)) else "0",
        "-i",
        input_spec,
    ]
    for spec in audio:
        cmd.extend(["-f", "dshow", "-i", spec])

    cmd.extend(["-map", "0:v:0"])
    if len(audio) == 1:
        cmd.extend(["-map", "1:a:0"])
    elif len(audio) > 1:
        labels = "".join(f"[{index}:a:0]" for index in range(1, len(audio) + 1))
        mix = (
            f"{labels}amix=inputs={len(audio)}:duration=longest:"
            "dropout_transition=0[aout]"
        )
        cmd.extend(["-filter_complex", mix, "-map", "[aout]"])

    cmd.extend(
        [
            "-vf",
            "pad=ceil(iw/2)*2:ceil(ih/2)*2",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-tune",
            "zerolatency",
            "-pix_fmt",
            "yuv420p",
        ]
    )
    if rate_mode == "auto":
        crf = crf_by_quality.get(quality, 20)
        cmd.extend(["-crf", str(crf), "-maxrate", f"{bitrate}k", "-bufsize", f"{bitrate * 2}k"])
    else:
        cmd.extend(
            [
                "-b:v",
                f"{bitrate}k",
                "-maxrate",
                f"{bitrate}k",
                "-bufsize",
                f"{bitrate * 2}k",
            ]
        )
    cmd.extend(
        [
            "-g",
            str(gop),
            "-keyint_min",
            str(gop),
            "-sc_threshold",
            "0",
        ]
    )
    if audio:
        cmd.extend(["-c:a", "aac", "-b:a", "160k", "-ar", "48000", "-ac", "2"])

    cmd.extend(
        [
            "-f",
            "segment",
            "-segment_time",
            segment_text,
            "-segment_format",
            "mpegts",
            "-reset_timestamps",
            "1",
            "-segment_start_number",
            "0",
            "-segment_list",
            str(session / "segments.csv"),
            "-segment_list_size",
            str(keep),
            str(session / "seg_%05d.ts"),
        ]
    )
    return cmd


def build_save_command(
    ffmpeg_path: Path | str,
    concat_list: Path | str,
    output_file: Path | str,
    *,
    has_audio: bool = False,
) -> list[str]:
    """Build the lossless concat command that turns segments into an MP4."""
    cmd: list[str] = [
        str(ffmpeg_path),
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-f",
        "concat",
        "-safe",
        "0",
        "-i",
        str(concat_list),
        "-c",
        "copy",
    ]
    if has_audio:
        cmd.extend(["-bsf:a", "aac_adtstoasc"])
    cmd.extend(
        [
            "-movflags",
            "+faststart",
            "-f",
            "mp4",
            str(output_file),
        ]
    )
    return cmd


def _concat_line(path: Path) -> str:
    # concat demuxer single-quote escaping; forward slashes work on Windows too.
    text = path.as_posix().replace("'", "'\\''")
    return f"file '{text}'\n"


def _log_tail(session: Path | None, max_chars: int = 400) -> str:
    if session is None:
        return ""
    try:
        text = (session / "ffmpeg.log").read_text(
            encoding="utf-8", errors="replace"
        ).strip()
    except OSError:
        return ""
    if len(text) > max_chars:
        text = text[-max_chars:]
    return " ".join(text.split())


def _capture_signature(cfg: dict[str, Any]) -> tuple[Any, ...]:
    return (
        int(cfg.get("buffer_seconds") or 60),
        int(cfg.get("capture_fps") or 60),
        int(cfg.get("capture_bitrate_kbps") or 12000),
        str(cfg.get("capture_rate_mode") or "cbr"),
        str(cfg.get("capture_quality") or "high"),
        bool(cfg.get("record_cursor", True)),
        str(cfg.get("capture_audio_device") or ""),
        str(cfg.get("capture_mic_device") or ""),
        bool(cfg.get("audio_output", bool(cfg.get("capture_audio_device")))),
        bool(cfg.get("audio_mic", bool(cfg.get("capture_mic_device")))),
        str(cfg.get("capture_mode") or "fullscreen").strip().lower(),
        _window_id(cfg),
        str(cfg.get("capture_window_title") or "").strip(),
    )


class NativeController:
    """FFmpeg-backed rolling replay buffer with an OBS-compatible API."""

    def __init__(
        self,
        *,
        ffmpeg_finder: Callable[[str], Path | None] | None = None,
        popen_factory: Callable[..., Any] | None = None,
        run_command: Callable[..., Any] | None = None,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        ring_root_factory: Callable[[], Path] | None = None,
        window_available: Callable[[int, str], bool] | None = None,
        segment_seconds: float = 2.0,
        startup_check_seconds: float = 0.15,
        save_timeout: float = 120.0,
    ) -> None:
        self._find_ffmpeg = ffmpeg_finder or winutil.find_ffmpeg_executable
        self._popen = popen_factory or self._default_popen
        self._run = run_command or winutil.run_hidden
        self._window_available = window_available or winutil.window_available
        self._clock = clock or time.time
        self._sleep = sleep or time.sleep
        self._ring_root = ring_root_factory or paths.ring_dir
        self._segment_seconds = max(0.1, float(segment_seconds))
        self._startup_check_seconds = max(0.0, float(startup_check_seconds))
        self._save_timeout = float(save_timeout)

        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._cfg: dict[str, Any] = {}
        self._process: Any = None
        self._session_dir: Path | None = None
        self._ffmpeg_path = ""
        self._state = "disconnected"
        self._message = "Built-in capture is not running"
        self._last_error = ""
        self._last_saved_path = ""
        self._saved_counter = 0

    @staticmethod
    def _default_popen(cmd: list[str], **kwargs) -> Any:
        if os.name == "nt":
            return capture_process.start_capture_process(cmd, **kwargs)
        return winutil.popen_hidden(cmd, **kwargs)

    # ------------------------------------------------------------ lifecycle
    def configure(self, cfg: dict[str, Any]) -> None:
        new_cfg = deepcopy(cfg)
        with self._lock:
            old_cfg = self._cfg
            self._cfg = new_cfg
            if self._process is not None and _capture_signature(
                old_cfg
            ) != _capture_signature(new_cfg):
                proc = self._process
                session = self._session_dir
                self._process = None
                self._session_dir = None
                self._ffmpeg_path = ""
                self._terminate_process(proc)
                self._remove_session(session)
                self._state = "disconnected"
                self._message = "Capture settings changed — click Start Capture."
                self._last_error = ""
                self._cond.notify_all()

    def _new_session_dir(self) -> Path:
        try:
            root = Path(self._ring_root())
            root.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(root, 0o700)
            except OSError:
                pass
            return Path(tempfile.mkdtemp(prefix="session_", dir=str(root)))
        except OSError as exc:
            raise ObsError(f"Could not create replay buffer folder: {exc}") from exc

    @staticmethod
    def _remove_session(session: Path | None) -> None:
        if session is None:
            return
        try:
            shutil.rmtree(session, ignore_errors=True)
        except Exception:
            pass

    @staticmethod
    def _terminate_process(proc: Any) -> None:
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    pass
                except Exception:
                    pass
            if proc.poll() is None:
                proc.kill()
                try:
                    proc.wait(timeout=1.0)
                except Exception:
                    pass
        except Exception:
            pass

    def _segment_files(self, session: Path | None) -> list[Path]:
        if session is None or not session.is_dir():
            return []
        numbered: list[tuple[int, Path]] = []
        try:
            entries = list(session.iterdir())
        except OSError:
            return []
        for entry in entries:
            match = _SEGMENT_RE.match(entry.name)
            if not match or not entry.is_file():
                continue
            numbered.append((int(match.group(1)), entry))
        numbered.sort(key=lambda item: item[0])
        return [entry for _index, entry in numbered]

    def _prune_locked(self) -> None:
        session = self._session_dir
        if session is None:
            return
        files = self._segment_files(session)
        keep = _keep_segment_count(self._cfg, self._segment_seconds)
        if len(files) <= keep:
            return
        for old in files[:-keep]:
            try:
                old.unlink()
            except OSError:
                pass

    def _is_window_mode_locked(self) -> bool:
        return (
            str(self._cfg.get("capture_mode") or "fullscreen").strip().lower()
            == "window"
        )

    def _window_source_lost_locked(self) -> bool:
        if not self._is_window_mode_locked():
            return False
        title = str(self._cfg.get("capture_window_title") or "").strip()
        if not title:
            return True
        try:
            return not bool(
                self._window_available(_window_id(self._cfg), title)
            )
        except Exception:
            return True

    def _set_source_error_locked(self, message: str) -> None:
        self._state = "error"
        self._message = message
        self._last_error = message
        self._cond.notify_all()

    def _mark_process_exited_locked(self, code: Any) -> None:
        self._process = None
        self._ffmpeg_path = ""
        session = self._session_dir
        self._session_dir = None
        detail = _log_tail(session)
        self._remove_session(session)
        if self._window_source_lost_locked():
            title = str(self._cfg.get("capture_window_title") or "?").strip()
            message = (
                f"Selected capture window '{title}' is no longer open — "
                "built-in capture stopped."
            )
        else:
            message = (
                f"Built-in capture stopped unexpectedly (FFmpeg exit code {code})."
            )
        if detail:
            message = f"{message} {detail}"
        self._state = "error"
        self._message = message
        self._last_error = message
        self._cond.notify_all()

    def _process_alive_locked(self) -> bool:
        proc = self._process
        if proc is None:
            return False
        try:
            code = proc.poll()
        except Exception as exc:
            self._mark_process_exited_locked(type(exc).__name__)
            return False
        if code is not None:
            self._mark_process_exited_locked(code)
            return False
        return True

    def _stop_for_lost_window_locked(self) -> None:
        proc = self._process
        session = self._session_dir
        self._process = None
        self._session_dir = None
        self._ffmpeg_path = ""
        self._terminate_process(proc)
        self._remove_session(session)
        title = str(self._cfg.get("capture_window_title") or "?").strip()
        self._set_source_error_locked(
            f"Selected capture window '{title}' was closed — capture stopped."
        )

    def refresh(self, cfg: dict[str, Any], *, allow_launch: bool = False) -> dict[str, Any]:
        del allow_launch  # Compatibility with ObsController's API.
        self.configure(cfg)
        with self._lock:
            if self._process is not None and self._process_alive_locked():
                if self._window_source_lost_locked():
                    self._stop_for_lost_window_locked()
                else:
                    self._prune_locked()
            return self.status()

    def start(self, cfg: dict[str, Any]) -> dict[str, Any]:
        self.configure(cfg)
        with self._lock:
            if self._process is not None and self._process_alive_locked():
                return self.status()
            if self._process is not None:
                self._mark_process_exited_locked("unknown")
            else:
                old_session = self._session_dir
                self._session_dir = None
                self._remove_session(old_session)

            try:
                capture_input_spec(self._cfg)
            except ValueError as exc:
                message = str(exc)
                self._set_source_error_locked(message)
                raise ObsError(message) from exc
            if self._is_window_mode_locked():
                title = str(self._cfg.get("capture_window_title") or "").strip()
                try:
                    available = bool(
                        self._window_available(_window_id(self._cfg), title)
                    )
                except Exception:
                    available = False
                if not available:
                    message = (
                        f"Selected capture window '{title}' is not open. "
                        "Choose another window in Settings or switch to Full desktop."
                    )
                    self._set_source_error_locked(message)
                    raise ObsError(message)

            ffmpeg = self._find_ffmpeg("")
            if ffmpeg is None:
                message = (
                    "FFmpeg was not found. Run the Clippiz installer or install "
                    "FFmpeg and add it to PATH."
                )
                self._state = "disconnected"
                self._message = message
                self._last_error = message
                raise ObsError(message)

            try:
                session = self._new_session_dir()
            except ObsError as exc:
                self._state = "error"
                self._message = str(exc)
                self._last_error = str(exc)
                raise

            cmd = build_capture_command(
                self._cfg,
                ffmpeg,
                session,
                segment_seconds=self._segment_seconds,
            )
            log_path = session / "ffmpeg.log"
            try:
                with open(log_path, "w", encoding="utf-8", errors="replace") as log_handle:
                    proc = self._popen(cmd, cwd=str(session), stderr=log_handle)
            except Exception as exc:
                self._remove_session(session)
                message = f"Could not start built-in capture: {exc}"
                self._state = "error"
                self._message = message
                self._last_error = message
                raise ObsError(message) from exc

            if self._startup_check_seconds > 0:
                try:
                    self._sleep(self._startup_check_seconds)
                except Exception:
                    pass
            code = None
            try:
                code = proc.poll()
            except Exception as exc:
                self._terminate_process(proc)
                self._remove_session(session)
                message = f"Could not start built-in capture: {exc}"
                self._state = "error"
                self._message = message
                self._last_error = message
                raise ObsError(message) from exc
            if code is not None:
                self._terminate_process(proc)
                detail = _log_tail(session)
                self._remove_session(session)
                message = (
                    f"Built-in capture failed to start (FFmpeg exit code {code})."
                )
                if detail:
                    message = f"{message} {detail}"
                else:
                    message += (
                        " Check that gdigrab is available and audio device names are valid."
                    )
                self._state = "error"
                self._message = message
                self._last_error = message
                raise ObsError(message)

            self._process = proc
            self._session_dir = session
            self._ffmpeg_path = str(ffmpeg)
            self._state = "running"
            if self._is_window_mode_locked():
                title = str(self._cfg.get("capture_window_title") or "").strip()
                self._message = (
                    f"Built-in capture is recording window '{title}' "
                    "(replay buffer rolling)."
                )
            else:
                self._message = (
                    "Built-in capture is recording (replay buffer rolling)."
                )
            self._last_error = ""
            self._cond.notify_all()
            return self.status()

    def stop(self, cfg: dict[str, Any]) -> dict[str, Any]:
        self.configure(cfg)
        with self._lock:
            proc = self._process
            session = self._session_dir
            self._process = None
            self._session_dir = None
            self._ffmpeg_path = ""
            self._terminate_process(proc)
            self._remove_session(session)
            self._state = "connected"
            self._message = "Built-in capture ready — Replay Buffer stopped."
            self._last_error = ""
            self._cond.notify_all()
            return self.status()

    def _ensure_running_locked(self) -> None:
        proc = self._process
        if proc is None:
            if self._state == "error" and self._last_error:
                raise ObsError(self._last_error)
            self._state = "disconnected"
            self._message = "Built-in capture is not running."
            raise ObsError("Capture is not running. Click Start Capture first.")
        if not self._process_alive_locked():
            raise ObsError(
                self._message or "Capture stopped unexpectedly. Click Start Capture first."
            )
        if self._window_source_lost_locked():
            self._stop_for_lost_window_locked()
            raise ObsError(self._last_error)

    def _next_clip_path(self, clips_dir: Path, timestamp: float) -> Path:
        stamp = time.strftime("%Y-%m-%d_%H-%M-%S", time.localtime(timestamp))
        base = f"Clippiz_{stamp}"
        candidate = clips_dir / f"{base}.mp4"
        suffix = 2
        while candidate.exists():
            candidate = clips_dir / f"{base}_{suffix}.mp4"
            suffix += 1
        return candidate

    def save(
        self, cfg: dict[str, Any], *, seconds: float | None = None
    ) -> str:
        self.configure(cfg)
        with self._lock:
            self._ensure_running_locked()
            session = self._session_dir
            files = self._segment_files(session)
            if len(files) < 2:
                raise ObsError(
                    "Replay buffer is still filling; try again in a moment."
                )
            # The newest segment is still open in FFmpeg; only use completed ones.
            completed = files[:-1]
            max_segments = _max_buffer_segments(self._cfg, self._segment_seconds)
            if seconds is not None:
                try:
                    requested = float(seconds)
                except (TypeError, ValueError, OverflowError) as exc:
                    raise ObsError(
                        "Save duration must be a positive number of seconds."
                    ) from exc
                if not math.isfinite(requested) or requested <= 0:
                    raise ObsError(
                        "Save duration must be a positive number of seconds."
                    )
                requested_segments = max(
                    1, int(math.ceil(requested / self._segment_seconds))
                )
                max_segments = min(max_segments, requested_segments)
            selected = completed[-max_segments:]
            if not selected:
                raise ObsError(
                    "Replay buffer is still filling; try again in a moment."
                )

            clips_dir = config.resolved_clips_dir(self._cfg)
            try:
                clips_dir.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise ObsError(
                    f"Could not create clips folder {clips_dir}: {exc}"
                ) from exc
            final_path = self._next_clip_path(clips_dir, self._clock())

            concat_path: Path | None = None
            temp_path: Path | None = None
            try:
                fd, concat_name = tempfile.mkstemp(
                    prefix="concat-", suffix=".txt", dir=str(session)
                )
                concat_path = Path(concat_name)
                with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
                    for segment in selected:
                        handle.write(_concat_line(segment))
                fd2, temp_name = tempfile.mkstemp(
                    prefix=".clippiz-", suffix=".part", dir=str(clips_dir)
                )
                temp_path = Path(temp_name)
                os.close(fd2)

                cmd = build_save_command(
                    self._ffmpeg_path or "ffmpeg",
                    concat_path,
                    temp_path,
                    has_audio=bool(_audio_devices(self._cfg)),
                )
                try:
                    result = self._run(cmd, timeout=self._save_timeout)
                except Exception as exc:
                    raise ObsError(f"Could not save clip: {exc}") from exc
                code = int(getattr(result, "returncode", 1))
                if code != 0:
                    detail = str(getattr(result, "stderr", "") or "").strip()
                    if len(detail) > 300:
                        detail = detail[-300:]
                    suffix = f": {detail}" if detail else ""
                    raise ObsError(
                        f"FFmpeg could not save the clip (exit code {code}){suffix}"
                    )
                try:
                    size = temp_path.stat().st_size
                except OSError:
                    size = 0
                if size <= 0:
                    raise ObsError("FFmpeg did not create a clip file.")
                try:
                    os.replace(temp_path, final_path)
                except OSError as exc:
                    raise ObsError(f"Could not finalize clip file: {exc}") from exc
                temp_path = None
            finally:
                if concat_path is not None:
                    try:
                        concat_path.unlink()
                    except OSError:
                        pass
                if temp_path is not None:
                    try:
                        temp_path.unlink()
                    except OSError:
                        pass

            self._last_saved_path = str(final_path)
            self._saved_counter += 1
            self._state = "running"
            self._message = "Built-in capture is recording (replay buffer rolling)."
            self._last_error = ""
            self._prune_locked()
            self._cond.notify_all()
            return str(final_path)

    def status(self) -> dict[str, Any]:
        # Deliberately lock-free: save() can hold self._lock for a long FFmpeg
        # concat. The status timer and IPC bridge must never freeze the UI
        # waiting for that lock; attribute reads are atomic under the GIL.
        running = self._process is not None and self._state == "running"
        return {
            "state": self._state,
            "message": self._message,
            "connected": running,
            "last_error": self._last_error,
            "last_saved_path": self._last_saved_path,
            "saved_counter": self._saved_counter,
        }

    def disconnect(self) -> None:
        with self._lock:
            proc = self._process
            session = self._session_dir
            self._process = None
            self._session_dir = None
            self._ffmpeg_path = ""
            self._terminate_process(proc)
            self._remove_session(session)
            self._state = "disconnected"
            self._message = "Built-in capture is not running."
            self._last_error = ""
            self._cond.notify_all()
