"""Entry point and CLI for the Windows Clippiz app."""
from __future__ import annotations

import argparse
import json
import os
import sys
import threading
import time
import traceback
from pathlib import Path

from . import (
    __version__,
    config,
    console,
    diagnostics,
    instance,
    library,
    paths,
    winutil,
)
from .backend import create_controller
from .obs import ObsError

CLI_CONTROL_TIMEOUT = instance.CONTROL_REQUEST_TIMEOUT
CLI_RESTART_TIMEOUT = instance.RESTART_REQUEST_TIMEOUT
CLI_SAVE_TIMEOUT = instance.SAVE_REQUEST_TIMEOUT


def _run_save_cli(seconds: int | None = None, *, quiet: bool = False) -> int:
    if seconds is not None and int(seconds) <= 0:
        print(
            "Clippiz: Save duration must be greater than 0 seconds.",
            file=sys.stderr,
        )
        return 2
    request: dict = {"cmd": "save"}
    if seconds is not None:
        request["seconds"] = int(seconds)
    # Prefer asking the already-running app (works for built-in capture, and
    # keeps auto-categorization, sounds and tray notifications consistent).
    try:
        response = instance.request_existing(
            request, timeout=CLI_SAVE_TIMEOUT
        )
    except instance.InstanceUnavailable:
        response = None
    except instance.InstanceError as exc:
        print(f"Clippiz: {exc}", file=sys.stderr)
        return 1
    if response is not None:
        if not response.get("ok"):
            print(
                f"Clippiz: {response.get('error') or 'Save failed'}",
                file=sys.stderr,
            )
            return 1
        saved_path = str(response.get("path") or "")
        if not quiet:
            if saved_path:
                print(f"Saved clip: {saved_path}")
            else:
                print("Save requested.")
        return 0

    # No running GUI instance: preserve the direct legacy OBS CLI save.
    cfg = config.load_config()
    controller = create_controller(cfg)
    try:
        if seconds is not None:
            saved_path = controller.save(cfg, seconds=int(seconds))
        else:
            saved_path = controller.save(cfg)
        if not quiet:
            if saved_path:
                print(f"Saved clip: {saved_path}")
            else:
                print("Save requested.")
        return 0
    except ObsError as exc:
        if str(cfg.get("capture_engine") or "builtin").lower() != "obs":
            print(
                "Clippiz is not running. Launch Clippiz and start capture first.",
                file=sys.stderr,
            )
        else:
            print(f"Clippiz: {exc}", file=sys.stderr)
        return 1
    finally:
        controller.disconnect()


def _print_instance_error(exc: instance.InstanceError) -> None:
    print(f"Clippiz: {exc}", file=sys.stderr)


def _run_status_cli(*, as_json: bool = False) -> int:
    try:
        response = instance.request_existing(
            {"cmd": "status"}, timeout=instance.DEFAULT_REQUEST_TIMEOUT
        )
    except instance.InstanceUnavailable:
        if as_json:
            print(
                json.dumps(
                    {
                        "running": False,
                        "ok": False,
                        "error": "Clippiz is not running",
                    },
                    indent=2,
                    sort_keys=True,
                )
            )
        else:
            print("Clippiz is not running.")
        return 1
    except instance.InstanceError as exc:
        if as_json:
            print(
                json.dumps(
                    {"running": False, "ok": False, "error": str(exc)},
                    indent=2,
                    sort_keys=True,
                )
            )
        else:
            _print_instance_error(exc)
        return 1
    if as_json:
        print(json.dumps(response, indent=2, sort_keys=True))
        return 0 if response.get("ok") else 1
    if not response.get("ok"):
        print(
            f"Clippiz: {response.get('error') or 'Status failed'}",
            file=sys.stderr,
        )
        return 1
    profile = str(response.get("active_profile") or "") or "Default"
    lines = [
        f"State:        {response.get('state') or 'unknown'}",
        f"Message:      {response.get('message') or ''}",
        f"Engine:       {response.get('capture_engine') or 'builtin'}",
        f"Capture:      {response.get('capture_source') or ''}",
        f"Profile:      {profile}",
        f"Busy:         {'yes' if response.get('busy') else 'no'}",
        f"Saved:        {response.get('saved_counter') or 0} clip(s)",
        f"Last clip:    {response.get('last_saved_path') or '-'}",
        f"Config:       {response.get('config_path') or ''}",
        f"Clips dir:    {response.get('clips_dir') or ''}",
        f"Hotkey:       {response.get('hotkey') or ''}",
        f"Startup:      {'enabled' if response.get('start_with_windows') else 'disabled'}",
    ]
    print("\n".join(lines))
    return 0


