"""Configuration load/save for Clippiz on Windows.

The config is a small JSON document under %LOCALAPPDATA%\\Clippiz. Writes are
atomic and every value is normalized so a bad edit cannot crash the app.
"""
from __future__ import annotations

import json
import math
import os
import string
import tempfile
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Optional

from . import credentials, paths
from .hotkey import DEFAULT_HOTKEY, normalize_hotkey

SAVE_SOUND_CHOICES = ("chime", "pop", "success", "custom", "off")
CAPTURE_ENGINES = ("builtin", "obs")
CAPTURE_ENCODER_CHOICES = ("cpu-h264",)
CAPTURE_QUALITY_CHOICES = ("medium", "high", "very_high", "ultra")
CAPTURE_QUALITY_LABELS = {
    "medium": "Medium",
    "high": "High",
    "very_high": "Very high",
    "ultra": "Ultra",
}
CAPTURE_RATE_MODES = ("auto", "cbr")
GALLERY_SORT_MODES = (
    "newest",
    "oldest",
    "name_asc",
    "name_desc",
    "largest",
    "smallest",
    "longest",
    "shortest",
)
GALLERY_FILTER_ALL = "__all__"
GALLERY_FILTER_FAVORITES = "__favorites__"
GALLERY_FILTER_RECENT = "__recent__"
RECENT_DAYS = 7

PLAYER_HOTKEY_ACTIONS = [
    ("play_pause", "Play / Pause"),
    ("skip_back", "Skip back 10 seconds"),
    ("skip_forward", "Skip forward 10 seconds"),
    ("skip_back_long", "Skip back 60 seconds"),
    ("skip_forward_long", "Skip forward 60 seconds"),
    ("frame_back", "Previous frame"),
    ("frame_forward", "Next frame"),
    ("mute", "Mute / Unmute"),
    ("volume_down", "Volume down"),
    ("volume_up", "Volume up"),
    ("fullscreen", "Fullscreen"),
    ("save_frame", "Save current frame"),
    ("speed_next", "Cycle playback speed"),
    ("speed_reset", "Reset playback speed to 1x"),
    ("loop_toggle", "Toggle loop playback"),
    ("jump_start", "Jump to start"),
    ("jump_end", "Jump to end"),
]
PLAYER_HOTKEY_DEFAULTS = {
    "play_pause": "Space",
    "skip_back": "Left",
    "skip_forward": "Right",
    "skip_back_long": "Page_Up",
    "skip_forward_long": "Page_Down",
    "frame_back": "Comma",
    "frame_forward": "Period",
    "mute": "M",
    "volume_down": "Down",
    "volume_up": "Up",
    "fullscreen": "F",
    "save_frame": "C",
    "speed_next": "S",
    "speed_reset": "1",
    "loop_toggle": "L",
    "jump_start": "Home",
    "jump_end": "End",
}
_PLAYER_KEY_NAMES = (
    ["None", "Space", "Left", "Right", "Up", "Down", "Home", "End",
     "Page_Up", "Page_Down", "Escape", "Return", "BackSpace", "Tab",
     "Comma", "Period"]
    + [chr(code) for code in range(ord("A"), ord("Z") + 1)]
    + [str(digit) for digit in range(10)]
    + [f"F{number}" for number in range(1, 13)]
)
PLAYER_HOTKEY_CHOICES = tuple(_PLAYER_KEY_NAMES)
_PLAYER_KEY_ALIASES: dict[str, str] = {
    "none": "None",
    "disabled": "None",
    "off": "None",
    "": "None",
    "space": "Space",
    "spacebar": "Space",
    "left": "Left",
    "arrowleft": "Left",
    "leftarrow": "Left",
    "right": "Right",
    "arrowright": "Right",
    "rightarrow": "Right",
    "up": "Up",
    "arrowup": "Up",
    "uparrow": "Up",
    "down": "Down",
    "arrowdown": "Down",
    "downarrow": "Down",
    "home": "Home",
    "end": "End",
    "page_up": "Page_Up",
    "pageup": "Page_Up",
    "pgup": "Page_Up",
    "page_down": "Page_Down",
    "pagedown": "Page_Down",
    "pgdown": "Page_Down",
    "escape": "Escape",
    "esc": "Escape",
    "return": "Return",
    "enter": "Return",
    "backspace": "BackSpace",
    "back_space": "BackSpace",
    "tab": "Tab",
    "comma": "Comma",
    ",": "Comma",
    "period": "Period",
    ".": "Period",
}
for _letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    _PLAYER_KEY_ALIASES[_letter] = _letter
    _PLAYER_KEY_ALIASES[_letter.lower()] = _letter
