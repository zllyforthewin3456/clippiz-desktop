"""Configuration handling for Clippiz.

Config lives in <root>/config/config.json. Everything is validated and
normalized on load/save so a bad value can't produce a broken command line.
"""
from __future__ import annotations

import json
import math
import os
import re
import shutil
import string
import tempfile
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Optional

from . import categories, paths

APP_NAME = "Clippiz"
HOTKEY_DEFAULT = "Mod+Shift+S"

# Built-in player keyboard shortcuts. Each action can be changed in Settings or
# set to "None" (disabled); the global switch disables all of them at once.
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
    "period": "Period",
}
for _letter in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    _PLAYER_KEY_ALIASES[_letter] = _letter
    _PLAYER_KEY_ALIASES[_letter.lower()] = _letter
for _digit in "0123456789":
    _PLAYER_KEY_ALIASES[_digit] = _digit
for _number in range(1, 13):
    _PLAYER_KEY_ALIASES[f"f{_number}"] = f"F{_number}"
    _PLAYER_KEY_ALIASES[f"F{_number}"] = f"F{_number}"


def validate_player_hotkey(value: object) -> str:
    """Validate one player shortcut key; return canonical name or ``None``.

    ``None`` (the string) means the action is deliberately disabled. The
    canonical spelling is what the Settings combo boxes show.
    """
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


PLAYER_HOTKEY_CONFIG_KEYS = {
    "player_hotkeys_enabled",
    *(f"player_hotkey_{action}" for action, _label in PLAYER_HOTKEY_ACTIONS),
}

# Player window preferences (volume/mute/speed/loop and remembered geometry).
# These only affect the local player window, never capture.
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

SAVE_SOUND_CHOICES = ["chime", "pop", "success", "custom", "off"]

# Per-app intelligence: clip naming placeholders and profile overrides.
CLIP_NAME_TEMPLATE_FIELDS = ("app", "title", "date", "time", "profile")
APP_PROFILE_MAX_COUNT = 40
APP_PROFILE_OVERRIDE_KEYS = (
    "fps",
    "buffer_seconds",
    "bitrate_kbps",
    "encoder",
    "codec",
    "audio_output",
    "audio_mic",
    "audio_output_device",
    "audio_input_device",
)

DEFAULTS: dict = {
    # niri keybinding that triggers a replay save (niri syntax).
    "hotkey": HOTKEY_DEFAULT,
    # Replay buffer length in seconds. Also the default clip length saved.
    "buffer_seconds": 60,
    # Video capture settings.
    "capture_source": "auto",  # "auto" | "portal" | "monitor:<name>" | "screen"
    # "fullscreen" uses capture_source above; "window" captures one app window
    # (niri Dynamic Cast Target via the portal picker).
    "capture_mode": "fullscreen",
    "capture_window_id": 0,
    "capture_window_app_id": "",
    "capture_window_title": "",
    "fps": 60,
    "cursor": True,
    # Encoding settings.
    "encoder": "gpu",       # "gpu" | "cpu"
    "codec": "h264",        # "h264" | "hevc" | "av1" (cpu only supports h264)
    "quality": "very_high",  # "medium" | "high" | "very_high" | "ultra"
    "rate_mode": "cbr",     # "cbr" (recommended for replay buffer) | "auto" (QP)
    "bitrate_kbps": 20000,
    # Audio: desktop output and/or microphone. Device IDs come from
    # `gpu-screen-recorder --list-audio-devices`; defaults follow the system
    # default output/input automatically.
    "audio_output": True,
    "audio_mic": False,
    "audio_output_device": "default_output",
    "audio_input_device": "default_input",
    # Built-in player keyboard shortcuts (optional and editable in Settings).
    "player_hotkeys_enabled": True,
    **{
        f"player_hotkey_{action}": key
        for action, key in PLAYER_HOTKEY_DEFAULTS.items()
    },
    # Player window preferences: audio volume/mute and remembered geometry.
    "player_volume": 100,
    "player_muted": False,
    "player_speed": PLAYER_DEFAULT_SPEED,
    "player_loop": False,
    "player_width": PLAYER_DEFAULT_WIDTH,
    "player_height": PLAYER_DEFAULT_HEIGHT,
    "player_fullscreen": False,
    # Sound played after each successful clip save (or "off" to silence).
    "save_sound": "chime",
    # Absolute path to a user-chosen audio file when save_sound == "custom".
    "save_sound_file": "",
    # Storage management: 0 means unlimited/disabled.
    "retention_days": 0,
    "max_clips": 0,
    "min_free_space_gb": 1,
    # Gallery view state and optional XDG login autostart.
    "gallery_search": "",
    "gallery_sort": "newest",
    "gallery_filter": "__all__",
    "autostart_tray": False,
    # Per-app intelligence based on the focused niri window. Categories are
    # created automatically per game/app by default; can be turned off in
    # Settings → Apps.
    "auto_categorize": True,
    # Empty keeps gpu-screen-recorder's own filename. Placeholders:
    # {app}, {title}, {date}, {time}, {profile}.
    "clip_name_template": "",
    "app_profiles_enabled": True,
    "app_profiles": [],
}

