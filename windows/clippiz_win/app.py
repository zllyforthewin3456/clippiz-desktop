"""Entry point for the Windows Clippiz app."""
from __future__ import annotations

import argparse
import sys
import threading

from . import __version__, config, instance
from .backend import create_controller
from .obs import ObsError


def _run_save_cli(seconds: int | None = None) -> int:
    if seconds is not None and int(seconds) <= 0:
        print("Clippiz: Save duration must be greater than 0 seconds.", file=sys.stderr)
        return 2
    request: dict = {"cmd": "save"}
    if seconds is not None:
        request["seconds"] = int(seconds)
    # Prefer asking the already-running app (works for built-in capture, and
    # keeps auto-categorization, sounds and tray notifications consistent).
    try:
        response = instance.request_existing(
            request, timeout=instance.SAVE_REQUEST_TIMEOUT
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
        if saved_path:
            print(f"Saved clip: {saved_path}")
        else:
            print("Save requested.")
        return 0
    except ObsError as exc:
        print(f"Clippiz: {exc}", file=sys.stderr)
        return 1
    finally:
        controller.disconnect()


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
        wait = instance.SAVE_REQUEST_TIMEOUT + 5.0 if cmd == "save" else 10.0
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


def main(argv: list[str] | None = None) -> int:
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
    parser.add_argument(
        "command",
        nargs="?",
        choices=["save"],
        help="Optional command: 'save' saves one clip from the active/replay buffer",
    )
    parser.add_argument(
        "seconds",
        nargs="?",
        type=int,
        help="Optional save duration in seconds for 'save' (e.g. save 30)",
    )
    args = parser.parse_args(argv)

    if args.command == "save":
        return _run_save_cli(args.seconds)

    # Single-instance: forward a second launch to the running app and exit.
    launch_request = {"cmd": "ping" if args.minimized else "show"}
    try:
        existing = instance.request_existing(launch_request, timeout=2.0)
    except instance.InstanceUnavailable:
        existing = None
    except instance.InstanceError as exc:
        print(f"Clippiz: {exc}", file=sys.stderr)
        return 1
    if existing is not None:
        return 0 if existing.get("ok") else 1

    try:
        from PySide6.QtWidgets import QApplication
    except ImportError:
        print(
            "PySide6 is required for the Clippiz Windows UI.\n"
            "Install dependencies with: pip install -r windows/requirements.txt",
            file=sys.stderr,
        )
        return 1

    from .ui import theme
    from .ui.main_window import MainWindow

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
        # Another instance may have won the startup race.
        try:
            forwarded = instance.request_existing(launch_request, timeout=2.0)
        except instance.InstanceError:
            forwarded = None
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
    app.aboutToQuit.connect(window._teardown_hotkey)
    app.aboutToQuit.connect(lambda: window.controller.disconnect())
    if not args.minimized or not window.tray_available:
        window.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
