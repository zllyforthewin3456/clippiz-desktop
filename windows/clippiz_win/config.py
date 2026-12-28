"""Configuration load/save for Clippiz on Windows.

The config is a small JSON document under %LOCALAPPDATA%\\Clippiz. Writes are
atomic and every value is normalized so a bad edit cannot crash the app.
"""
from __future__ import annotations

import json
import os
import tempfile
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

from . import paths
from .hotkey import DEFAULT_HOTKEY, normalize_hotkey

SAVE_SOUND_CHOICES = ("chime", "pop", "success", "custom", "off")
CAPTURE_ENGINES = ("builtin", "obs")
GALLERY_SORT_MODES = (
    "newest",
    "oldest",
    "name_asc",
    "name_desc",
    "largest",
    "smallest",
)
GALLERY_FILTER_ALL = "__all__"
GALLERY_FILTER_FAVORITES = "__favorites__"

DEFAULTS: dict[str, Any] = {
    "capture_engine": "builtin",
    "buffer_seconds": 60,
    "capture_fps": 60,
    "capture_bitrate_kbps": 12000,
    "capture_audio_device": "",
    "capture_mic_device": "",
    "obs_host": "127.0.0.1",
    "obs_port": 4455,
    "obs_password": "",
    "auto_launch_obs": True,
    "obs_path": "",
    "obs_launch_timeout_seconds": 12,
    "clips_dir": "",
    "hotkey": DEFAULT_HOTKEY,
    "auto_categorize": True,
    "start_with_windows": False,
    "save_sound": "chime",
    "save_sound_file": "",
    "gallery_search": "",
    "gallery_sort": "newest",
    "gallery_filter": GALLERY_FILTER_ALL,
    "retention_days": 0,
    "max_clips": 0,
    "min_free_space_gb": 1,
}


