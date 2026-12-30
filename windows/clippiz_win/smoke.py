"""Built-executable end-to-end smoke test for Clippiz on Windows.

Invoked by the packaged ``Clippiz.exe selftest`` subcommand. It exercises the
real application window, settings persistence, tray integration, built-in
FFmpeg capture, global hotkey saving, IPC save, and the built-in player, then
writes a JSON report so CI can verify the actual shipped executable.
"""
from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path
from typing import Any


def _pump(app, seconds: float) -> None:
    deadline = time.monotonic() + max(0.0, float(seconds))
    while time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)


def _wait_for(app, condition, timeout: float) -> bool:
    deadline = time.monotonic() + max(0.0, float(timeout))
    while time.monotonic() < deadline:
        app.processEvents()
        try:
            if condition():
                return True
        except Exception:
            pass
        time.sleep(0.02)
    app.processEvents()
    try:
        return bool(condition())
    except Exception:
        return False


def _hotkey_keys(hotkey: str) -> list[int]:
    modifiers = {
        "CTRL": 0x11,
        "CONTROL": 0x11,
        "ALT": 0x12,
        "SHIFT": 0x10,
        "WIN": 0x5B,
        "META": 0x5B,
    }
    keys: list[int] = []
    for raw in str(hotkey or "").split("+"):
        token = raw.strip().upper()
        if not token:
            continue
        if token in modifiers:
            keys.append(modifiers[token])
        elif len(token) == 1 and token.isalpha():
            keys.append(ord(token))
        elif len(token) == 1 and token.isdigit():
            keys.append(ord(token))
        elif token.startswith("F") and token[1:].isdigit():
            number = int(token[1:])
            if 1 <= number <= 24:
                keys.append(0x70 + number - 1)
        else:
            raise ValueError(f"Unsupported hotkey token in smoke test: {raw!r}")
    if not keys:
        raise ValueError("Empty hotkey")
    return keys


def _send_hotkey(hotkey: str) -> None:
    if os.name != "nt":
        raise RuntimeError("Global hotkey injection requires Windows")
    user32 = ctypes.windll.user32
    keys = _hotkey_keys(hotkey)
    try:
        for vk in keys:
            scan = int(user32.MapVirtualKeyW(int(vk), 0))
            user32.keybd_event(int(vk), scan, 0, 0)
            time.sleep(0.03)
    finally:
        for vk in reversed(keys):
            scan = int(user32.MapVirtualKeyW(int(vk), 0))
            user32.keybd_event(int(vk), scan, 0x0002, 0)
            time.sleep(0.02)


