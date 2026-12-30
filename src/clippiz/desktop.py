"""Small desktop-integration helpers (file manager reveal, etc.)."""
from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Optional

from . import paths, share


APP_ID = "app.clippiz.ArchDesktops"
_UNSET = object()


def session_type() -> str:
    declared = os.environ.get("XDG_SESSION_TYPE", "").lower()
    if declared in {"wayland", "x11"}:
        return declared
    if os.environ.get("WAYLAND_DISPLAY") or os.environ.get("WAYLAND_SOCKET"):
        return "wayland"
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "").lower().split(":")
    if "niri" in desktops or os.environ.get("NIRI_SOCKET"):
        # niri is Wayland-only; DISPLAY may just be its Xwayland socket.
        return "wayland"
    if os.environ.get("DISPLAY"):
        return "x11"
    return ""


def is_niri_session() -> bool:
    desktops = os.environ.get("XDG_CURRENT_DESKTOP", "").lower().split(":")
    return session_type() != "x11" and (
        "niri" in desktops or bool(os.environ.get("NIRI_SOCKET"))
    )


def screencast_portal_package() -> str:
    if is_niri_session():
        return "xdg-desktop-portal-gnome"
    packages = {
        "gnome": "xdg-desktop-portal-gnome",
        "kde": "xdg-desktop-portal-kde",
        "plasma": "xdg-desktop-portal-kde",
        "hyprland": "xdg-desktop-portal-hyprland",
        "sway": "xdg-desktop-portal-wlr",
        "cosmic": "xdg-desktop-portal-cosmic",
    }
    for desktop in os.environ.get("XDG_CURRENT_DESKTOP", "").lower().split(":"):
        if desktop in packages:
            return packages[desktop]
    return ""


def screencast_portal_available() -> bool | None:
    """Probe the public ScreenCast interface, including D-Bus auto-activation."""
    gdbus = shutil.which("gdbus")
    if not gdbus:
        return None
    try:
        result = subprocess.run(
            [
                gdbus, "call", "--session", "--timeout", "4",
                "--dest", "org.freedesktop.portal.Desktop",
                "--object-path", "/org/freedesktop/portal/desktop",
                "--method", "org.freedesktop.DBus.Properties.Get",
                "org.freedesktop.portal.ScreenCast", "version",
            ],
            capture_output=True, text=True, timeout=5, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    return result.returncode == 0


def save_shortcut_command() -> str:
    return shlex.join([str(paths.ENTRYPOINT), "save"])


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
