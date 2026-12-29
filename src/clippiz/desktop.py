"""Small desktop-integration helpers (file manager reveal, etc.)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from . import share


def file_manager_show_command(
    path: Path | str, *, gdbus: Optional[str] = None
) -> Optional[list[str]]:
    """Return a gdbus command that asks the desktop file manager to reveal *path*.

    Returns None when gdbus is unavailable. The method is best-effort: the
    caller should fall back to opening the folder if the call fails.
    """
    binary = gdbus if gdbus is not None else shutil.which("gdbus")
    if not binary:
        return None
    try:
        uri = share.file_uri(path)
    except (OSError, ValueError, RuntimeError):
        return None
    return [
        binary,
        "call",
        "--session",
        "--dest",
        "org.freedesktop.FileManager1",
        "--object-path",
        "/org/freedesktop/FileManager1",
        "--method",
        "org.freedesktop.FileManager1.ShowItems",
        json.dumps([uri], separators=(",", ":")),
        "",
    ]


def reveal_file_in_file_manager(path: Path | str) -> bool:
    """Ask the file manager to show/select *path*; return True if spawned."""
    command = file_manager_show_command(path)
    if command is None:
        return False
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        return False
    return True