for _digit in "0123456789":
    _PLAYER_KEY_ALIASES[_digit] = _digit
for _number in range(1, 13):
    _PLAYER_KEY_ALIASES[f"f{_number}"] = f"F{_number}"
    _PLAYER_KEY_ALIASES[f"F{_number}"] = f"F{_number}"

PLAYER_HOTKEY_CONFIG_KEYS = {
    "player_hotkeys_enabled",
    *(f"player_hotkey_{action}" for action, _label in PLAYER_HOTKEY_ACTIONS),
}
PLAYER_SPEED_CHOICES = (0.25, 0.5, 1.0, 1.5, 2.0)
PLAYER_DEFAULT_SPEED = 1.0
PLAYER_DEFAULT_WIDTH = 1000
PLAYER_DEFAULT_HEIGHT = 680
PLAYER_MIN_WIDTH = 620
PLAYER_MIN_HEIGHT = 420
PLAYER_MAX_WIDTH = 7680
PLAYER_MAX_HEIGHT = 4320
PLAYER_STATE_CONFIG_KEYS = {
    "player_volume",
    "player_muted",
    "player_speed",
    "player_loop",
    "player_width",
    "player_height",
    "player_fullscreen",
}


def validate_player_speed(value: object) -> float:
    """Return a supported playback speed or raise ValueError."""
    try:
        speed = float(value)
    except (TypeError, ValueError, OverflowError) as exc:
        raise ValueError("Playback speed must be a number") from exc
    if not math.isfinite(speed):
        raise ValueError("Playback speed must be finite")
    for choice in PLAYER_SPEED_CHOICES:
        if abs(speed - choice) < 1e-9:
            return choice
    raise ValueError("Unsupported playback speed")

CLIP_NAME_TEMPLATE_FIELDS = ("app", "title", "date", "time", "profile")
APP_PROFILE_MAX_COUNT = 40
APP_PROFILE_CAPTURE_KEYS = (
    "buffer_seconds",
    "capture_fps",
    "capture_bitrate_kbps",
    "capture_encoder",
    "capture_quality",
    "capture_rate_mode",
    "record_cursor",
    "audio_output",
    "audio_mic",
    "capture_audio_device",
    "capture_mic_device",
)


def _is_unsafe_text_codepoint(codepoint: int) -> bool:
    return (
        codepoint < 32
        or 127 <= codepoint <= 159
        or codepoint in (0x061C, 0x200E, 0x200F)
        or 0x202A <= codepoint <= 0x202E
        or 0x2066 <= codepoint <= 0x2069
    )


def _clean_match_text(value: object, limit: int) -> str:
    if not isinstance(value, str):
        return ""
    sample = value[: limit * 4]
    if "\x00" in sample:
        return ""
    cleaned = "".join(
        ch for ch in sample if not _is_unsafe_text_codepoint(ord(ch))
    )
    return cleaned.strip()[:limit].strip()


def validate_clip_name_template(value: object) -> str:
    """Validate a clip filename template, returning its trimmed text."""
    if not isinstance(value, str):
        raise ValueError("Clip filename template must be text")
    if len(value) > 400:
        raise ValueError(
            "Clip filename template is too long (maximum 160 characters)"
        )
    text = value.strip()
    if not text:
        return ""
    if len(text) > 160:
        raise ValueError(
            "Clip filename template is too long (maximum 160 characters)"
        )
    if "/" in text or "\\" in text or "\x00" in text or any(
        ord(ch) < 32 for ch in text
    ):
        raise ValueError(
            "Clip filename template cannot contain /, \\ or control characters"
        )
    try:
        parsed = list(string.Formatter().parse(text))
    except ValueError as exc:
        raise ValueError(
            "Clip filename template has unbalanced or invalid braces"
        ) from exc
    for literal, field, spec, conversion in parsed:
        if literal and ("{" in literal or "}" in literal):
            raise ValueError(
                "Clip filename template braces must wrap a placeholder name"
            )
        if field is None:
            continue
        if not field:
            raise ValueError("Clip filename template placeholder needs a name")
        if field not in CLIP_NAME_TEMPLATE_FIELDS:
            choices = ", ".join(
                "{" + name + "}" for name in CLIP_NAME_TEMPLATE_FIELDS
            )
            raise ValueError(
                f"Unknown clip filename placeholder {{{field}}}; use {choices}"
            )
        if spec or conversion:
            raise ValueError(
                "Clip filename template placeholders cannot use format specs"
            )
    return text


