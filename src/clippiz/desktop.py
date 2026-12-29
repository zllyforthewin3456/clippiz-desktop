"""Small desktop-integration helpers (file manager reveal, etc.)."""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from . import share


_UNSET = object()


def external_player_command(
    path: Path | str,
    title: str = "",
    *,
    ffplay: object = _UNSET,
    mpv: object = _UNSET,
    xdg_open: object = _UNSET,
    loop: bool = False,
    muted: bool = False,
) -> Optional[list[str]]:
    """Build argv for an external player, preferring ffplay then mpv/xdg-open."""
    source = Path(path)
    name = title or source.name
    ffplay_bin = ffplay if ffplay is not _UNSET else shutil.which("ffplay")
    mpv_bin = mpv if mpv is not _UNSET else shutil.which("mpv")
    open_bin = xdg_open if xdg_open is not _UNSET else shutil.which("xdg-open")
    if ffplay_bin:
        command = [
            str(ffplay_bin),
            "-autoexit",
            "-loglevel",
            "error",
            "-window_title",
            f"Clippiz — {name}",
        ]
        if loop:
            command += ["-loop", "0"]
        if muted:
            command.append("-an")
        command.append(str(source))
        return command
    if mpv_bin:
        command = [str(mpv_bin), f"--title=Clippiz — {name}"]
        if loop:
            command.append("--loop=inf")
        if muted:
            command.append("--no-audio")
        command.append(str(source))
        return command
    if open_bin:
        return [str(open_bin), str(source)]
    return None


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
