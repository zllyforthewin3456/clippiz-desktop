"""Background capture daemon for Clippiz.

Owns the gpu-screen-recorder process and exposes a small JSON-lines control
socket (run/daemon.sock). The GUI and the ``clippiz save`` CLI are thin
clients of this daemon, so the hotkey works even when the window is closed.
"""
from __future__ import annotations

import argparse
import fcntl
import json
import logging
import os
import shutil
import signal
import socketserver
import subprocess
import sys
import threading
import time
from pathlib import Path

from . import (
    __version__,
    app_intelligence,
    config,
    desktop,
    gsr,
    maintenance,
    niri,
    paths,
    share,
    sounds,
    window_capture,
)

log = logging.getLogger("clippiz.daemon")

# Markers written by gpu-screen-recorder into logs/gsr.log.
_PORTAL_READY_MARKERS = (
    "pipewire negotiation finished",
)
_STARTUP_ERROR_MARKERS = (
    "desktop portal capture failed",
    "gsr_capture_start failed",
    "kms server died",
    "failed to setup pipewire",
    "failed to start recording",
    "Failed to start recording",
    "timed out waiting for pipewire negotiation",
)


def _clip_notification_args(
    notify: str, path: Path, *, size: str = "", error: str | None = None
) -> list[str]:
    if error:
        return [
            notify,
            "-a",
            "Clippiz",
            "-u",
            "critical",
            "-i",
            "dialog-error",
            "Clippiz — clip not saved",
            error[:400],
        ]
    return [
        notify,
        "-a",
        "Clippiz",
        "-i",
        "video-x-generic",
        "-t",
        "6000",
        "-A",
        "default=Open clip",
        "Clip saved",
        f"{path.name}{size}",
    ]