def _bool_or_none(value: object) -> Optional[bool]:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off"):
            return False
    return None


def _optional_int(value: object, low: int, high: int) -> Optional[int]:
    if value is None or value == "" or isinstance(value, bool):
        return None
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        return None
    return max(low, min(high, number))


def _audio_device_or_none(value: object) -> Optional[str]:
    if not isinstance(value, str):
        return None
    cleaned = value.strip()
    if len(cleaned) >= 2 and cleaned[0] == cleaned[-1] and cleaned[0] in ('"', "'"):
        cleaned = cleaned[1:-1].strip()
    if (
        not cleaned
        or len(cleaned) > 260
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
    ):
        return None
    return cleaned


def _validate_profile_category(value: object) -> str:
    if not isinstance(value, str):
        return ""
    cleaned = value.strip()
    if (
        not cleaned
        or len(cleaned) > 48
        or cleaned in (".", "..")
        or cleaned.startswith(".")
        or "/" in cleaned
        or "\\" in cleaned
        or "\x00" in cleaned
        or any(ch in '<>:"|?*' for ch in cleaned)
        or any(ord(ch) < 32 for ch in cleaned)
    ):
        return ""
    return cleaned


def normalize_app_profile(raw: object) -> Optional[dict[str, Any]]:
    """Validate one per-app profile; return a normalized dict or None."""
    if not isinstance(raw, dict):
        return None
    match_process = _clean_match_text(raw.get("match_process"), 128)
    if match_process:
        match_process = match_process.replace("\\", "/").rsplit("/", 1)[-1]
    match_title = _clean_match_text(raw.get("match_title"), 256)
    if not match_process and not match_title:
        return None
    name = (
        _clean_match_text(raw.get("name"), 64)
        or match_process[:64].strip()
        or match_title[:64].strip()
    )
    category = _validate_profile_category(raw.get("category"))
    encoder = raw.get("capture_encoder")
    if encoder not in ("cpu-h264",):
        encoder = None
    quality = raw.get("capture_quality")
    if not isinstance(quality, str) or quality.strip().lower() not in CAPTURE_QUALITY_CHOICES:
        quality = None
    else:
        quality = quality.strip().lower()
    rate_mode = raw.get("capture_rate_mode")
    if not isinstance(rate_mode, str) or rate_mode.strip().lower() not in ("cbr", "auto"):
        rate_mode = None
    else:
        rate_mode = rate_mode.strip().lower()

    def bool_override(value):
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            low = value.strip().lower()
            if low in ("1", "true", "yes", "on"):
                return True
            if low in ("0", "false", "no", "off"):
                return False
        return None

    return {
        "name": name,
        "match_process": match_process,
        "match_title": match_title,
        "category": category,
        "buffer_seconds": _optional_int(raw.get("buffer_seconds"), 5, 600),
        "capture_fps": _optional_int(raw.get("capture_fps"), 15, 120),
        "capture_bitrate_kbps": _optional_int(
            raw.get("capture_bitrate_kbps"), 1000, 100000
        ),
        "capture_encoder": encoder,
        "capture_quality": quality,
        "capture_rate_mode": rate_mode,
        "record_cursor": bool_override(raw.get("record_cursor")),
        "audio_output": bool_override(raw.get("audio_output")),
        "audio_mic": bool_override(raw.get("audio_mic")),
        "capture_audio_device": _audio_device_or_none(
            raw.get("capture_audio_device")
        ),
        "capture_mic_device": _audio_device_or_none(
            raw.get("capture_mic_device")
        ),
    }


def normalize_app_profiles(value: object) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    profiles: list[dict[str, Any]] = []
    for index, item in enumerate(value):
        if index >= APP_PROFILE_MAX_COUNT * 4:
            break
        profile = normalize_app_profile(item)
        if profile is not None:
            profiles.append(profile)
        if len(profiles) >= APP_PROFILE_MAX_COUNT:
            break
    return profiles