def _write_report(report_path: str, report: dict[str, Any]) -> None:
    payload = json.dumps(report, indent=2, sort_keys=True)
    if report_path:
        target = Path(report_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(payload, encoding="utf-8")
    stream = sys.stdout
    if stream is not None:
        try:
            stream.write(payload + "\n")
            stream.flush()
        except Exception:
            pass


def run_selftest(report_path: str = "") -> int:
    """Run the packaged end-to-end smoke test and return a process exit code."""
    report: dict[str, Any] = {"ok": False, "steps": [], "errors": []}
    root = Path(tempfile.mkdtemp(prefix="clippiz-selftest-"))
    app = None
    window = None
    player = None
    patchers: list[Any] = []

    def step(name: str, ok: bool, detail: Any = "") -> None:
        report["steps"].append(
            {"name": name, "ok": bool(ok), "detail": str(detail)}
        )

    def fail(message: str) -> None:
        report["errors"].append(str(message))

    try:
        from PySide6.QtWidgets import QApplication, QDialog

        from . import config, library, paths, winutil
        from .ui import main_window as main_window_module
        from .ui import theme
        from .ui.player import PlayerWindow
        from .ui.settings_dialog import SettingsDialog
        from .ui.main_window import MainWindow

        data_dir = root / "data"
        clips_dir = root / "clips"
        data_dir.mkdir(parents=True, exist_ok=True)
        clips_dir.mkdir(parents=True, exist_ok=True)
        os.environ["CLIPPIZ_WIN_DATA_DIR"] = str(data_dir)
        os.environ["CLIPPIZ_WIN_CLIPS_DIR"] = str(clips_dir)

        ffmpeg = winutil.find_ffmpeg_executable()
        if ffmpeg is None:
            raise RuntimeError(
                "FFmpeg was not found; set CLIPPIZ_FFMPEG_PATH before running selftest"
            )
        ffprobe = winutil.find_sibling_tool(ffmpeg, "ffprobe")
        if ffprobe is None:
            raise RuntimeError("ffprobe was not found beside FFmpeg")
        step("ffmpeg_tools", True, f"{ffmpeg} | {ffprobe}")

        cfg_path = data_dir / "config.json"
        initial_cfg = config.normalize_config(
            {
                "clips_dir": str(clips_dir),
                "capture_engine": "builtin",
                "buffer_seconds": 6,
                "capture_fps": 15,
                "capture_bitrate_kbps": 1500,
                "capture_rate_mode": "cbr",
                "capture_quality": "high",
                "record_cursor": False,
                "audio_output": False,
                "audio_mic": False,
                "auto_categorize": False,
                "save_sound": "off",
                "start_with_windows": False,
                "hotkey": "Ctrl+Shift+S",
            }
        )
        config.save_config(initial_cfg, cfg_path)

        app = QApplication.instance() or QApplication(["clippiz-selftest"])
        app.setApplicationName("Clippiz")
        app.setApplicationDisplayName("Clippiz")
        app.setOrganizationName("Clippiz")
        app.setQuitOnLastWindowClosed(False)
        theme.apply_theme(app)

        warnings: list[str] = []
        from unittest import mock

        def capture_warning(_parent=None, title="", message="", *args, **kwargs):
            warnings.append(f"{title}: {message}")
            return 0

        for name in ("warning", "question", "information"):
            if not hasattr(main_window_module.QMessageBox, name):
                continue
            patcher = mock.patch.object(
                main_window_module.QMessageBox, name, side_effect=capture_warning
            )
            patcher.start()
            patchers.append(patcher)

        window = MainWindow(config_path=cfg_path, start_timers=True)
        window.show()
        _pump(app, 0.6)
        step("window_launch", window.isVisible(), f"{window.width()}x{window.height()}")

        # Settings persistence through the real Settings dialog and reload path.
        settings = SettingsDialog(window.cfg, window)
        try:
            settings._buffer_seconds.setValue(8)
            settings._capture_fps.setValue(20)
            settings._capture_bitrate.setValue(1750)
            settings._hotkey.setText("Ctrl+Shift+F9")
            settings._on_accept()
            if settings.result() != QDialog.DialogCode.Accepted:
                raise RuntimeError(
                    "Settings dialog rejected valid values: "
                    + str(settings._error_banner.text())
                )
            saved_cfg = config.save_config(
                settings.result_config(), cfg_path
            )
        finally:
            settings.deleteLater()
            _pump(app, 0.05)
        window.cfg = saved_cfg
        reload_result = window._reload_from_disk(sync_startup=False)
        if not reload_result.get("ok"):
            raise RuntimeError(
                f"Reload after settings save failed: {reload_result.get('error')}"
            )
        persisted = config.load_config(cfg_path)
        if (
            int(persisted.get("buffer_seconds") or 0) != 8
            or int(persisted.get("capture_fps") or 0) != 20
            or int(persisted.get("capture_bitrate_kbps") or 0) != 1750
            or str(persisted.get("hotkey") or "") != "Ctrl+Shift+F9"
        ):
            raise RuntimeError(f"Settings did not persist correctly: {persisted}")
        verify_dialog = SettingsDialog(persisted, window)
        try:
            if (
                verify_dialog._buffer_seconds.value() != 8
                or verify_dialog._capture_fps.value() != 20
                or verify_dialog._capture_bitrate.value() != 1750
                or verify_dialog._hotkey.text() != "Ctrl+Shift+F9"
            ):
                raise RuntimeError("Settings dialog did not load persisted values")
        finally:
            verify_dialog.deleteLater()
            _pump(app, 0.05)
        step(
            "settings_persistence",
            True,
            "buffer=8 fps=20 bitrate=1750 hotkey=Ctrl+Shift+F9",
        )

        # Hotkey registration after reload.
        if not window._hotkey_registered:
            raise RuntimeError(
                "Global hotkey was not registered: "
                + str(window.statusBar().currentMessage())
            )
        step("hotkey_registration", True, "Ctrl+Shift+F9")

        # Tray menu/state, and close-to-tray when the session has a tray.
        tray = window._tray
        tray_available = bool(window.tray_available)
        if tray is None:
            raise RuntimeError("Tray icon was not constructed")
        menu = tray.contextMenu()
        texts = [action.text() for action in (menu.actions() if menu else [])]
        if "Save Clip" not in texts or "Open clips folder" not in texts:
            raise RuntimeError(f"Tray menu is incomplete: {texts}")
        if tray_available:
            if not tray.isVisible():
                raise RuntimeError("Tray icon is not visible")
            window.show()
            _pump(app, 0.2)
            window.close()
            _pump(app, 0.3)
            if window.isVisible():
                raise RuntimeError("Closing the window did not hide to tray")
            window._show_window()
            _pump(app, 0.3)
            if not window.isVisible():
                raise RuntimeError("Tray activation did not restore the window")
            step("tray_close_to_tray", True, "hidden and restored via tray path")
        else:
            step(
                "tray_close_to_tray",
                True,
                "system tray unavailable in session; menu construction verified",
            )

        # Built-in capture start and ring segment production.
        start = window._start_capture_request(show_errors=False)
        if not start.get("ok"):
            raise RuntimeError(f"Start capture failed: {start.get('error')}")
        ring_root = paths.ring_dir()

        def segment_files() -> list[Path]:
            if not ring_root.is_dir():
                return []
            return sorted(ring_root.rglob("seg_*.ts"))

        _wait_for(
            app,
            lambda: len(segment_files()) >= 2
            or window._capture_state == "error",
            20.0,
        )
        if len(segment_files()) < 2:
            raise RuntimeError(
                "Capture did not produce replay segments: "
                f"state={window._capture_state!r} "
                f"status={window.controller.status()!r} "
                f"label={window._status_label.text()!r}"
            )
        step(
            "capture_start_segments",
            True,
            f"{len(segment_files())} segments in {ring_root}",
        )

        # Trigger saving with the newly recorded global hotkey.
        clips_before = set(clips_dir.rglob("*.mp4"))
        warnings.clear()
        _send_hotkey("Ctrl+Shift+F9")

        def hotkey_clip() -> Path | None:
            current = set(clips_dir.rglob("*.mp4"))
            new = sorted(current - clips_before)
            return new[0] if new else None

        _wait_for(
            app,
            lambda: hotkey_clip() is not None or bool(warnings),
            25.0,
        )
        if warnings:
            raise RuntimeError("Save warning/error: " + "; ".join(warnings))
        clip_path = hotkey_clip()
        if clip_path is None:
            raise RuntimeError(
                "Global hotkey did not save a clip: "
                f"hotkey={window.cfg.get('hotkey')!r} "
                f"status={window.controller.status()!r} "
                f"label={window._status_label.text()!r}"
            )
        if not clip_path.is_file() or clip_path.stat().st_size <= 0:
            raise RuntimeError(f"Saved clip is empty or missing: {clip_path}")
        probe = subprocess.run(
            [
                str(ffprobe),
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                str(clip_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if probe.returncode != 0:
            raise RuntimeError(f"ffprobe rejected saved clip: {probe.stderr}")
        try:
            duration = float((probe.stdout or "0").strip().splitlines()[0])
        except (ValueError, IndexError):
            duration = 0.0
        if duration <= 0.1:
            raise RuntimeError(
                f"Saved clip has invalid duration {duration!r}: {probe.stdout!r}"
            )
        step(
            "global_hotkey_save",
            True,
            f"{clip_path.name} ({clip_path.stat().st_size} bytes, {duration:.2f}s)",
        )

        # IPC status + save command used by CLI/automation/single instance.
        status = window.handle_instance_request({"cmd": "status"})
        if not status.get("ok") or not status.get("running"):
            raise RuntimeError(f"IPC status failed: {status}")
        clips_before = set(clips_dir.rglob("*.mp4"))
        warnings.clear()
        save_response = window.handle_instance_request({"cmd": "save"})
        if warnings:
            raise RuntimeError("IPC save warning/error: " + "; ".join(warnings))
        if not save_response.get("ok"):
            raise RuntimeError(f"IPC save failed: {save_response}")
        ipc_clip = None
        _wait_for(
            app,
            lambda: bool(set(clips_dir.rglob("*.mp4")) - clips_before),
            10.0,
        )
        new_ipc = sorted(set(clips_dir.rglob("*.mp4")) - clips_before)
        if not new_ipc:
            raise RuntimeError(f"IPC save produced no clip: {save_response}")
        ipc_clip = new_ipc[0]
        step(
            "ipc_status_save",
            True,
            f"status={status.get('state')} clip={ipc_clip.name}",
        )

        # Built-in player opens and loads the saved clip.
        player = PlayerWindow(
            clip_path,
            config_path=cfg_path,
            positions_path=data_dir / "positions.json",
        )
        player.show()
        _wait_for(
            app,
            lambda: player._duration_ms > 0 or player._media_error is not None,
            12.0,
        )
        if player._media_error:
            raise RuntimeError(f"Player failed to load clip: {player._media_error}")
        if player._duration_ms <= 0:
            raise RuntimeError("Player did not report a clip duration")
        player._details_btn.click()
        _pump(app, 0.25)
        if player._inspector.isHidden():
            raise RuntimeError("Player inspector did not open")
        player._toggle_play()
        _pump(app, 0.4)
        player._toggle_play()
        _pump(app, 0.15)
        step(
            "player_playback",
            True,
            f"duration_ms={player._duration_ms} title={player._title_label.text()}",
        )
        player.close()
        _pump(app, 0.1)
        player.deleteLater()
        player = None
        _pump(app, 0.1)

        stop = window._stop_capture_request(show_errors=False)
        if not stop.get("ok"):
            raise RuntimeError(f"Stop capture failed: {stop.get('error')}")
        step("capture_stop", True, stop.get("message", "stopped"))

        window.cfg.update(
            capture_mode="window",
            capture_window_id=int(window.winId()),
            capture_window_title=window.windowTitle(),
        )
        start = window._start_capture_request(show_errors=False)
        if not start.get("ok") or not _wait_for(app, lambda: len(segment_files()) >= 2, 20.0):
            raise RuntimeError(f"Selected-window capture failed: {window.controller.status()}")
        stop = window._stop_capture_request(show_errors=False)
        if not stop.get("ok"):
            raise RuntimeError(f"Selected-window capture could not stop: {stop}")
        step("selected_window_capture", True, "FFmpeg recorded the selected window handle.")

        report["ok"] = True
        return 0
    except Exception as exc:
        fail(f"{type(exc).__name__}: {exc}")
        report["traceback"] = traceback.format_exc()
        return 1
    finally:
        for patcher in reversed(patchers):
            try:
                patcher.stop()
            except Exception:
                pass
        try:
            if player is not None:
                player.close()
                player.deleteLater()
        except Exception:
            pass
        try:
            if window is not None:
                window._stop_capture_request(show_errors=False)
        except Exception:
            pass
        try:
            if window is not None:
                window._teardown_hotkey()
        except Exception:
            pass
        try:
            if window is not None:
                window._really_quit = True
                window.close()
                window.controller.disconnect()
        except Exception:
            pass
        try:
            if app is not None:
                app.processEvents()
        except Exception:
            pass
        try:
            shutil.rmtree(root, ignore_errors=True)
        except Exception:
            pass
        _write_report(report_path, report)
