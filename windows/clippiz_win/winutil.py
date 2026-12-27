"""Small Windows helper functions with graceful non-Windows fallbacks."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path

IS_WINDOWS = os.name == "nt" or sys.platform == "win32"


def hidden_creationflags() -> int:
    if not IS_WINDOWS:
        return 0
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))


def run_hidden(
    cmd: list[str],
    *,
    timeout: float = 10.0,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=timeout,
        check=check,
        creationflags=hidden_creationflags(),
    )


def popen_hidden(cmd: list[str], **kwargs) -> subprocess.Popen:
    return subprocess.Popen(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=hidden_creationflags(),
        **kwargs,
    )


def open_path(path: Path) -> None:
    target = str(path)
    if IS_WINDOWS:
        os.startfile(target)  # type: ignore[attr-defined]
        return
    opener = shutil.which("xdg-open")
    if not opener:
        raise OSError("No file opener available")
    subprocess.Popen(
        [opener, target],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def find_obs_executable(configured: str = "") -> Path | None:
    """Find obs64.exe from an explicit path, PATH, or common install folders."""
    raw = (configured or "").strip()
    if not raw:
        raw = os.environ.get("CLIPPIZ_OBS_PATH", "").strip()
    if raw:
        candidate = Path(os.path.expandvars(os.path.expanduser(raw)))
        if candidate.is_dir():
            candidate = candidate / "obs64.exe"
        if candidate.is_file():
            return candidate
        return None

    found = shutil.which("obs64") or shutil.which("obs64.exe")
    if found:
        return Path(found)

    roots: list[Path] = []
    for env_name, suffix in (
        ("ProgramFiles", Path("obs-studio") / "bin" / "64bit"),
        ("ProgramFiles(x86)", Path("obs-studio") / "bin" / "64bit"),
        ("LOCALAPPDATA", Path("Programs") / "obs-studio" / "bin" / "64bit"),
    ):
        base = os.environ.get(env_name, "").strip()
        if base:
            roots.append(Path(base) / suffix / "obs64.exe")
    for candidate in roots:
        if candidate.is_file():
            return candidate
    return None


def launch_obs(executable: Path | str) -> bool:
    exe = Path(executable)
    if not exe.is_file():
        return False
    cmd = [str(exe), "--minimize-to-tray"]
    kwargs: dict = {"cwd": str(exe.parent)}
    if IS_WINDOWS:
        kwargs["creationflags"] = int(getattr(subprocess, "DETACHED_PROCESS", 0)) | int(
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **kwargs,
        )
        return True
    except OSError:
        return False
