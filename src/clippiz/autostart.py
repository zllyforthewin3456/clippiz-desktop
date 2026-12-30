"""XDG autostart entry management for starting Clippiz hidden in the tray."""
from __future__ import annotations

import os
import tempfile
from pathlib import Path

from . import paths


def autostart_file() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME", "").strip()
    root = Path(os.path.expanduser(base)) if base else Path.home() / ".config"
    return root / "autostart" / "clippiz-arch-desktops.desktop"


def _desktop_quote(value: str) -> str:
    if any(ord(ch) < 32 or 127 <= ord(ch) <= 159 for ch in value):
        raise ValueError("Executable path contains control characters")
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("`", "\\`")
        .replace("$", "\\$")
        .replace("%", "%%")
    )
    return f'"{escaped}"'


def is_enabled() -> bool:
    return autostart_file().is_file()


def apply_autostart(enabled: bool, entrypoint: Path | None = None) -> tuple[bool, str]:
    target = autostart_file()
    if not enabled:
        try:
            target.unlink()
        except FileNotFoundError:
            return True, "Login autostart disabled"
        except OSError as exc:
            return False, f"Could not remove autostart file: {exc}"
        return True, "Login autostart disabled"

    executable = str(Path(entrypoint) if entrypoint is not None else paths.ENTRYPOINT)
    try:
        exec_line = _desktop_quote(executable)
    except ValueError as exc:
        return False, f"Could not write autostart file: {exc}"
    content = (
        "[Desktop Entry]\n"
        "Type=Application\n"
        "Version=1.0\n"
        "Name=Clippiz (Arch Desktops) Tray\n"
        "Comment=Start Clippiz in the system tray\n"
        f"Exec={exec_line} gui --minimized\n"
        "Icon=clippiz-arch-desktops\n"
        "Terminal=false\n"
        "Categories=AudioVideo;Video;\n"
        "X-GNOME-Autostart-enabled=true\n"
    )
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".clippiz-autostart-", suffix=".desktop", dir=str(target.parent)
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(content)
                fh.flush()
                os.fsync(fh.fileno())
            os.chmod(tmp_name, 0o644)
            os.replace(tmp_name, target)
        finally:
            try:
                os.unlink(tmp_name)
            except FileNotFoundError:
                pass
    except OSError as exc:
        return False, f"Could not write autostart file: {exc}"
    return True, f"Login autostart enabled ({target})"