QUALITY_PRESETS = ["medium", "high", "very_high", "ultra"]
QUALITY_LABELS = {
    "medium": "Medium",
    "high": "High",
    "very_high": "Very high",
    "ultra": "Ultra",
}

# Encoder selections shown in the UI, in order.
ENCODER_CHOICES = [
    {"id": "gpu-h264", "encoder": "gpu", "codec": "h264", "label": "GPU — H.264 (hardware)"},
    {"id": "gpu-hevc", "encoder": "gpu", "codec": "hevc", "label": "GPU — HEVC / H.265 (hardware)"},
    {"id": "gpu-av1", "encoder": "gpu", "codec": "av1", "label": "GPU — AV1 (hardware)"},
    {"id": "cpu-h264", "encoder": "cpu", "codec": "h264", "label": "CPU — H.264 (x264, software)"},
]


def encoder_choice_id(cfg: dict) -> str:
    if cfg.get("encoder") == "cpu":
        return "cpu-h264"
    codec = cfg.get("codec", "h264")
    return f"gpu-{codec}" if codec in ("h264", "hevc", "av1") else "gpu-h264"


# Fields that require gpu-screen-recorder to be restarted when changed.
# Player shortcuts/window state only affect the clip player window, not capture.
RESTART_KEYS = (
    set(DEFAULTS)
    - {
        "hotkey",
        "save_sound",
        "save_sound_file",
        "retention_days",
        "max_clips",
        "min_free_space_gb",
        "gallery_search",
        "gallery_sort",
        "gallery_filter",
        "autostart_tray",
        "auto_categorize",
        "clip_name_template",
    }
    - PLAYER_HOTKEY_CONFIG_KEYS
    - PLAYER_STATE_CONFIG_KEYS
)

_MODIFIER_KEYS = {
    "mod", "ctrl", "control", "shift", "alt", "super", "win", "meta",
    "mod2", "mod3", "mod4", "mod5", "iso_level3_shift", "iso_level5_shift",
    "hyper",
}
_HOTKEY_RE = re.compile(r"^[A-Za-z0-9_+\-]+$")


def validate_hotkey(value: object) -> str:
    """Validate a hotkey in niri config syntax (e.g. ``Mod+Shift+S``)."""
    if not isinstance(value, str):
        raise ValueError("Hotkey must be text")
    hotkey = value.strip()
    if not hotkey:
        raise ValueError("Hotkey cannot be empty")
    if len(hotkey) > 64:
        raise ValueError("Hotkey is too long")
    if not _HOTKEY_RE.match(hotkey):
        raise ValueError("Hotkey may only contain letters, digits, '+' and '_'")
    parts = hotkey.split("+")
    if any(not p for p in parts):
        raise ValueError("Hotkey has an empty part; example: Mod+Shift+S")
    if len(parts) >= 2 and parts[-1].lower() in _MODIFIER_KEYS:
        raise ValueError("Hotkey needs a key after the modifier; example: Mod+Shift+S")
    if len(parts) == 1 and parts[0].lower() in _MODIFIER_KEYS:
        raise ValueError("Hotkey needs a key in addition to the modifier; example: Mod+Shift+S")
    return hotkey


