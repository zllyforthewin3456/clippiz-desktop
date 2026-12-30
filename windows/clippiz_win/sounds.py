"""Clip-saved sounds for the Windows Clippiz build."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from . import paths, winutil

SOUND_FILES = {
    "chime": Path("sounds") / "chime.wav",
    "pop": Path("sounds") / "pop.wav",
    "success": Path("sounds") / "success.wav",
}


def sound_path(sound: str, custom_file: str = "") -> Path | None:
    name = (sound or "off").strip().lower()
    if name == "off":
        return None
    if name == "custom":
        raw = (custom_file or "").strip()
        if not raw:
            return None
        candidate = Path(os.path.expandvars(os.path.expanduser(raw)))
        return candidate if candidate.is_file() else None
    relative = SOUND_FILES.get(name)
    if relative is None:
        return None
    candidate = paths.assets_dir() / relative
    return candidate if candidate.is_file() else None


def play_save_sound(sound: str, custom_file: str = "") -> bool:
    path = sound_path(sound, custom_file)
    if path is None:
        return False
    ffplay_path = winutil.find_sibling_tool(
        winutil.find_ffmpeg_executable(), "ffplay"
    )
    if ffplay_path is not None:
        try:
            winutil.popen_hidden(
                [
                    str(ffplay_path),
                    "-nodisp",
                    "-autoexit",
                    "-loglevel",
                    "quiet",
                    str(path),
                ]
            )
            return True
        except OSError:
            pass
    if winutil.IS_WINDOWS and path.suffix.lower() == ".wav":
        try:
            import winsound  # type: ignore[import-not-found]

            winsound.PlaySound(
                str(path),
                winsound.SND_FILENAME | winsound.SND_ASYNC,
            )
            return True
        except Exception:
            pass
    return False
