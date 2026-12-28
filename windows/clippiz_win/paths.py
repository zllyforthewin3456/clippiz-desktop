"""Filesystem locations used by the Windows build of Clippiz.

Config, cache and thumbnails live under %LOCALAPPDATA%\\Clippiz by default.
Clips live under the user's Videos folder unless configured otherwise.
Environment overrides are provided for tests and portable testing.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Clippiz"


def _env_path(name: str) -> Path | None:
    value = os.environ.get(name, "").strip()
    if not value:
        return None
    return Path(os.path.expandvars(os.path.expanduser(value))).resolve()


def data_dir() -> Path:
    override = _env_path("CLIPPIZ_WIN_DATA_DIR")
    if override is not None:
        return override
    localappdata = os.environ.get("LOCALAPPDATA", "").strip()
    if localappdata:
        return Path(os.path.expandvars(localappdata)) / APP_NAME
    return Path.home() / ".local" / "share" / "clippiz-win"


def default_clips_dir() -> Path:
    override = _env_path("CLIPPIZ_WIN_CLIPS_DIR")
    if override is not None:
        return override
    return Path.home() / "Videos" / APP_NAME


def config_file() -> Path:
    return data_dir() / "config.json"


def favorites_file() -> Path:
    return data_dir() / "favorites.json"


def category_meta_file() -> Path:
    return data_dir() / "category_meta.json"


def player_positions_file() -> Path:
    return data_dir() / "player_positions.json"


def theme_dir() -> Path:
    return data_dir() / "theme"


def cache_dir() -> Path:
    return data_dir() / "cache"


def thumbs_dir() -> Path:
    return cache_dir() / "thumbs"


def ring_dir() -> Path:
    return cache_dir() / "ring"


def assets_dir() -> Path:
    """Directory containing clippiz.svg and sounds/ (source or PyInstaller)."""
    if getattr(sys, "frozen", False):
        base = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
        return base / "assets"
    # windows/clippiz_win/paths.py -> repository root -> src/clippiz/assets
    return Path(__file__).resolve().parents[2] / "src" / "clippiz" / "assets"


def __getattr__(name: str):
    """Compatibility attributes used by shared Clippiz modules."""
    if name == "CONFIG_DIR":
        return data_dir()
    if name == "CLIPS_DIR":
        return default_clips_dir()
    if name == "CONFIG_FILE":
        return config_file()
    if name == "THEME_DIR":
        return theme_dir()
    if name == "FFMPEG":
        return "ffmpeg"
    if name == "FFPROBE":
        return "ffprobe"
    if name == "FFPLAY":
        return "ffplay"
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def ensure_app_dirs() -> None:
    data_dir().mkdir(parents=True, exist_ok=True)
    cache_dir().mkdir(parents=True, exist_ok=True)
    thumbs_dir().mkdir(parents=True, exist_ok=True)
