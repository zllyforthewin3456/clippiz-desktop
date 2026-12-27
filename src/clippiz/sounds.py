"""Clip-saved notification sounds.

Sounds are small built-in WAV files under ``src/clippiz/assets/sounds`` and
are played asynchronously through the first available PipeWire/Pulse/FFmpeg
player.  Playback is best-effort: a missing player or failed spawn never
affects saving a clip.  ``CLIPPIZ_NO_SOUND=1`` disables playback (tests).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import threading
from pathlib import Path
from typing import Optional

SOUND_LABELS = {
    "chime": "Chime",
    "pop": "Pop",
    "success": "Success",
    "custom": "Custom MP3 / audio file…",
    "off": "Off",
}
CUSTOM_AUDIO_EXTENSIONS = {
    ".mp3",
    ".wav",
    ".ogg",
    ".oga",
    ".flac",
    ".m4a",
    ".aac",
    ".opus",
}
SOUND_DIR = Path(__file__).resolve().parent / "assets" / "sounds"
SOUND_ENABLED = os.environ.get("CLIPPIZ_NO_SOUND", "0").lower() not in (
    "1",
    "true",
    "yes",
    "on",
)


def validate_custom_sound_file(value: object) -> str:
    """Validate a user-selected MP3/audio file and return its absolute path."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Choose an MP3/audio file for the custom sound")
    if "\x00" in value:
        raise ValueError("Sound file path is invalid")
    path = Path(value.strip()).expanduser()
    try:
        resolved = path.resolve(strict=True)
    except (OSError, RuntimeError) as exc:
        raise ValueError(f"Sound file not found: {path}") from exc
    if not resolved.is_file():
        raise ValueError(f"Not a file: {path}")
    if resolved.suffix.lower() not in CUSTOM_AUDIO_EXTENSIONS:
        raise ValueError(
            "Choose an audio file (MP3, WAV, OGG, FLAC, M4A, AAC or OPUS)"
        )
    return str(resolved)


def sound_path(name: str, custom_path: str = "") -> Optional[Path]:
    if name == "custom":
        if not custom_path:
            return None
        try:
            path = Path(custom_path).expanduser()
        except (TypeError, ValueError):
            return None
        try:
            return path if path.is_file() else None
        except OSError:
            return None
    if name not in SOUND_LABELS or name == "off":
        return None
    return SOUND_DIR / f"{name}.wav"


def sound_command(name: str, custom_path: str = "") -> Optional[list[str]]:
    """Return the player argv for *name*, or None when unavailable/off."""
    if not SOUND_ENABLED:
        return None
    path = sound_path(name, custom_path)
    if path is None or not path.is_file():
        return None
    if name == "custom":
        # ffplay decodes MP3 (and every other supported audio type) reliably.
        ffplay = shutil.which("ffplay")
        if ffplay:
            return [ffplay, "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)]
    pw_play = shutil.which("pw-play")
    if pw_play:
        return [pw_play, str(path)]
    paplay = shutil.which("paplay")
    if paplay:
        return [paplay, str(path)]
    ffplay = shutil.which("ffplay")
    if ffplay:
        return [ffplay, "-nodisp", "-autoexit", "-loglevel", "quiet", str(path)]
    canberra = shutil.which("canberra-gtk-play")
    if canberra:
        return [canberra, "-f", str(path)]
    return None


def play_save_sound(name: object, custom_path: object = "") -> bool:
    """Play the selected clip-saved sound asynchronously; never raises."""
    try:
        command = sound_command(
            str(name or "chime"),
            str(custom_path) if custom_path is not None else "",
        )
        if command is None:
            return False
        proc = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )

        def reap() -> None:
            try:
                proc.wait()
            except OSError:
                pass

        threading.Thread(target=reap, daemon=True, name="bm-sound-reap").start()
        return True
    except (OSError, ValueError):
        return False