def _run_control_cli(command: str) -> int:
    timeouts = {
        "start-capture": CLI_CONTROL_TIMEOUT,
        "stop-capture": CLI_CONTROL_TIMEOUT,
        "restart": CLI_RESTART_TIMEOUT,
        "reload": CLI_CONTROL_TIMEOUT,
        "show": instance.DEFAULT_REQUEST_TIMEOUT,
        "quit": instance.DEFAULT_REQUEST_TIMEOUT,
    }
    try:
        response = instance.request_existing(
            {"cmd": command},
            timeout=timeouts.get(command, CLI_CONTROL_TIMEOUT),
        )
    except instance.InstanceUnavailable:
        message = "Clippiz is not running."
        if command == "quit":
            print(message)
            return 0
        print(f"{message} Launch Clippiz first.", file=sys.stderr)
        return 1
    except instance.InstanceError as exc:
        _print_instance_error(exc)
        return 1
    if not response.get("ok"):
        print(
            f"Clippiz: {response.get('error') or f'{command} failed'}",
            file=sys.stderr,
        )
        return 1
    if command == "start-capture":
        print(response.get("message") or "Capture started.")
    elif command == "stop-capture":
        print("Capture stopped.")
    elif command == "restart":
        print(response.get("message") or "Capture restarted.")
    elif command == "reload":
        changed = [str(item) for item in (response.get("changed") or [])]
        if changed:
            print("Reloaded; changed: " + ", ".join(changed))
        else:
            print("Reloaded; nothing changed.")
        if response.get("restarted"):
            print("Capture restarted.")
        warning = str(response.get("warning") or "")
        if warning:
            print(f"Warning: {warning}", file=sys.stderr)
    elif command == "show":
        print("Focused the running Clippiz window.")
    elif command == "quit":
        print(response.get("message") or "Clippiz is quitting.")
    else:
        print(response.get("message") or "Done.")
    return 0


def _run_clips_cli(*, as_json: bool = False, category: str | None = None) -> int:
    cfg = config.load_config()
    clips_dir = config.resolved_clips_dir(cfg)
    try:
        clips = library.scan_clips(clips_dir, library.ALL_CATEGORIES)
    except Exception as exc:
        print(f"Clippiz: could not scan clips folder: {exc}", file=sys.stderr)
        return 1
    if category is not None:
        wanted = category.strip().casefold()
        if wanted in ("", "uncategorized", "uncategorised"):
            clips = [clip for clip in clips if not clip.category]
        else:
            clips = [
                clip
                for clip in clips
                if clip.category.casefold() == wanted
            ]
    if as_json:
        payload = [
            {
                "name": clip.name,
                "path": str(clip.path),
                "category": clip.category,
                "duration": clip.duration,
                "size": clip.size,
                "mtime": clip.mtime,
                "date": library.format_date(clip.mtime),
            }
            for clip in clips
        ]
        print(json.dumps(payload, indent=2, sort_keys=True))
        return 0
    if not clips:
        print(f"No clips in {clips_dir}")
        return 0
    for clip in clips:
        display = (
            f"{clip.category}/{clip.name}"
            if clip.category
            else clip.name
        )
        print(
            f"{library.format_date(clip.mtime)}  "
            f"{library.format_size(clip.size):>10}  "
            f"{library.format_duration(clip.duration):>7}  {display}"
        )
    return 0