def _as_bool(value: Any, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        low = value.strip().lower()
        if low in ("1", "true", "yes", "on"):
            return True
        if low in ("0", "false", "no", "off"):
            return False
    return default


def _as_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    if parsed < minimum or parsed > maximum:
        return default
    return parsed


def _clamp_int(value: Any, default: int, minimum: int, maximum: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError, OverflowError):
        return default
    return max(minimum, min(maximum, parsed))


def _clean_path(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw:
        return ""
    return os.path.expandvars(os.path.expanduser(raw))


def _clean_device(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        raw = raw[1:-1].strip()
    return raw[:260]


def normalize_config(raw: Any) -> dict[str, Any]:
    cfg = deepcopy(DEFAULTS)
    if not isinstance(raw, dict):
        return cfg

    engine = raw.get("capture_engine")
    if isinstance(engine, str) and engine.strip().lower() in CAPTURE_ENGINES:
        cfg["capture_engine"] = engine.strip().lower()
    else:
        cfg["capture_engine"] = DEFAULTS["capture_engine"]

    cfg["buffer_seconds"] = _as_int(
        raw.get("buffer_seconds"), cfg["buffer_seconds"], 5, 600
    )
    cfg["capture_fps"] = _as_int(
        raw.get("capture_fps"), cfg["capture_fps"], 15, 120
    )
    cfg["capture_bitrate_kbps"] = _as_int(
        raw.get("capture_bitrate_kbps"), cfg["capture_bitrate_kbps"], 1000, 100000
    )
    cfg["capture_audio_device"] = _clean_device(raw.get("capture_audio_device"))
    cfg["capture_mic_device"] = _clean_device(raw.get("capture_mic_device"))

    host = raw.get("obs_host")
    if isinstance(host, str) and host.strip():
        cfg["obs_host"] = host.strip()
    cfg["obs_port"] = _as_int(raw.get("obs_port"), cfg["obs_port"], 1, 65535)

    password = raw.get("obs_password")
    cfg["obs_password"] = password if isinstance(password, str) else ""

    cfg["auto_launch_obs"] = _as_bool(raw.get("auto_launch_obs"), cfg["auto_launch_obs"])
    cfg["obs_path"] = _clean_path(raw.get("obs_path"))
    cfg["obs_launch_timeout_seconds"] = _as_int(
        raw.get("obs_launch_timeout_seconds"),
        cfg["obs_launch_timeout_seconds"],
        3,
        60,
    )
    cfg["clips_dir"] = _clean_path(raw.get("clips_dir"))

    hotkey = raw.get("hotkey")
    candidate = hotkey.strip() if isinstance(hotkey, str) and hotkey.strip() else cfg["hotkey"]
    try:
        cfg["hotkey"] = normalize_hotkey(candidate)
    except ValueError:
        cfg["hotkey"] = DEFAULT_HOTKEY

    cfg["auto_categorize"] = _as_bool(
        raw.get("auto_categorize"), cfg["auto_categorize"]
    )
    cfg["start_with_windows"] = _as_bool(
        raw.get("start_with_windows"), cfg["start_with_windows"]
    )

    sound = raw.get("save_sound")
    if isinstance(sound, str) and sound.strip().lower() in SAVE_SOUND_CHOICES:
        cfg["save_sound"] = sound.strip().lower()
    else:
        cfg["save_sound"] = DEFAULTS["save_sound"]

    sound_file = raw.get("save_sound_file")
    cfg["save_sound_file"] = _clean_path(sound_file)
    if cfg["save_sound"] == "custom" and not cfg["save_sound_file"]:
        cfg["save_sound"] = "chime"

    cfg["retention_days"] = _clamp_int(
        raw.get("retention_days"), cfg["retention_days"], 0, 3650
    )
    cfg["max_clips"] = _clamp_int(
        raw.get("max_clips"), cfg["max_clips"], 0, 100000
    )
    cfg["min_free_space_gb"] = _clamp_int(
        raw.get("min_free_space_gb"),
        cfg["min_free_space_gb"],
        0,
        100000,
    )

    search = raw.get("gallery_search")
    if not isinstance(search, str) or "\x00" in search:
        search = ""
    cfg["gallery_search"] = search.strip()[:200]

    sort_mode = raw.get("gallery_sort")
    cfg["gallery_sort"] = (
        sort_mode if sort_mode in GALLERY_SORT_MODES else "newest"
    )

    filter_value = raw.get("gallery_filter")
    if (
        not isinstance(filter_value, str)
        or "\x00" in filter_value
        or len(filter_value) > 64
    ):
        filter_value = GALLERY_FILTER_ALL
    else:
        filter_value = filter_value.strip()
        if filter_value.startswith("__") and filter_value not in (
            GALLERY_FILTER_ALL,
            GALLERY_FILTER_FAVORITES,
        ):
            filter_value = GALLERY_FILTER_ALL
    cfg["gallery_filter"] = filter_value
    return cfg


def resolved_clips_dir(cfg: dict[str, Any]) -> Path:
    raw = str(cfg.get("clips_dir") or "").strip()
    if raw:
        return Path(os.path.expandvars(os.path.expanduser(raw)))
    return paths.default_clips_dir()


def load_config(path: Path | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else paths.config_file()
    try:
        text = target.read_text(encoding="utf-8")
    except FileNotFoundError:
        return normalize_config({})
    except UnicodeDecodeError:
        # Invalid UTF-8 should be treated like other corrupt config files.
        try:
            if target.exists():
                backup = target.with_name(
                    f"config.broken-{time.strftime('%Y%m%d-%H%M%S')}.json"
                )
                os.replace(target, backup)
        except OSError:
            pass
        return normalize_config({})
    except OSError:
        return normalize_config({})
    try:
        raw = json.loads(text)
    except (json.JSONDecodeError, ValueError, UnicodeDecodeError):
        backup = target.with_name(f"config.broken-{time.strftime('%Y%m%d-%H%M%S')}.json")
        try:
            if target.exists():
                os.replace(target, backup)
        except OSError:
            pass
        return normalize_config({})
    return normalize_config(raw)


def save_config(cfg: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else paths.config_file()
    normalized = normalize_config(cfg)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".json", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(normalized, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return normalized