def notify_clip(path: str | Path, *, error: str | None = None) -> None:
    """Desktop notification via notify-send (best effort, never raises)."""
    notify = shutil.which("notify-send")
    if not notify:
        return
    path = Path(path)
    if error:
        args = _clip_notification_args(notify, path, error=error)
        try:
            subprocess.run(
                args,
                timeout=3,
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except (OSError, subprocess.SubprocessError):
            pass
        return
    size = ""
    try:
        bytes_size = path.stat().st_size
        size = f" · {bytes_size / (1024 * 1024):.1f} MB"
    except OSError:
        pass
    args = _clip_notification_args(notify, path, size=size)
    try:
        proc = subprocess.Popen(
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
        )
    except OSError:
        return

    def waiter() -> None:
        action = ""
        try:
            action, _stderr = proc.communicate(timeout=20)
        except subprocess.TimeoutExpired:
            try:
                proc.kill()
                proc.communicate(timeout=2)
            except (OSError, subprocess.SubprocessError):
                pass
        except (OSError, subprocess.SubprocessError):
            pass
        if str(action or "").strip() == "default":
            opener = shutil.which("xdg-open")
            if not opener:
                return
            try:
                child = subprocess.Popen(
                    [opener, str(path)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True,
                )
                threading.Thread(
                    target=child.wait, daemon=True, name="bm-notify-open-wait"
                ).start()
            except OSError:
                pass

    threading.Thread(target=waiter, daemon=True, name="bm-notify-wait").start()


def gallery_process_matches(
    args: list[str],
    proc_cwd: str | None,
    proc_root: str | None,
    entry: str,
    root: str,
    package_root: str,
) -> bool:
    """Return True when a /proc entry is a gallery process for this install."""
    if not args:
        return False
    entry_idx = None
    for idx, arg in enumerate(args):
        try:
            candidate = arg
            if not os.path.isabs(candidate) and proc_cwd:
                candidate = os.path.join(proc_cwd, candidate)
            if os.path.realpath(candidate) == entry:
                entry_idx = idx
                break
        except (OSError, ValueError):
            continue
    if entry_idx is None:
        return False
    rest = args[entry_idx + 1 :]
    if rest and rest[0] != "gui":
        return False
    if proc_root:
        try:
            return os.path.realpath(proc_root) == root
        except (OSError, ValueError):
            return False
    # No CLIPPIZ_ROOT override: only accept the default install root where the
    # package's code root and writable data root are the same directory.
    return package_root == root


class CaptureDaemon:
    def __init__(self) -> None:
        paths.ensure_dirs()
        self.cfg = config.load_config()
        self._state_lock = threading.RLock()
        self._save_lock = threading.Lock()
        # Serializes process transitions (start/stop gsr) so concurrent
        # restart/reload/watcher recovery can never spawn two gsr instances.
        self._capture_lock = threading.Lock()
        # Generation increments as soon as a capture start is requested (before
        # waiting for _capture_lock). This lets a manual restart supersede a
        # delayed automatic recovery instead of needlessly restarting twice.
        self._capture_generation = 0
        self._proc: subprocess.Popen | None = None
        self._proc_generation: int | None = None
        self._state = "starting"
        self._message = "Starting capture…"
        self._last_error = ""
        self._last_clip: dict | None = None
        self._capture_started_at: float | None = None
        self._save_in_progress = False
        self._stop_event = threading.Event()
        self._log_offset = 0
        self._log_buf = ""
        self._crash_times: list[float] = []
        self._shutdown_called = False
        self._shutting_down = False
        self._watch_thread: threading.Thread | None = None
        self._server: _ThreadingUnixServer | None = None
        self._tray: object | None = None
        self._tray_sync_key: tuple[str, str, str] | None = None
        self._window_target: window_capture.WindowInfo | None = None
        self._window_bound_generation: int | None = None
        self._window_bind_pending_generation: int | None = None
        self._window_check_at = 0.0
        self._active_profile: dict | None = None
        self._active_profile_key = ""
        self._profile_candidate_key = ""
        self._profile_candidate_since = 0.0
        self._profile_check_at = 0.0
        self._effective_cfg: dict = self.cfg
        self._last_context_window: window_capture.WindowInfo | None = None
        self._run_storage_maintenance("startup")

    # ---------- helpers ----------

    def _profiles_enabled(self) -> bool:
        return (
            desktop.is_niri_session()
            and bool(self.cfg.get("app_profiles_enabled", True))
            and bool(self.cfg.get("app_profiles"))
        )

    def _context_tracking_enabled(self) -> bool:
        return desktop.is_niri_session() and (
            self._profiles_enabled()
            or bool(self.cfg.get("auto_categorize"))
            or bool(self.cfg.get("clip_name_template"))
        )

    def _query_context_window(
        self, timeout: float = 1.0
    ) -> tuple[window_capture.WindowInfo | None, bool]:
        """Return (context_window, query_ok).

        ``query_ok`` is False when niri failed, so callers can avoid treating a
        transient lookup failure as "no matching app" (which would restart
        capture back to global settings). Specific App/Game capture always uses
        its stable captured target.
        """
        with self._state_lock:
            mode = self.cfg.get("capture_mode", "fullscreen")
            target = self._window_target if mode == "window" else None
            if target is not None:
                return target, True
        try:
            window, ok = window_capture.query_focused_window(timeout=timeout)
        except Exception:  # noqa: BLE001 - context lookup is best effort
            return None, False
        if not ok:
            return None, False
        if window is None:
            return None, True
        if app_intelligence.is_self_window(window):
            with self._state_lock:
                last = self._last_context_window
            if last is not None:
                return last, True
            try:
                windows = window_capture.list_windows(timeout=timeout)
            except Exception:  # noqa: BLE001
                return None, True
            other = [
                candidate
                for candidate in windows
                if not app_intelligence.is_self_window(candidate)
            ]
            if not other:
                return None, True
            recent = max(
                other, key=lambda item: (item.focus_timestamp, item.id)
            )
            with self._state_lock:
                self._last_context_window = recent
            return recent, True
        with self._state_lock:
            self._last_context_window = window
        return window, True

    def _current_context_window(
        self, timeout: float = 1.0
    ) -> window_capture.WindowInfo | None:
        """Window used for profiles/naming/categories at this moment."""
        window, ok = self._query_context_window(timeout=timeout)
        if ok:
            return window
        with self._state_lock:
            return self._last_context_window

    def _match_app_profile(
        self, window: window_capture.WindowInfo | None
    ) -> dict | None:
        if not self._profiles_enabled():
            return None
        return app_intelligence.find_profile(
            window,
            self.cfg.get("app_profiles") or [],
            enabled=bool(self.cfg.get("app_profiles_enabled", True)),
        )

    def _run_storage_maintenance(self, reason: str) -> list[Path]:
        """Apply clip retention and log low-disk warnings (best effort)."""
        try:
            removed = maintenance.enforce_retention(self.cfg)
        except Exception:  # noqa: BLE001 - cleanup must never break capture
            log.exception("Storage retention failed (%s)", reason)
            removed = []
        if removed:
            log.info(
                "Retention (%s) deleted %d clip(s): %s",
                reason,
                len(removed),
                ", ".join(p.name for p in removed[:5]),
            )
        try:
            stale = maintenance.cleanup_stale_temp_files()
            if stale:
                log.info(
                    "Housekeeping (%s) removed %d stale temp file(s)",
                    reason,
                    len(stale),
                )
        except Exception:  # noqa: BLE001 - cleanup must never break capture
            log.debug("Stale temp cleanup failed (%s)", reason, exc_info=True)
        try:
            old_shares = share.prune_share_cache()
            if old_shares:
                log.info(
                    "Housekeeping (%s) removed %d stale share cache file(s)",
                    reason,
                    len(old_shares),
                )
        except Exception:  # noqa: BLE001 - cleanup must never break capture
            log.debug("Share cache cleanup failed (%s)", reason, exc_info=True)
        warning = maintenance.disk_space_warning(self.cfg)
        if warning:
            log.warning("Storage (%s): %s", reason, warning)
        return removed

    def _set_state(self, state: str, message: str, last_error: str | None = None) -> None:
        with self._state_lock:
            self._state = state
            self._message = message
            if last_error is not None:
                self._last_error = last_error
        self._sync_tray()

    # ---------- system tray ----------

    def _start_tray(self) -> None:
        if os.environ.get("CLIPPIZ_NO_TRAY", "0").lower() in (
            "1",
            "true",
            "yes",
            "on",
        ):
            log.info("Tray service disabled by CLIPPIZ_NO_TRAY")
            return
        try:
            from .tray import TrayService

            tray = TrayService(
                on_activate=self._open_gallery,
                on_quit=self._quit_from_tray,
                on_save=self._save_from_tray,
                on_toggle_capture=self._toggle_capture_from_tray,
                on_save_seconds=self._save_seconds_from_tray,
                on_open_folder=self._open_clips_folder_from_tray,
            )
            with self._state_lock:
                state = self._state
                message = self._message or self._last_error
            tray.set_capture_state(state, message)
            tray.start()
            self._tray = tray
        except Exception as exc:  # noqa: BLE001 - tray is optional
            log.debug("Tray service unavailable: %r", exc)
            self._tray = None

    def _sync_tray(self) -> None:
        tray = self._tray
        if tray is None:
            return
        try:
            with self._state_lock:
                state = self._state
                message = self._message or self._last_error
                if (
                    state == "running"
                    and self.cfg.get("capture_mode") == "window"
                    and self._window_target is not None
                ):
                    message = (
                        f"Capturing {window_capture.window_label(self._window_target)}"
                    )
                last_name = ""
                if self._last_clip and self._last_clip.get("path"):
                    last_name = Path(str(self._last_clip["path"])).name
            key = (state, message, last_name)
            if key == self._tray_sync_key:
                return
            self._tray_sync_key = key
            tray.set_capture_state(state, message)
            tray.set_last_clip(last_name)
        except Exception:  # noqa: BLE001 - never break capture
            pass

    def _stop_tray(self) -> None:
        tray = self._tray
        self._tray = None
        self._tray_sync_key = None
        if tray is not None:
            try:
                tray.stop()
            except Exception:  # noqa: BLE001
                pass

    def _open_gallery(self) -> None:
        """Tray click: open or focus the gallery window."""
        env = os.environ.copy()
        env["CLIPPIZ_ROOT"] = str(paths.ROOT)
        try:
            subprocess.Popen(
                [sys.executable, str(paths.ENTRYPOINT), "gui"],
                cwd=str(paths.ROOT),
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            log.warning("Could not open gallery from tray: %s", exc)

    def _save_from_tray(self) -> None:
        """Tray menu Save Clip: save on a worker thread so D-Bus stays responsive."""
        self._save_seconds_from_tray(None)

    def _save_seconds_from_tray(self, seconds: int | None) -> None:
        if self._shutdown_called:
            return
        threading.Thread(
            target=self._save_from_tray_worker,
            args=(seconds,),
            daemon=True,
            name="bm-tray-save",
        ).start()

    def _save_from_tray_worker(self, seconds: int | None = None) -> None:
        try:
            clip = self.save(seconds=seconds)
            log.info(
                "Clip saved from tray%s: %s",
                f" (last {seconds}s)" if seconds else "",
                clip.get("filename", "?"),
            )
        except Exception as exc:  # noqa: BLE001 - notify, never kill tray loop
            log.warning("Tray save failed: %s", exc)
            notify_clip("", error=str(exc))

    def _open_clips_folder_from_tray(self) -> None:
        if self._shutdown_called:
            return
        def worker() -> None:
            try:
                paths.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
                opener = shutil.which("xdg-open")
                if not opener:
                    raise RuntimeError("xdg-open is not installed")
                subprocess.Popen(
                    [opener, str(paths.CLIPS_DIR)],
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    start_new_session=True,
                    close_fds=True,
                )
            except Exception as exc:  # noqa: BLE001 - notify, never kill tray loop
                log.warning("Could not open clips folder from tray: %s", exc)
                notify_clip("", error=f"Could not open clips folder: {exc}")
        threading.Thread(target=worker, daemon=True, name="bm-tray-folder").start()

    def _toggle_capture_from_tray(self) -> None:
        """Tray menu Start/Stop Capture: toggle capture on a worker thread."""
        if self._shutdown_called:
            return
        threading.Thread(
            target=self._toggle_capture_from_tray_worker,
            daemon=True,
            name="bm-tray-capture",
        ).start()

    def _toggle_capture_from_tray_worker(self) -> None:
        with self._state_lock:
            state = self._state
        try:
            if state in ("running", "starting"):
                self.stop_capture("tray")
            else:
                self.restart_capture("tray")
        except Exception as exc:  # noqa: BLE001 - notify, never kill tray loop
            log.warning("Tray capture toggle failed: %s", exc)
            notify_clip("", error=str(exc))

    def _quit_from_tray(self) -> None:
        """Tray menu Quit: close gallery windows, stop capture, exit daemon."""
        if self._shutdown_called:
            return
        threading.Thread(
            target=self._quit_from_tray_worker,
            daemon=True,
            name="bm-tray-quit",
        ).start()

    def _quit_from_tray_worker(self) -> None:
        log.info("Quit requested from system tray")
        try:
            self._close_gallery_windows()
        except Exception:  # noqa: BLE001 - still shut down
            log.debug("Could not enumerate gallery processes", exc_info=True)
        self.request_shutdown()

    def _close_gallery_windows(self) -> None:
        """SIGTERM gallery processes belonging to this exact app root."""
        entry = os.path.realpath(str(paths.ENTRYPOINT))
        root = os.path.realpath(str(paths.ROOT))
        package_root = os.path.realpath(str(paths.PACKAGE_ROOT))
        my_pid = os.getpid()
        try:
            proc_entries = list(Path("/proc").iterdir())
        except OSError:
            return
        for pid_dir in proc_entries:
            if not pid_dir.name.isdigit():
                continue
            pid = int(pid_dir.name)
            if pid == my_pid:
                continue
            try:
                raw_cmd = (pid_dir / "cmdline").read_bytes()
            except OSError:
                continue
            args = [
                part.decode("utf-8", "replace")
                for part in raw_cmd.split(b"\0")
                if part
            ]
            if not args:
                continue
            try:
                proc_cwd = os.readlink(pid_dir / "cwd")
            except OSError:
                proc_cwd = None
            try:
                env_raw = (pid_dir / "environ").read_bytes()
            except OSError:
                continue
            env_map: dict[str, str] = {}
            for item in env_raw.split(b"\0"):
                if b"=" in item:
                    key, value = item.split(b"=", 1)
                    env_map[key.decode("utf-8", "replace")] = value.decode(
                        "utf-8", "replace"
                    )
            if not gallery_process_matches(
                args,
                proc_cwd,
                env_map.get("CLIPPIZ_ROOT"),
                entry,
                root,
                package_root,
            ):
                continue
            try:
                os.kill(pid, signal.SIGTERM)
                log.info("Asked gallery process %s to exit", pid)
            except OSError:
                continue

    def _stop_proc(self, proc: subprocess.Popen | None, grace: float = 4.0) -> None:
        if proc is None:
            return
        if proc.poll() is not None:
            return
        try:
            proc.send_signal(signal.SIGINT)
        except (ProcessLookupError, OSError):
            return
        try:
            proc.wait(timeout=grace)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            proc.terminate()
            proc.wait(timeout=2.0)
            return
        except (subprocess.TimeoutExpired, OSError):
            pass
        try:
            proc.kill()
            proc.wait(timeout=2.0)
        except (OSError, subprocess.TimeoutExpired):
            log.warning("gsr process %s did not exit after SIGKILL", getattr(proc, "pid", "?"))

    def _remove_gsr_socket(self) -> None:
        try:
            paths.GSR_SOCK.unlink()
        except FileNotFoundError:
            pass
        except OSError as exc:
            log.debug("could not remove gsr socket: %s", exc)

    def _drain_log_locked(self) -> str:
        """Read newly appended gsr log bytes (call with state lock held)."""
        text, new_offset = gsr.read_new_log(self._log_offset)
        self._log_offset = new_offset
        if text:
            self._log_buf = (self._log_buf + text)[-32768:]
        return text

    # ---------- capture process ----------

    def start_capture(
        self,
        *,
        expected_generation: int | None = None,
        expected_proc: subprocess.Popen | None = None,
    ) -> None:
        """Start gsr according to current config (stopping any old instance)."""
        with self._state_lock:
            if self._shutting_down:
                log.info("Not starting capture: daemon is shutting down")
                return
            if expected_proc is not None:
                # A deferred profile switch is valid only if the exact capture
                # instance is still current and no save started in between.
                if (
                    self._proc is not expected_proc
                    or (
                        expected_generation is not None
                        and self._capture_generation != expected_generation
                    )
                    or self._save_in_progress
                ):
                    log.info(
                        "Skipping capture restart: capture changed or save in progress"
                    )
                    return
            elif expected_generation is not None:
                # A watcher recovery is valid only if no newer manual start
                # request superseded the crashed process while it was waiting.
                if self._capture_generation != expected_generation or self._proc is not None:
                    return
            self._capture_generation += 1
            generation = self._capture_generation

        with self._capture_lock:
            with self._state_lock:
                if self._shutting_down or generation != self._capture_generation:
                    return
                old = self._proc
                self._proc = None
                self._proc_generation = None
            self._stop_proc(old)
            self._remove_gsr_socket()

            with self._state_lock:
                if self._shutting_down or generation != self._capture_generation:
                    return
                self._window_target = None
                self._window_bound_generation = None
                self._window_bind_pending_generation = None
                self._window_check_at = 0.0
            if not paths.GSR_BIN.exists():
                self._set_state("error", "Capture engine missing", gsr.download_hint())
                log.error(gsr.download_hint())
                return

            cfg = self.cfg
            mode = cfg.get("capture_mode", "fullscreen")
            target: window_capture.WindowInfo | None = None
            if mode == "window":
                if not desktop.is_niri_session():
                    self._set_state(
                        "error", "Window capture unavailable",
                        "Specific App/Game requires niri. Choose Full Screen in "
                        "Settings → Capture. On Wayland you can pick a single "
                        "window if your desktop's screen picker offers it.",
                    )
                    return
                try:
                    target = window_capture.resolve_window(
                        int(cfg.get("capture_window_id") or 0),
                        str(cfg.get("capture_window_app_id") or ""),
                        str(cfg.get("capture_window_title") or ""),
                    )
                except window_capture.WindowCaptureError as exc:
                    self._set_state("error", "Window capture unavailable", str(exc))
                    log.error("Window capture unavailable: %s", exc)
                    return
                if target is None:
                    app = str(cfg.get("capture_window_app_id") or "").strip()
                    title = str(cfg.get("capture_window_title") or "").strip()
                    wanted = (
                        f"{app} — {title}" if app and title else (title or app or f"window #{cfg.get('capture_window_id')}")
                    )
                    message = (
                        f"Selected application window is no longer available ({wanted}). "
                        "Open Settings → Capture and choose another window, or switch to Full Screen."
                    )
                    self._set_state("error", "Selected window unavailable", message)
                    log.error("Selected window unavailable: %s", message)
                    return

            profile = None
            context_window: window_capture.WindowInfo | None = None
            if mode == "window" and target is not None:
                context_window = target
            if self._context_tracking_enabled():
                if context_window is None:
                    context_window = self._current_context_window(timeout=1.0)
                profile = self._match_app_profile(context_window)
            cfg = app_intelligence.effective_config(self.cfg, profile)
            with self._state_lock:
                self._active_profile = profile
                self._active_profile_key = app_intelligence.profile_key(profile)
                self._profile_candidate_key = self._active_profile_key
                self._profile_candidate_since = 0.0
                self._profile_check_at = 0.0
                self._effective_cfg = cfg
                if context_window is not None:
                    self._last_context_window = context_window
            if profile is not None:
                log.info(
                    "Using app profile %s for capture",
                    profile.get("name") or profile.get("match_app_id") or "profile",
                )

            if mode != "window" and gsr.requires_kms_server(cfg):
                if not gsr.kms_server_has_capability():
                    message = (
                        "Direct monitor capture needs CAP_SYS_ADMIN on "
                        "gsr-kms-server. Open Settings → Capture → Direct monitor "
                        "permission → Grant… and enter your own Linux account "
                        "password (not the root password), or choose Portal picker "
                        "as the capture source."
                    )
                    self._set_state(
                        "error", "Direct monitor permission needed", message
                    )
                    log.error("Direct monitor permission needed: %s", message)
                    return

            # Invalid/empty/oversized leftover tokens would make gsr log a
            # useless restored-token attempt; drop them before each start so a
            # successful picker can save a fresh token.
            paths.prepare_portal_tokens()
            cmd = gsr.build_command(cfg)
            portal = gsr.capture_source(cfg) == "portal"
            if mode == "window" and target is not None:
                initial_msg = (
                    "Waiting for screen picker… choose “niri Dynamic Cast Target” "
                    f"to capture {window_capture.window_label(target)}"
                )
            elif portal:
                initial_msg = "Waiting for screen picker… (choose a monitor/window in the dialog)"
            else:
                initial_msg = "Starting capture…"
            with self._state_lock:
                self._state = "starting"
                self._message = initial_msg
                self._last_error = ""
                self._log_buf = ""
                self._capture_started_at = None
                self._window_target = target
                self._window_bound_generation = None
                self._window_bind_pending_generation = None
                self._window_check_at = 0.0
                try:
                    paths.GSR_LOG.parent.mkdir(parents=True, exist_ok=True)
                    self._log_offset = paths.GSR_LOG.stat().st_size if paths.GSR_LOG.exists() else 0
                except OSError:
                    self._log_offset = 0
            self._sync_tray()

            log.info("Starting gsr: %s", " ".join(cmd))
            try:
                with open(paths.GSR_LOG, "ab", buffering=0) as log_fh:
                    os.fchmod(log_fh.fileno(), 0o600)
                    proc = subprocess.Popen(
                        cmd,
                        stdin=subprocess.DEVNULL,
                        stdout=log_fh,
                        stderr=subprocess.STDOUT,
                        cwd=str(paths.ROOT),
                        env=paths.child_env(),
                        start_new_session=True,
                    )
            except OSError as exc:
                with self._state_lock:
                    self._active_profile = None
                    self._active_profile_key = ""
                    self._effective_cfg = self.cfg
                self._set_state("error", "Could not start capture engine", str(exc))
                log.exception("Failed to spawn gsr")
                return

            with self._state_lock:
                superseded = self._shutting_down or generation != self._capture_generation
                if not superseded:
                    self._proc = proc
                    self._proc_generation = generation
                    self._capture_started_at = time.time()
            if superseded:
                self._stop_proc(proc)
                self._remove_gsr_socket()
                return
            log.info("gsr started with pid %s", proc.pid)

    def restart_capture(
        self,
        reason: str = "manual",
        *,
        expected_proc: subprocess.Popen | None = None,
        expected_generation: int | None = None,
    ) -> None:
        log.info("Restarting capture (%s)", reason)
        self.start_capture(
            expected_generation=expected_generation,
            expected_proc=expected_proc,
        )

    def stop_capture(self, reason: str = "requested") -> None:
        """Stop recording/replay buffer but keep the daemon alive.

        Increment the generation before taking the capture lock so a pending
        start or watcher auto-recovery cannot revive (or race) this deliberate
        stop. ``state`` becomes ``stopped`` and can be resumed with the normal
        ``restart`` command.
        """
        log.info("Stopping capture (%s)", reason)
        with self._state_lock:
            if self._shutting_down:
                raise RuntimeError("Clippiz is shutting down")
            if self._save_in_progress:
                raise RuntimeError(
                    "A clip is being saved; wait for it to finish before stopping capture"
                )
            self._capture_generation += 1
        with self._capture_lock:
            with self._state_lock:
                old = self._proc
                self._proc = None
                self._proc_generation = None
                self._capture_started_at = None
                self._log_buf = ""
                self._crash_times.clear()
                self._state = "stopped"
                self._message = "Capture stopped"
                self._last_error = ""
                self._window_target = None
                self._window_bound_generation = None
                self._window_bind_pending_generation = None
                self._active_profile = None
                self._active_profile_key = ""
                self._profile_candidate_key = ""
                self._profile_candidate_since = 0.0
                self._effective_cfg = self.cfg
            self._stop_proc(old)
            self._remove_gsr_socket()
        self._sync_tray()
        log.info("Capture stopped")

    def _monitor_failed(
        self,
        message: str,
        failed_proc: subprocess.Popen | None = None,
        failed_generation: int | None = None,
        *,
        title: str = "Capture failed",
    ) -> None:
        with self._capture_lock:
            with self._state_lock:
                if failed_generation is not None and self._capture_generation != failed_generation:
                    # A newer start/restart was requested after the watcher saw
                    # this startup failure; let that transition own the state.
                    return
                if failed_proc is not None and self._proc is not failed_proc:
                    # A newer capture (manual restart) replaced this process;
                    # do not clobber its state with the old startup failure.
                    return
                proc = self._proc
                self._proc = None
                self._proc_generation = None
                self._capture_started_at = None
                self._window_target = None
                self._window_bound_generation = None
                self._window_bind_pending_generation = None
                self._active_profile = None
                self._active_profile_key = ""
                self._profile_candidate_key = ""
                self._profile_candidate_since = 0.0
                self._effective_cfg = self.cfg
            self._stop_proc(proc)
            self._remove_gsr_socket()
            self._set_state("error", title, message or "Capture engine stopped")
            log.error("%s: %s", title, message)

    def _start_window_binding(
        self,
        proc: subprocess.Popen,
        generation: int,
        target: window_capture.WindowInfo,
    ) -> None:
        def worker() -> None:
            try:
                ok, err = window_capture.bind_dynamic_cast_window(target.id)
            except Exception as exc:  # noqa: BLE001
                ok, err = False, f"Could not target selected window: {exc}"
            if ok:
                with self._capture_lock:
                    with self._state_lock:
                        if (
                            self._shutting_down
                            or self._proc is not proc
                            or self._capture_generation != generation
                        ):
                            return
                        self._state = "running"
                        self._message = "Capturing"
                        self._last_error = ""
                        self._capture_started_at = time.time()
                        self._window_target = target
                        self._window_bound_generation = generation
                        self._window_bind_pending_generation = None
                        self._window_check_at = time.monotonic()
                self._sync_tray()
                log.info(
                    "Window capture running: %s", window_capture.window_label(target)
                )
            else:
                with self._state_lock:
                    if self._window_bind_pending_generation == generation:
                        self._window_bind_pending_generation = None
                if not self._shutting_down:
                    self._monitor_failed(
                        err, proc, generation, title="Window capture stopped"
                    )

        threading.Thread(
            target=worker, daemon=True, name="bm-window-bind"
        ).start()

    def _check_profile_switch(
        self,
        proc: subprocess.Popen,
        generation: int,
    ) -> None:
        window, ok = self._query_context_window(timeout=0.75)
        if not ok:
            # Transient niri failure: keep the current capture/profile as-is.
            with self._state_lock:
                self._profile_candidate_key = ""
                self._profile_candidate_since = 0.0
            return
        profile = self._match_app_profile(window)
        key = app_intelligence.profile_key(profile)
        now = time.monotonic()
        trigger = False
        profile_name = ""
        with self._state_lock:
            if (
                self._shutting_down
                or self._proc is not proc
                or self._capture_generation != generation
                or self._state != "running"
            ):
                return
            if key == self._active_profile_key:
                if profile != self._active_profile:
                    self._active_profile = profile
                self._profile_candidate_key = key
                self._profile_candidate_since = 0.0
                return
            if self._save_in_progress or self._save_lock.locked():
                # Never restart capture while a save is waiting on gsr.
                self._profile_candidate_key = key
                self._profile_candidate_since = now
                return
            if (
                key != self._profile_candidate_key
                or not self._profile_candidate_since
            ):
                self._profile_candidate_key = key
                self._profile_candidate_since = now
                return
            if now - self._profile_candidate_since < 1.0:
                return
            trigger = True
            self._profile_candidate_since = 0.0
            profile_name = str((profile or {}).get("name") or "Default")
        if not trigger:
            return
        log.info("App profile changed to %s; restarting capture", profile_name)
        try:
            self.restart_capture(
                f"app profile: {profile_name}",
                expected_proc=proc,
                expected_generation=generation,
            )
        except Exception as exc:  # noqa: BLE001 - watcher must keep running
            log.warning("Could not switch app profile: %s", exc)

    def _watcher(self) -> None:
        while not self._stop_event.is_set():
            with self._state_lock:
                capture_active = self._proc is not None or self._state == "starting"
            if self._stop_event.wait(0.25 if capture_active else 0.5):
                break
            auto_restart = False
            auto_restart_generation: int | None = None
            start_failed: str | None = None
            start_failed_proc: subprocess.Popen | None = None
            start_failed_generation: int | None = None
            bind_request: (
                tuple[subprocess.Popen, int, window_capture.WindowInfo] | None
            ) = None
            window_probe: (
                tuple[window_capture.WindowInfo, subprocess.Popen, int] | None
            ) = None
            profile_probe: tuple[subprocess.Popen, int] | None = None
            with self._state_lock:
                proc = self._proc
                proc_generation = self._proc_generation
                if proc is None:
                    continue
                rc = proc.poll()
                if rc is not None:
                    uptime = time.time() - (self._capture_started_at or time.time())
                    self._proc = None
                    self._proc_generation = None
                    self._capture_started_at = None
                    if self._stop_event.is_set():
                        continue
                    self._drain_log_locked()
                    err = gsr.find_error_line(self._log_buf) or f"gpu-screen-recorder exited with code {rc}"
                    now = time.time()
                    self._crash_times = [t for t in self._crash_times if now - t < 120]
                    if uptime >= 3.0 and len(self._crash_times) < 3:
                        self._crash_times.append(now)
                        self._state = "starting"
                        self._message = "Recovering capture…"
                        self._last_error = err
                        auto_restart = True
                        auto_restart_generation = proc_generation
                        log.warning("gsr exited unexpectedly (code %s) after %.1fs; restarting: %s", rc, uptime, err)
                    else:
                        self._state = "error"
                        self._message = "Capture failed"
                        self._last_error = err
                        log.error("gsr exited (code %s) after %.1fs: %s", rc, uptime, err)
                else:
                    self._drain_log_locked()
                    if self._state == "starting":
                        text = self._log_buf
                        if any(marker in text for marker in _PORTAL_READY_MARKERS):
                            # gsr has written the restore token by this point.
                            # Tighten it immediately even if an old daemon
                            # version was running with a permissive umask.
                            paths.tighten_private_files()
                            if self.cfg.get("capture_mode") == "window":
                                target = self._window_target
                                if target is None:
                                    start_failed = "No application window target is configured"
                                    start_failed_proc = proc
                                    start_failed_generation = proc_generation
                                    self._state = "error"
                                    self._message = "Window capture stopped"
                                    self._last_error = start_failed
                                elif (
                                    self._window_bound_generation != proc_generation
                                    and self._window_bind_pending_generation
                                    != proc_generation
                                ):
                                    self._message = (
                                        "Switching niri Dynamic Cast Target to the "
                                        "selected window…"
                                    )
                                    self._window_bind_pending_generation = (
                                        proc_generation
                                    )
                                    bind_request = (proc, proc_generation, target)
                            else:
                                self._state = "running"
                                self._message = "Capturing"
                                self._last_error = ""
                                self._capture_started_at = time.time()
                                log.info("Capture is running")
                        elif any(marker in text for marker in _STARTUP_ERROR_MARKERS):
                            start_failed = gsr.find_error_line(text) or "Capture failed to start"
                            start_failed_proc = proc
                            start_failed_generation = proc_generation
                            self._state = "error"
                            self._message = "Capture failed"
                            self._last_error = start_failed
                        elif (
                            gsr.capture_source(self._effective_cfg) != "portal"
                            and gsr.ipc_connect_alive()
                        ):
                            # Direct capture has no portal marker; once its IPC
                            # socket is up and no startup error was logged, it's live.
                            self._state = "running"
                            self._message = "Capturing"
                            self._last_error = ""
                            self._capture_started_at = time.time()
                            log.info("Capture is running")
                    elif self._state == "running":
                        # Reset crash budget once capture has been healthy for a while.
                        started = self._capture_started_at or time.time()
                        if self._crash_times and time.time() - started > 30.0:
                            self._crash_times.clear()

                    if (
                        self._state in ("starting", "running")
                        and self.cfg.get("capture_mode") == "window"
                        and self._window_target is not None
                    ):
                        now_mono = time.monotonic()
                        if now_mono - self._window_check_at >= 1.0:
                            self._window_check_at = now_mono
                            window_probe = (
                                self._window_target,
                                proc,
                                proc_generation,
                            )
                    if (
                        self._state == "running"
                        and self._profiles_enabled()
                        and proc_generation is not None
                    ):
                        now_mono = time.monotonic()
                        if now_mono - self._profile_check_at >= 0.75:
                            self._profile_check_at = now_mono
                            profile_probe = (proc, proc_generation)
            self._sync_tray()

            if window_probe is not None:
                probe_target, probe_proc, probe_generation = window_probe
                probe_error: str | None = None
                try:
                    found = window_capture.find_window(probe_target.id)
                except window_capture.WindowCaptureError as exc:
                    probe_error = (
                        f"Could not verify selected application window: {exc}"
                    )
                else:
                    if found is None:
                        probe_error = (
                            "Selected application window is no longer available "
                            f"({window_capture.window_label(probe_target)}). "
                            "Capture stopped safely; no full-screen fallback."
                        )
                if probe_error is not None:
                    self._monitor_failed(
                        probe_error,
                        probe_proc,
                        probe_generation,
                        title="Window capture stopped",
                    )
                    continue

            if bind_request is not None:
                self._start_window_binding(*bind_request)

            if profile_probe is not None:
                self._check_profile_switch(*profile_probe)

            if auto_restart:
                if not self._stop_event.wait(1.5):
                    self.start_capture(expected_generation=auto_restart_generation)
            elif start_failed is not None:
                self._monitor_failed(start_failed, start_failed_proc, start_failed_generation)

    # ---------- commands ----------

    def status(self) -> dict:
        with self._state_lock:
            proc = self._proc
            alive = bool(proc is not None and proc.poll() is None)
            uptime = 0.0
            if self._state == "running" and self._capture_started_at:
                uptime = max(0.0, time.time() - self._capture_started_at)
            cfg_view = self._effective_cfg
            return {
                "version": __version__,
                "state": self._state,
                "message": self._message,
                "last_error": self._last_error,
                "last_clip": self._last_clip,
                "gsr_pid": proc.pid if alive else None,
                "uptime": round(uptime, 1),
                "save_in_progress": self._save_in_progress,
                "hotkey": self.cfg.get("hotkey"),
                "capture_source": gsr.capture_source(cfg_view),
                "capture_mode": cfg_view.get("capture_mode", "fullscreen"),
                "capture_window_id": (
                    self._window_target.id
                    if self._window_target is not None
                    else self.cfg.get("capture_window_id", 0)
                ),
                "capture_window_app_id": (
                    self._window_target.app_id
                    if self._window_target is not None
                    else self.cfg.get("capture_window_app_id", "")
                ),
                "capture_window_title": (
                    self._window_target.title
                    if self._window_target is not None
                    else self.cfg.get("capture_window_title", "")
                ),
                "buffer_seconds": cfg_view.get("buffer_seconds"),
                "fps": cfg_view.get("fps"),
                "encoder": cfg_view.get("encoder"),
                "codec": cfg_view.get("codec"),
                "portal_token_saved": paths.portal_token_ready(
                    self.cfg.get("capture_mode", "fullscreen")
                ),
                "active_profile": (
                    str(self._active_profile.get("name") or "")
                    if isinstance(self._active_profile, dict)
                    else None
                ),
                "failures_recent": len(self._crash_times),
                "shutting_down": self._shutting_down,
            }

    def save(self, seconds: int | None = None, restart_replay: bool | None = None) -> dict:
        if not self._save_lock.acquire(blocking=False):
            raise RuntimeError("A clip is already being saved")
        try:
            with self._state_lock:
                state = self._state
                message = self._message
                last_error = self._last_error
                self._save_in_progress = True
            if state != "running":
                detail = last_error or message or "capture is not ready"
                raise RuntimeError(f"Capture is not running ({detail})")
            if seconds is not None:
                try:
                    seconds = int(seconds)
                except (TypeError, ValueError) as exc:
                    raise ValueError("seconds must be an integer") from exc
                if seconds <= 0:
                    raise ValueError("seconds must be greater than 0")
            save_window: window_capture.WindowInfo | None = None
            save_profile: dict | None = None
            context_holder: list[window_capture.WindowInfo | None] = [None]
            context_thread: threading.Thread | None = None
            if self._context_tracking_enabled():
                # Query the focused app in parallel with gsr writing the clip
                # so niri IPC latency is hidden behind the save itself. The
                # window used is still the one focused when Save was pressed.
                def fetch_context() -> None:
                    try:
                        context_holder[0] = self._current_context_window(timeout=0.8)
                    except Exception:  # noqa: BLE001 - context is best effort
                        context_holder[0] = None

                context_thread = threading.Thread(
                    target=fetch_context,
                    daemon=True,
                    name="bm-save-context",
                )
                context_thread.start()
            try:
                saved_path = gsr.save_replay(seconds=seconds, restart_replay=restart_replay)
            except Exception as exc:
                log.error("Saving replay failed: %s", exc)
                # The caller reports the failure (CLI critical notification,
                # gallery toast); notifying here too would double-notify.
                raise RuntimeError(str(exc)) from exc
            if context_thread is not None:
                context_thread.join(timeout=1.0)
                save_window = context_holder[0]
                save_profile = self._match_app_profile(save_window)
            path = Path(saved_path)
            if not path.exists():
                # The reply is supposed to arrive after the file is fully saved,
                # but give slow filesystems a brief moment.
                for _ in range(10):
                    if path.exists():
                        break
                    time.sleep(0.1)
            if desktop.is_niri_session() and (
                save_window is not None
                or save_profile is not None
                or self.cfg.get("auto_categorize")
                or self.cfg.get("clip_name_template")
            ):
                try:
                    organized = app_intelligence.organize_saved_clip(
                        path,
                        window=save_window,
                        profile=save_profile,
                        cfg=self.cfg,
                    )
                    if organized != path:
                        log.info("Organized clip as %s", organized)
                        path = organized
                except Exception:  # noqa: BLE001 - organizing must not lose a clip
                    log.warning("Could not rename/categorize saved clip", exc_info=True)
            paths.tighten_file(path, 0o600)
            filename = path.name
            try:
                size = path.stat().st_size
            except OSError:
                size = 0
            profile_name = (
                str(save_profile.get("name") or "")
                if isinstance(save_profile, dict)
                else ""
            )
            clip = {
                "path": str(path),
                "filename": filename,
                "size": size,
                "saved_at": time.time(),
                "app_id": save_window.app_id if save_window is not None else "",
                "profile": profile_name,
            }
            with self._state_lock:
                self._last_clip = clip
            self._sync_tray()
            log.info("Saved clip %s (%d bytes)", path, size)
            notify_clip(path)
            try:
                sounds.play_save_sound(
                    self.cfg.get("save_sound") or "chime",
                    self.cfg.get("save_sound_file") or "",
                )
            except Exception:  # noqa: BLE001 - sound is best effort
                log.debug("Could not play clip-saved sound")
            self._run_storage_maintenance("save")
            return clip
        finally:
            with self._state_lock:
                self._save_lock.release()
                self._save_in_progress = False

    def reload(self) -> dict:
        new_cfg = config.load_config()
        on_niri = desktop.is_niri_session()
        if on_niri:
            niri.write_binds(new_cfg["hotkey"])
        with self._state_lock:
            old_cfg = self.cfg
            self.cfg = new_cfg
            changed = sorted(
                key
                for key in config.RESTART_KEYS
                if old_cfg.get(key) != new_cfg.get(key)
                and not (
                    key == "capture_source"
                    and gsr.capture_source(old_cfg) == gsr.capture_source(new_cfg)
                )
            )
            hotkey_changed = old_cfg.get("hotkey") != new_cfg.get("hotkey")
            stopped = self._state == "stopped"
            if stopped or (not changed and self._active_profile is None):
                self._effective_cfg = new_cfg
        result = {
            "changed": changed,
            "hotkey_changed": hotkey_changed,
            "hotkey_file_updated": bool(on_niri and hotkey_changed),
            "restarted": False,
            "stopped": stopped,
        }
        # Do not unexpectedly start recording when the user deliberately
        # stopped capture; the updated config takes effect on the next start.
        if changed and not stopped:
            self.restart_capture("config changed: " + ", ".join(changed))
            result["restarted"] = True
        self._run_storage_maintenance("reload")
        log.info("Config reloaded: %s", result)
        return result

    def request_shutdown(self) -> None:
        if self._shutdown_called:
            return
        self._shutdown_called = True
        # Flagged immediately so clients (ensure_daemon) never mistake a dying
        # daemon for a healthy one while it finishes flushing/stopping gsr.
        self._shutting_down = True
        threading.Timer(0.1, self._stop_event.set).start()

    def dispatch(self, cmd: str, data: dict | None) -> dict:
        data = data or {}
        if cmd == "status":
            return self.status()
        if cmd == "shutdown":
            self.request_shutdown()
            return {"stopping": True}
        if cmd == "ping":
            return {"pong": True}
        if self._shutting_down:
            raise RuntimeError("Clippiz is shutting down")
        if cmd == "save":
            return self.save(seconds=data.get("seconds"), restart_replay=data.get("restart_replay"))
        if cmd == "reload":
            return self.reload()
        if cmd == "restart":
            self.restart_capture("requested")
            return {"restarting": True}
        if cmd == "stop-capture":
            self.stop_capture("requested")
            return {"stopped": True}
        raise ValueError(f"Unknown command: {cmd}")

    # ---------- server lifecycle ----------

    def serve(self) -> int:
        paths.ensure_dirs()
        lock_fh = open(paths.DAEMON_LOCK, "a+")
        # A daemon spawned by client.ensure_daemon passes a wait budget so it
        # can take over from an old daemon that is still stopping gsr (the old
        # process keeps the flock until gsr has exited). Direct/manual starts
        # (env unset) still fail fast when another daemon is alive.
        try:
            wait_lock = max(0.0, float(os.environ.get("CLIPPIZ_DAEMON_WAIT_LOCK", "0") or 0))
        except ValueError:
            wait_lock = 0.0
        lock_deadline = time.monotonic() + wait_lock
        while True:
            try:
                fcntl.flock(lock_fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if time.monotonic() >= lock_deadline:
                    log.error("Another Clippiz daemon is already running")
                    lock_fh.close()
                    return 0
                time.sleep(0.15)

        # We hold the lock: any existing socket is stale.
        for sock_path in (paths.DAEMON_SOCK, paths.GSR_SOCK):
            try:
                sock_path.unlink()
            except FileNotFoundError:
                pass
        try:
            paths.DAEMON_PID.write_text(str(os.getpid()) + "\n", encoding="utf-8")
        except OSError:
            pass

        if desktop.is_niri_session():
            try:
                niri.write_binds(self.cfg["hotkey"])
            except Exception as exc:  # keep capturing if bind file can't be written
                log.error("Could not write niri binds file: %s", exc)

        server = _ThreadingUnixServer(str(paths.DAEMON_SOCK), _RequestHandler)
        server.daemon_ref = self
        self._server = server
        server_thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.5},
                                         name="daemon-socket", daemon=True)
        server_thread.start()
        self._watch_thread = threading.Thread(target=self._watcher, name="gsr-watcher", daemon=True)
        self._watch_thread.start()

        auto_start = os.environ.get("CLIPPIZ_START_CAPTURE", "0").lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        if not auto_start:
            with self._state_lock:
                self._state = "stopped"
                self._message = "Capture stopped"
                self._last_error = ""
        self._start_tray()

        log.info(
            "Clippiz daemon %s started (pid %s); capture_mode=%s source=%s",
            __version__,
            os.getpid(),
            self.cfg.get("capture_mode", "fullscreen"),
            self.cfg.get("capture_source", "portal"),
        )
        if auto_start:
            self.start_capture()
        else:
            log.info("Capture not started automatically; waiting for Start capture")

        try:
            while not self._stop_event.wait(1.0):
                pass
        except KeyboardInterrupt:
            pass
        finally:
            log.info("Shutting down daemon")
            self._shutting_down = True
            self._stop_event.set()
            try:
                server.shutdown()
                server.server_close()
            except Exception:
                pass
            # The control socket goes away before gsr is stopped, so clients
            # never send new commands to a half-shut-down daemon. The flock is
            # still held until gsr is gone and is released last.
            for p in (paths.DAEMON_SOCK, paths.DAEMON_PID):
                try:
                    p.unlink()
                except FileNotFoundError:
                    pass
                except OSError:
                    pass
            with self._capture_lock:
                with self._state_lock:
                    proc = self._proc
                    self._proc = None
                    self._proc_generation = None
                self._stop_proc(proc)
                self._remove_gsr_socket()
            self._stop_tray()
            try:
                lock_fh.close()
            except OSError:
                pass
        return 0


class _ThreadingUnixServer(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    allow_reuse_address = True
    daemon_ref: CaptureDaemon | None = None


class _RequestHandler(socketserver.StreamRequestHandler):
    def handle(self) -> None:
        self.request.settimeout(5.0)
        try:
            raw = self.rfile.readline(1024 * 1024)
        except (OSError, TimeoutError):
            return
        if not raw:
            return
        reply: dict
        try:
            req = json.loads(raw.decode("utf-8", errors="replace"))
            if not isinstance(req, dict):
                raise ValueError("Request must be a JSON object")
            cmd = req.get("cmd")
            if not isinstance(cmd, str):
                raise ValueError("Missing command")
            daemon = self.server.daemon_ref  # type: ignore[attr-defined]
            data = daemon.dispatch(cmd, req.get("data") if isinstance(req.get("data"), dict) else None)
            reply = {"ok": True, "data": data}
            if cmd == "shutdown":
                reply = {"ok": True, "data": {"stopping": True}}
        except Exception as exc:
            reply = {"ok": False, "error": str(exc)}
        try:
            self.wfile.write((json.dumps(reply) + "\n").encode("utf-8"))
            self.wfile.flush()
        except OSError:
            pass


def setup_logging() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def run_daemon_foreground() -> int:
    # gsr persists the portal restore token under config/ and unfortunately
    # logs its value. Ensure token and newly created capture files are private.
    os.umask(0o077)
    setup_logging()
    daemon = CaptureDaemon()

    def _handle_signal(signum, _frame):
        log.info("Received signal %s", signum)
        daemon._stop_event.set()

    signal.signal(signal.SIGTERM, _handle_signal)
    signal.signal(signal.SIGINT, _handle_signal)
    return daemon.serve()
