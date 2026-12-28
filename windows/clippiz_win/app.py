"""Entry point for the Windows Clippiz app."""
from __future__ import annotations

import argparse
import sys

from . import __version__, config
from .backend import create_controller
from .obs import ObsError


def _run_save_cli() -> int:
    cfg = config.load_config()
    controller = create_controller(cfg)
    try:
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
    args = parser.parse_args(argv)

    if args.command == "save":
        return _run_save_cli()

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
    app.aboutToQuit.connect(window._teardown_hotkey)
    app.aboutToQuit.connect(lambda: window.controller.disconnect())
    if not args.minimized or not window.tray_available:
        window.show()
    return int(app.exec())


if __name__ == "__main__":
    raise SystemExit(main())