def _run_doctor_cli() -> int:
    fails = 0
    warns = 0

    def report(kind: str, label: str, detail: str = "") -> None:
        nonlocal fails, warns
        if kind == "FAIL":
            fails += 1
        elif kind == "WARN":
            warns += 1
        suffix = f": {detail}" if detail else ""
        print(f"[{kind}] {label}{suffix}")

    print(f"Clippiz {__version__} doctor (Windows)")
    print(f"Config file: {paths.config_file()}")
    cfg = config.normalize_config({})
    cfg_path = paths.config_file()
    try:
        if cfg_path.exists():
            raw = json.loads(cfg_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("config must be a JSON object")
            cfg = config.normalize_config(raw)
            report("PASS", "Config loadable", f"{cfg_path} ({len(cfg)} settings)")
        else:
            report(
                "PASS",
                "Config loadable",
                f"{cfg_path} (not created yet; defaults are valid)",
            )
    except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as exc:
        report("FAIL", "Config loadable", f"{cfg_path}: {exc}")
        cfg = config.normalize_config({})

    clips_dir = config.resolved_clips_dir(cfg)
    try:
        if clips_dir.is_dir():
            if os.access(clips_dir, os.W_OK):
                report("PASS", "Clips folder writable", str(clips_dir))
            else:
                report("FAIL", "Clips folder writable", str(clips_dir))
        else:
            parent = clips_dir
            while not parent.exists() and parent.parent != parent:
                parent = parent.parent
            if parent.is_dir() and os.access(parent, os.W_OK):
                report(
                    "PASS",
                    "Clips folder",
                    f"{clips_dir} (not created yet; parent is writable)",
                )
            else:
                report(
                    "FAIL",
                    "Clips folder",
                    f"{clips_dir} (parent is not writable)",
                )
    except OSError as exc:
        report("FAIL", "Clips folder", str(exc))

    ffmpeg = winutil.find_ffmpeg_executable()
    if ffmpeg is None:
        report(
            "FAIL",
            "FFmpeg",
            "not found (set CLIPPIZ_FFMPEG_PATH or use bundled Clippiz.exe)",
        )
    else:
        try:
            result = winutil.run_hidden(
                [str(ffmpeg), "-version"], timeout=5.0
            )
            if int(getattr(result, "returncode", 1)) == 0:
                first = (
                    str(getattr(result, "stdout", "") or "")
                    .splitlines()
                    or [""]
                )[0].strip()
                report(
                    "PASS",
                    "FFmpeg",
                    f"{ffmpeg}" + (f" ({first[:120]})" if first else ""),
                )
            else:
                report(
                    "FAIL",
                    "FFmpeg runnable",
                    f"{ffmpeg} exited with code {getattr(result, 'returncode', '?')}",
                )
        except Exception as exc:
            report("FAIL", "FFmpeg runnable", f"{ffmpeg}: {exc}")

    ffprobe = winutil.find_sibling_tool(ffmpeg, "ffprobe")
    if ffprobe is None:
        report(
            "WARN",
            "ffprobe",
            "not found (durations, metadata, trim, merge and info may be unavailable)",
        )
    else:
        report("PASS", "ffprobe", str(ffprobe))
    ffplay = winutil.find_sibling_tool(ffmpeg, "ffplay")
    if ffplay is None:
        report("WARN", "ffplay", "not found (external playback fallback may be unavailable)")
    else:
        report("PASS", "ffplay", str(ffplay))

    obs_engine = str(cfg.get("capture_engine") or "builtin").lower() == "obs"
    obs_path = winutil.find_obs_executable(str(cfg.get("obs_path") or ""))
    if obs_path is not None:
        report("PASS", "OBS Studio (optional legacy)", str(obs_path))
    elif obs_engine:
        report(
            "WARN",
            "OBS Studio (optional legacy)",
            "selected as capture engine but obs64.exe was not found",
        )
    else:
        report(
            "PASS",
            "OBS Studio (optional legacy)",
            "not found (built-in capture does not require OBS)",
        )

    if winutil.IS_WINDOWS:
        startup_cmd = winutil.read_start_with_windows_command()
        if startup_cmd:
            report("PASS", "Start with Windows", startup_cmd)
        elif bool(cfg.get("start_with_windows")):
            report(
                "WARN",
                "Start with Windows",
                "enabled in config but no HKCU Run entry is present",
            )
        else:
            report("PASS", "Start with Windows", "disabled")
    else:
        report("PASS", "Start with Windows", "Windows only (not applicable)")

    try:
        instance.request_existing(
            {"cmd": "ping"}, timeout=0.5
        )
        report("PASS", "Running app", "single-instance IPC responding")
    except instance.InstanceUnavailable:
        report(
            "WARN",
            "Running app",
            "not running (CLI control/status commands need a running Clippiz)",
        )
    except instance.InstanceError as exc:
        report("WARN", "Running app", str(exc))

    print(f"\nSummary: {fails} failure(s), {warns} warning(s)")
    return 1 if fails else 0


def _start_instance_server(window):
    """Start the local IPC listener and bridge requests onto the Qt UI thread."""
    from PySide6.QtCore import QObject, Signal, Slot

    class _Bridge(QObject):
        requested = Signal(object, object)

        def __init__(self, target) -> None:
            super().__init__(target)
            self._target = target
            self.requested.connect(self._handle)

        @Slot(object, object)
        def _handle(self, message, box) -> None:
            try:
                box["response"] = self._target.handle_instance_request(message)
            except Exception as exc:  # never let a bad request kill the UI
                box["response"] = {
                    "ok": False,
                    "error": str(exc) or type(exc).__name__,
                }
            finally:
                box["event"].set()

    bridge = _Bridge(window)

    def handler(message):
        cmd = str(message.get("cmd") or "")
        wait = instance.bridge_wait_timeout(cmd)
        box = {"event": threading.Event(), "response": None}
        bridge.requested.emit(message, box)
        if not box["event"].wait(wait):
            return {"ok": False, "error": "Clippiz is busy; try again in a moment."}
        return box["response"] or {"ok": False, "error": "No response"}

    server = instance.InstanceServer(handler)
    try:
        server.start()
    except instance.InstanceUnavailable:
        return None, bridge, "unavailable"
    except instance.InstanceError as exc:
        return None, bridge, str(exc)
    return server, bridge, ""


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clippiz",
        description="Clippiz — local game clipping software for Windows.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"Clippiz {__version__}",
    )
    parser.add_argument(
        "--minimized",
        action="store_true",
        help="Start hidden in the system tray",
    )
    sub = parser.add_subparsers(dest="command")

    gui = sub.add_parser("gui", help="Open the gallery GUI")
    gui.add_argument(
        "--minimized",
        action="store_true",
        dest="gui_minimized",
        help="Open hidden in the system tray",
    )

    save = sub.add_parser(
        "save", help="Save a clip from the running app (or direct legacy OBS)"
    )
    save.add_argument(
        "positional_seconds",
        nargs="?",
        type=int,
        default=None,
        help="Save only roughly the last N seconds",
    )
    save.add_argument(
        "--seconds",
        type=int,
        default=None,
        help="Save only roughly the last N seconds",
    )
    save.add_argument(
        "--quiet",
        action="store_true",
        help="Do not print success output",
    )

    status = sub.add_parser("status", help="Show running app/capture status")
    status.add_argument("--json", action="store_true", help="Print JSON")

    sub.add_parser("start-capture", help="Start capture in the running app")
    sub.add_parser("stop-capture", help="Stop capture in the running app")
    sub.add_parser("restart", help="Restart capture in the running app")
    sub.add_parser(
        "reload", help="Re-read config and apply it in the running app"
    )
    sub.add_parser("show", help="Focus the running Clippiz window")
    sub.add_parser("open", help="Focus the running Clippiz window")
    sub.add_parser("quit", help="Quit the running Clippiz app")

    clips = sub.add_parser("clips", help="List saved clips (works offline)")
    clips.add_argument("--json", action="store_true", help="Print JSON")
    clips.add_argument(
        "--category",
        default=None,
        help="Only show clips in this category (or 'uncategorized')",
    )

    sub.add_parser(
        "doctor",
        help="Check config, clips folder, FFmpeg/ffprobe/ffplay, OBS, startup",
    )
    selftest = sub.add_parser(
        "selftest",
        help="Run the built-in end-to-end Windows smoke self-test",
    )
    selftest.add_argument(
        "--report",
        default="",
        help="Write the JSON self-test report to this path",
    )
    return parser