def validate_player_hotkey(value: object) -> str:
    """Validate one player shortcut key; return canonical name or ``None``."""
    if not isinstance(value, str):
        raise ValueError("Player shortcut must be text")
    key = value.strip()
    canonical = _PLAYER_KEY_ALIASES.get(key)
    if canonical is None:
        canonical = _PLAYER_KEY_ALIASES.get(key.lower())
    if canonical is None:
        raise ValueError(
            f"Unsupported player key '{key}'. Use a key from the Settings list "
            "(for example Space, Left, M, F or F11) or None."
        )
    return canonical

DEFAULTS: dict[str, Any] = {
    "capture_engine": "builtin",
    "buffer_seconds": 60,
    "capture_fps": 60,
    "capture_bitrate_kbps": 12000,
    "capture_audio_device": "",
    "capture_mic_device": "",
    "capture_mode": "fullscreen",
    "capture_window_id": 0,
    "capture_window_title": "",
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
    "capture_encoder": "cpu-h264",
    "capture_quality": "high",
    "capture_rate_mode": "cbr",
    "record_cursor": True,
    "audio_output": False,
    "audio_mic": False,
    "save_sound": "chime",
    "save_sound_file": "",
    "gallery_search": "",
    "gallery_sort": "newest",
    "gallery_filter": GALLERY_FILTER_ALL,
    "gallery_view_mode": "grid",
    "retention_days": 0,
    "max_clips": 0,
    "min_free_space_gb": 1,
    "player_hotkeys_enabled": True,
    **{
        f"player_hotkey_{action}": key
        for action, key in PLAYER_HOTKEY_DEFAULTS.items()
    },
    "player_volume": 100,
    "player_muted": False,
    "player_speed": PLAYER_DEFAULT_SPEED,
    "player_loop": False,
    "player_width": PLAYER_DEFAULT_WIDTH,
    "player_height": PLAYER_DEFAULT_HEIGHT,
    "player_fullscreen": False,
    "clip_name_template": "",
    "app_profiles_enabled": True,
    "app_profiles": [],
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


def _has_unsafe_control(value: str) -> bool:
    return any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def _clean_path(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if not raw or _has_unsafe_control(raw):
        return ""
    return os.path.expandvars(os.path.expanduser(raw))


def _clean_device(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    raw = value.strip()
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ('"', "'"):
        raw = raw[1:-1].strip()
    if _has_unsafe_control(raw):
        return ""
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

    cfg["buffer_seconds"] = _clamp_int(
        raw.get("buffer_seconds"), cfg["buffer_seconds"], 2, 86400
    )
    cfg["capture_fps"] = _clamp_int(
        raw.get("capture_fps"), cfg["capture_fps"], 15, 240
    )
    cfg["capture_bitrate_kbps"] = _clamp_int(
        raw.get("capture_bitrate_kbps"), cfg["capture_bitrate_kbps"], 500, 200000
    )
    cfg["capture_audio_device"] = _clean_device(raw.get("capture_audio_device"))
    cfg["capture_mic_device"] = _clean_device(raw.get("capture_mic_device"))
    cfg["audio_output"] = _as_bool(
        raw.get("audio_output"), bool(cfg["capture_audio_device"])
    )
    cfg["audio_mic"] = _as_bool(
        raw.get("audio_mic"), bool(cfg["capture_mic_device"])
    )
    encoder = raw.get("capture_encoder")
    cfg["capture_encoder"] = (
        encoder.strip().lower()
        if isinstance(encoder, str)
        and encoder.strip().lower() in CAPTURE_ENCODER_CHOICES
        else DEFAULTS["capture_encoder"]
    )
    quality = raw.get("capture_quality")
    cfg["capture_quality"] = (
        quality.strip().lower()
        if isinstance(quality, str)
        and quality.strip().lower() in CAPTURE_QUALITY_CHOICES
        else DEFAULTS["capture_quality"]
    )
    rate_mode = raw.get("capture_rate_mode")
    cfg["capture_rate_mode"] = (
        rate_mode.strip().lower()
        if isinstance(rate_mode, str)
        and rate_mode.strip().lower() in CAPTURE_RATE_MODES
        else DEFAULTS["capture_rate_mode"]
    )
    cfg["record_cursor"] = _as_bool(
        raw.get("record_cursor"), cfg["record_cursor"]
    )

    mode = raw.get("capture_mode")
    if isinstance(mode, str) and mode.strip().lower() in ("fullscreen", "window"):
        cfg["capture_mode"] = mode.strip().lower()
    else:
        cfg["capture_mode"] = "fullscreen"
    cfg["capture_window_id"] = _clamp_int(
        raw.get("capture_window_id"),
        0,
        0,
        2**63 - 1,
    )
    window_title = raw.get("capture_window_title")
    if not isinstance(window_title, str) or "\x00" in window_title:
        window_title = ""
    else:
        window_title = "".join(
            " " if (ord(ch) < 32 or ord(ch) == 127) else ch
            for ch in window_title
        )
    cfg["capture_window_title"] = window_title.strip()[:512]

    host = raw.get("obs_host")
    if isinstance(host, str):
        cleaned_host = host.strip()
        if (
            cleaned_host
            and len(cleaned_host) <= 255
            and not _has_unsafe_control(cleaned_host)
        ):
            cfg["obs_host"] = cleaned_host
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
            GALLERY_FILTER_RECENT,
        ):
            filter_value = GALLERY_FILTER_ALL
    cfg["gallery_filter"] = filter_value

    view_mode = raw.get("gallery_view_mode")
    cfg["gallery_view_mode"] = (
        "compact"
        if isinstance(view_mode, str) and view_mode.strip().lower() == "compact"
        else "grid"
    )

    cfg["player_hotkeys_enabled"] = _as_bool(
        raw.get("player_hotkeys_enabled"), cfg["player_hotkeys_enabled"]
    )
    for action, _label in PLAYER_HOTKEY_ACTIONS:
        key_name = f"player_hotkey_{action}"
        try:
            cfg[key_name] = validate_player_hotkey(raw.get(key_name))
        except ValueError:
            cfg[key_name] = PLAYER_HOTKEY_DEFAULTS[action]
    cfg["player_volume"] = _clamp_int(
        raw.get("player_volume"), cfg["player_volume"], 0, 100
    )
    cfg["player_muted"] = _as_bool(
        raw.get("player_muted"), cfg["player_muted"]
    )
    try:
        cfg["player_speed"] = validate_player_speed(
            raw.get("player_speed", cfg["player_speed"])
        )
    except ValueError:
        cfg["player_speed"] = PLAYER_DEFAULT_SPEED
    cfg["player_loop"] = _as_bool(raw.get("player_loop"), cfg["player_loop"])
    cfg["player_width"] = _clamp_int(
        raw.get("player_width"),
        cfg["player_width"],
        PLAYER_MIN_WIDTH,
        PLAYER_MAX_WIDTH,
    )
    cfg["player_height"] = _clamp_int(
        raw.get("player_height"),
        cfg["player_height"],
        PLAYER_MIN_HEIGHT,
        PLAYER_MAX_HEIGHT,
    )
    cfg["player_fullscreen"] = _as_bool(
        raw.get("player_fullscreen"), cfg["player_fullscreen"]
    )

    try:
        cfg["clip_name_template"] = validate_clip_name_template(
            raw.get("clip_name_template")
        )
    except ValueError:
        cfg["clip_name_template"] = ""
    cfg["app_profiles_enabled"] = _as_bool(
        raw.get("app_profiles_enabled"), cfg["app_profiles_enabled"]
    )
    cfg["app_profiles"] = normalize_app_profiles(raw.get("app_profiles"))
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
    normalized = normalize_config(raw)
    if os.name == "nt" and isinstance(raw, dict):
        protected = raw.get("obs_password_dpapi")
        if isinstance(protected, str) and protected:
            try:
                normalized["obs_password"] = credentials.unprotect(protected)
            except (OSError, ValueError):
                normalized["obs_password"] = ""
        elif normalized["obs_password"]:
            # Migrate legacy plaintext using the same atomic writer as Apply.
            # Leave the original intact if encryption or file access fails.
            try:
                if target.read_text(encoding="utf-8") == text:
                    save_config(normalized, target)
            except (OSError, UnicodeError):
                pass
    return normalized


def save_config(cfg: dict[str, Any], path: Path | None = None) -> dict[str, Any]:
    target = Path(path) if path is not None else paths.config_file()
    normalized = normalize_config(cfg)
    stored = dict(normalized)
    if os.name == "nt":
        password = stored.pop("obs_password")
        if password:
            stored["obs_password_dpapi"] = credentials.protect(password)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".json", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(stored, fh, indent=2, sort_keys=True)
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