def hotkey_from_key_event(
    key_name: str,
    *,
    ctrl: bool = False,
    alt: bool = False,
    shift: bool = False,
    super_key: bool = False,
) -> str:
    """Build a niri-style shortcut string from a captured key event.

    Accepts the key name reported by Gdk.keyval_name() and modifier flags.
    Super is mapped to niri's portable ``Mod`` prefix. At least one modifier
    is required except for function keys and Print.
    """
    raw = str(key_name or "").strip()
    if not raw:
        raise ValueError("Unsupported key")
    aliases = {
        "space": "Space",
        "Return": "Return",
        "BackSpace": "BackSpace",
        "Delete": "Delete",
        "Insert": "Insert",
        "Home": "Home",
        "End": "End",
        "Page_Up": "Page_Up",
        "Page_Down": "Page_Down",
        "Print": "Print",
        "Tab": "Tab",
        "Escape": "Escape",
    }
    if raw in aliases:
        key = aliases[raw]
    elif len(raw) == 1:
        key = raw.upper() if raw.isalpha() else raw
    else:
        key = raw
    mods: list[str] = []
    if super_key:
        mods.append("Mod")
    if ctrl:
        mods.append("Ctrl")
    if alt:
        mods.append("Alt")
    if shift:
        mods.append("Shift")
    standalone = key in ("Print",) or bool(re.fullmatch(r"F([1-9]|1[0-2])", key))
    if not mods and not standalone:
        raise ValueError("Add a modifier such as Mod, Ctrl, Alt or Shift")
    try:
        return validate_hotkey("+".join([*mods, key]))
    except ValueError as exc:
        raise ValueError(f"Unsupported shortcut key: {key}") from exc


def _int_in(value: object, low: int, high: int, default: int) -> int:
    try:
        if isinstance(value, bool):
            raise ValueError
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        number = default
    return max(low, min(high, number))


def _audio_device(value: object, default: str) -> str:
    if not isinstance(value, str):
        return default
    cleaned = value.strip()
    if (
        not cleaned
        or len(cleaned) > 256
        or cleaned.startswith("-")
        or any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned)
    ):
        return default
    return cleaned


def _bool(value: object, default: bool) -> bool:
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in ("1", "true", "yes", "on"):
            return True
        if lowered in ("0", "false", "no", "off"):
            return False
    return default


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


def _int_or_none(value: object, low: int, high: int) -> Optional[int]:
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
    cleaned = _audio_device(value, "")
    return cleaned or None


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
    # Bound work on malformed/oversized config strings before filtering.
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