def _forward_to_starting_instance(
    launch_request: dict, *, timeout: float = 8.0
) -> int | None:
    """Try to hand a second cold launch to an instance that is still starting."""
    deadline = time.monotonic() + timeout
    while True:
        try:
            existing = instance.request_existing(
                launch_request, timeout=0.5
            )
        except instance.InstanceUnavailable:
            existing = None
        except instance.InstanceError as exc:
            print(f"Clippiz: {exc}", file=sys.stderr)
            return 1
        if existing is not None:
            return 0 if existing.get("ok") else 1
        if time.monotonic() >= deadline:
            return None
        time.sleep(0.1)


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    console.setup_frozen_console(raw_argv)
    console.configure_stream_errors()
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.command == "selftest":
        from .smoke import run_selftest

        return run_selftest(args.report)
    if args.command == "save":
        seconds = (
            args.seconds
            if args.seconds is not None
            else args.positional_seconds
        )
        return _run_save_cli(seconds, quiet=bool(args.quiet))
    if args.command == "status":
        return _run_status_cli(as_json=bool(args.json))
    if args.command in (
        "start-capture",
        "stop-capture",
        "restart",
        "reload",
        "quit",
    ):
        return _run_control_cli(str(args.command))
    if args.command in ("show", "open"):
        return _run_control_cli("show")
    if args.command == "clips":
        return _run_clips_cli(
            as_json=bool(args.json),
            category=args.category,
        )
    if args.command == "doctor":
        return _run_doctor_cli()

    minimized = bool(
        getattr(args, "minimized", False)
        or getattr(args, "gui_minimized", False)
    )

    # Single-instance: forward a second launch to the running app and exit.
    launch_request = {"cmd": "ping" if minimized else "show"}
    try:
        existing = instance.request_existing(launch_request, timeout=2.0)
    except instance.InstanceUnavailable:
        existing = None
    except instance.InstanceError as exc:
        print(f"Clippiz: {exc}", file=sys.stderr)
        return 1
    if existing is not None:
        return 0 if existing.get("ok") else 1

    # Hold a Windows named mutex while starting so two cold launches cannot
    # both proceed through expensive GUI construction before either server
    # listens. A losing instance waits briefly for the winner's IPC endpoint.
    startup_mutex = None
    if os.name == "nt":
        deadline = time.monotonic() + 8.0
        while True:
            try:
                startup_mutex = instance.acquire_startup_mutex(timeout=0.0)
                break
            except instance.InstanceUnavailable:
                forwarded_rc = _forward_to_starting_instance(
                    launch_request,
                    timeout=max(0.0, deadline - time.monotonic()),
                )
                if forwarded_rc is not None:
                    return forwarded_rc
                print(
                    "Clippiz: another instance is starting but did not respond.",
                    file=sys.stderr,
                )
                return 1
            except OSError as exc:
                diagnostics.write_error_log(
                    "Startup mutex unavailable", repr(exc)
                )
                startup_mutex = None
                break

    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        if startup_mutex is not None:
            instance.release_startup_mutex(startup_mutex)
        print(
            "PySide6 is required for the Clippiz Windows UI.\n"
            "Install dependencies with: pip install -r windows/requirements.txt",
            file=sys.stderr,
        )
        return 1

    diagnostics.install_excepthook()
    from .ui import theme
    from .ui.main_window import MainWindow

    app = None
    window = None
    server = None
    try:
        app = QApplication([sys.argv[0]])
        app.setApplicationName("Clippiz")
        app.setApplicationDisplayName("Clippiz")
        app.setOrganizationName("Clippiz")
        app.setQuitOnLastWindowClosed(False)
        theme.apply_theme(app)
        app.setWindowIcon(theme.app_icon())

        window = MainWindow(start_timers=True)
        server, _bridge, server_error = _start_instance_server(window)
        if server_error:
            # Another instance may have won the startup race; retry briefly
            # while it finishes starting its listener.
            forwarded = None
            if server_error == "unavailable":
                for _ in range(20):
                    try:
                        forwarded = instance.request_existing(
                            launch_request, timeout=0.5
                        )
                    except instance.InstanceError:
                        forwarded = None
                    if forwarded is not None:
                        break
                    time.sleep(0.05)
            if forwarded is not None and forwarded.get("ok"):
                window._teardown_hotkey()
                window.controller.disconnect()
                window.deleteLater()
                return 0
            if server is None:
                print(
                    f"Clippiz: single-instance listener unavailable: {server_error}",
                    file=sys.stderr,
                )
        else:
            app.aboutToQuit.connect(server.stop)
            if os.name == "nt":
                from .native_capture import discard_abandoned_buffers

                discard_abandoned_buffers()
        app.aboutToQuit.connect(window._teardown_hotkey)
        app.aboutToQuit.connect(lambda: window.controller.disconnect())
        if not minimized or not window.tray_available:
            window.show()
        return int(app.exec())
    except Exception as exc:
        detail = traceback.format_exc()
        log_path = diagnostics.write_error_log("Startup failed", detail)
        message = f"Clippiz failed to start: {exc}"
        if log_path is not None:
            message += f"\nDetails: {log_path}"
        print(message, file=sys.stderr)
        if window is not None:
            try:
                window._teardown_hotkey()
            except Exception:
                pass
            try:
                window.controller.disconnect()
            except Exception:
                pass
        if server is not None:
            try:
                server.stop(timeout=0.5)
            except Exception:
                pass
        if app is not None and not minimized:
            try:
                from PySide6.QtWidgets import QMessageBox

                QMessageBox.critical(None, "Clippiz", message)
            except Exception:
                pass
        return 1
    finally:
        if startup_mutex is not None:
            instance.release_startup_mutex(startup_mutex)
            startup_mutex = None


if __name__ == "__main__":
    raise SystemExit(main())