def normalize_app_profile(raw: object) -> Optional[dict[str, Any]]:
    """Validate one per-app profile; return a normalized dict or None."""
    if not isinstance(raw, dict):
        return None
    match_app_id = _clean_match_text(raw.get("match_app_id"), 128)
    match_title = _clean_match_text(raw.get("match_title"), 256)
    if not match_app_id and not match_title:
        return None
    name = (
        _clean_match_text(raw.get("name"), 64)
        or match_app_id[:64].strip()
        or match_title[:64].strip()
    )
    category = _clean_match_text(raw.get("category"), 64)
    if category:
        try:
            category = categories.validate_category_name(category)
        except ValueError:
            category = ""

    encoder = raw.get("encoder")
    if encoder not in ("gpu", "cpu"):
        encoder = None
    codec = raw.get("codec")
    if codec not in ("h264", "hevc", "av1"):
        codec = None
    if encoder is None and codec is not None:
        # A codec alone is ambiguous about hardware vs software; only keep it
        # when an encoder override accompanies it.
        codec = None
    if encoder == "cpu":
        codec = "h264"

    return {
        "name": name,
        "match_app_id": match_app_id,
        "match_title": match_title,
        "category": category,
        "fps": _int_or_none(raw.get("fps"), 15, 240),
        "buffer_seconds": _int_or_none(raw.get("buffer_seconds"), 2, 86400),
        "bitrate_kbps": _int_or_none(raw.get("bitrate_kbps"), 500, 200000),
        "encoder": encoder,
        "codec": codec,
        "audio_output": _bool_or_none(raw.get("audio_output")),
        "audio_mic": _bool_or_none(raw.get("audio_mic")),
        "audio_output_device": _audio_device_or_none(
            raw.get("audio_output_device")
        ),
        "audio_input_device": _audio_device_or_none(
            raw.get("audio_input_device")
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


def normalize_config(raw: object) -> dict:
    """Return a valid config dict, filling defaults for missing/invalid fields."""
    cfg = deepcopy(DEFAULTS)
    if isinstance(raw, dict):
        for key in DEFAULTS:
            if key in raw:
                cfg[key] = raw[key]

    try:
        cfg["hotkey"] = validate_hotkey(cfg.get("hotkey"))
    except ValueError:
        cfg["hotkey"] = HOTKEY_DEFAULT

    cfg["buffer_seconds"] = _int_in(cfg.get("buffer_seconds"), 2, 86400, 60)
    cfg["fps"] = _int_in(cfg.get("fps"), 15, 240, 60)
    cfg["bitrate_kbps"] = _int_in(cfg.get("bitrate_kbps"), 500, 200000, 20000)
    cfg["cursor"] = _bool(cfg.get("cursor"), True)
    cfg["audio_output"] = _bool(cfg.get("audio_output"), True)
    cfg["audio_mic"] = _bool(cfg.get("audio_mic"), False)
    cfg["audio_output_device"] = _audio_device(
        cfg.get("audio_output_device"), "default_output"
    )
    cfg["audio_input_device"] = _audio_device(
        cfg.get("audio_input_device"), "default_input"
    )

    source = cfg.get("capture_source")
    if not isinstance(source, str) or not (
        source in ("auto", "portal", "screen")
        or (source.startswith("monitor:") and len(source) > len("monitor:")
            and source == source.strip())
    ):
        source = DEFAULTS["capture_source"]
    cfg["capture_source"] = source

    capture_mode = cfg.get("capture_mode")
    if capture_mode not in ("fullscreen", "window"):
        capture_mode = "fullscreen"
    cfg["capture_mode"] = capture_mode
    try:
        win_id = int(cfg.get("capture_window_id") or 0)
    except (TypeError, ValueError, OverflowError):
        win_id = 0
    cfg["capture_window_id"] = max(0, win_id)
    for key in ("capture_window_app_id", "capture_window_title"):
        value = cfg.get(key)
        if not isinstance(value, str) or "\x00" in value:
            value = ""
        cfg[key] = value.strip()[:512]

    encoder = cfg.get("encoder")
    if encoder not in ("gpu", "cpu"):
        encoder = "gpu"
    codec = cfg.get("codec")
    if codec not in ("h264", "hevc", "av1"):
        codec = "h264"
    if encoder == "cpu":
        codec = "h264"
    cfg["encoder"] = encoder
    cfg["codec"] = codec

    quality = cfg.get("quality")
    if quality not in QUALITY_PRESETS:
        quality = "very_high"
    cfg["quality"] = quality

    rate_mode = cfg.get("rate_mode")
    if rate_mode not in ("auto", "cbr"):
        rate_mode = "cbr"
    cfg["rate_mode"] = rate_mode

    cfg["player_hotkeys_enabled"] = _bool(
        cfg.get("player_hotkeys_enabled"), True
    )
    for action, _label in PLAYER_HOTKEY_ACTIONS:
        key_name = f"player_hotkey_{action}"
        try:
            cfg[key_name] = validate_player_hotkey(cfg.get(key_name))
        except ValueError:
            cfg[key_name] = PLAYER_HOTKEY_DEFAULTS[action]

    cfg["player_volume"] = _int_in(cfg.get("player_volume"), 0, 100, 100)
    cfg["player_muted"] = _bool(cfg.get("player_muted"), False)
    try:
        cfg["player_speed"] = validate_player_speed(cfg.get("player_speed"))
    except ValueError:
        cfg["player_speed"] = PLAYER_DEFAULT_SPEED
    cfg["player_loop"] = _bool(cfg.get("player_loop"), False)
    cfg["player_width"] = _int_in(
        cfg.get("player_width"),
        PLAYER_MIN_WIDTH,
        PLAYER_MAX_WIDTH,
        PLAYER_DEFAULT_WIDTH,
    )
    cfg["player_height"] = _int_in(
        cfg.get("player_height"),
        PLAYER_MIN_HEIGHT,
        PLAYER_MAX_HEIGHT,
        PLAYER_DEFAULT_HEIGHT,
    )
    cfg["player_fullscreen"] = _bool(cfg.get("player_fullscreen"), False)

    sound = cfg.get("save_sound")
    if sound not in SAVE_SOUND_CHOICES:
        sound = "chime"
    cfg["save_sound"] = sound
    sound_file = cfg.get("save_sound_file")
    if not isinstance(sound_file, str) or "\x00" in sound_file:
        sound_file = ""
    cfg["save_sound_file"] = sound_file.strip()

    cfg["retention_days"] = _int_in(cfg.get("retention_days"), 0, 3650, 0)
    cfg["max_clips"] = _int_in(cfg.get("max_clips"), 0, 100000, 0)
    cfg["min_free_space_gb"] = _int_in(cfg.get("min_free_space_gb"), 0, 100000, 1)

    search = cfg.get("gallery_search")
    if not isinstance(search, str) or "\x00" in search:
        search = ""
    cfg["gallery_search"] = search.strip()[:200]
    sort_mode = cfg.get("gallery_sort")
    if sort_mode not in GALLERY_SORT_MODES:
        sort_mode = "newest"
    cfg["gallery_sort"] = sort_mode
    filt = cfg.get("gallery_filter")
    special_filters = ("__all__", "__favorites__", "__recent__")
    if (
        not isinstance(filt, str)
        or "\x00" in filt
        or len(filt) > 64
        or filt.startswith("__") and filt not in special_filters
    ):
        filt = "__all__"
    cfg["gallery_filter"] = filt.strip() if filt not in (*special_filters, "") else filt
    cfg["autostart_tray"] = _bool(cfg.get("autostart_tray"), False)

    cfg["auto_categorize"] = _bool(cfg.get("auto_categorize"), True)
    try:
        cfg["clip_name_template"] = validate_clip_name_template(
            cfg.get("clip_name_template")
        )
    except ValueError:
        cfg["clip_name_template"] = ""
    cfg["app_profiles_enabled"] = _bool(
        cfg.get("app_profiles_enabled"), True
    )
    cfg["app_profiles"] = normalize_app_profiles(cfg.get("app_profiles"))

    return cfg


_CONFIG_LOCK = threading.RLock()


def reset_config() -> dict:
    """Replace config.json with validated defaults (keeping previous as .bak)."""
    with _CONFIG_LOCK:
        return _save_config_unlocked(normalize_config({}))


def restore_backup_config() -> dict:
    """Restore config.json from config.json.bak after validating it."""
    path = paths.CONFIG_FILE
    backup = path.with_name(path.name + ".bak")
    with _CONFIG_LOCK:
        if backup.is_symlink() or not backup.is_file():
            raise FileNotFoundError(f"Config backup not found: {backup}")
        try:
            raw = json.loads(backup.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise ValueError(f"Config backup is not valid JSON: {exc}") from exc
        if not isinstance(raw, dict):
            raise ValueError("Config backup must contain a JSON object")
        normalized = normalize_config(raw)
        return _save_config_unlocked(normalized)


def _backup_broken_config(path: Path) -> None:
    """Keep an invalid config for inspection, using a collision-resistant name."""
    stamp = time.strftime("%Y%m%d-%H%M%S")
    backup = paths.CONFIG_DIR / f"config.broken-{stamp}-{time.time_ns()}.json"
    try:
        shutil.copy2(path, backup)
    except OSError:
        pass


def _repair_with_defaults(path: Path) -> dict:
    _backup_broken_config(path)
    cfg = normalize_config({})
    save_config(cfg)
    return cfg


def load_config() -> dict:
    """Load config from disk, normalizing it. Creates defaults on first run."""
    with _CONFIG_LOCK:
        return _load_config_unlocked()


def _load_config_unlocked() -> dict:
    paths.ensure_dirs(tighten_runtime=False)
    path = paths.CONFIG_FILE
    if not path.exists():
        cfg = normalize_config({})
        save_config(cfg)
        return cfg
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        # Keep the broken file for inspection (inside the project folder) and
        # fall back to defaults.
        return _repair_with_defaults(path)
    if not isinstance(raw, dict):
        # Valid JSON with the wrong top-level shape is still an unusable config.
        return _repair_with_defaults(path)
    cfg = normalize_config(raw)
    return cfg


def save_config(cfg: dict) -> dict:
    """Validate and atomically write config. Returns the normalized dict."""
    with _CONFIG_LOCK:
        return _save_config_unlocked(cfg)


def update_config(**updates: Any) -> dict:
    """Atomically merge *updates* into the current config and save it.

    Serializes read-modify-write cycles (for example debounced player volume
    saves racing each other) so concurrent updates cannot drop each other.
    """
    if not updates:
        return load_config()
    with _CONFIG_LOCK:
        cfg = _load_config_unlocked()
        cfg.update(updates)
        return _save_config_unlocked(cfg)


def _save_config_unlocked(cfg: dict) -> dict:
    paths.ensure_dirs(tighten_runtime=False)
    cfg = normalize_config(cfg)
    path = paths.CONFIG_FILE
    if path.is_file() and not path.is_symlink():
        try:
            backup = path.with_name(path.name + ".bak")
            if backup.is_symlink():
                backup.unlink(missing_ok=True)
            shutil.copy2(path, backup)
            os.chmod(backup, 0o600)
        except OSError:
            pass
    fd, tmp_name = tempfile.mkstemp(prefix=".config-", suffix=".tmp", dir=str(paths.CONFIG_DIR))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=2, sort_keys=True)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return cfg


def public_config(cfg: dict) -> dict:
    """Copy of config (currently same fields; keeps callers from mutating shared dicts)."""
    return deepcopy(cfg)
