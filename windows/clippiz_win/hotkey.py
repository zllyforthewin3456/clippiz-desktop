"""Windows global hotkey parsing and registration helpers.

Parsing is pure Python so it can be tested on any OS. Actual registration uses
RegisterHotKey from user32 on Windows.
"""
from __future__ import annotations

import ctypes
import sys

DEFAULT_HOTKEY = "Ctrl+Shift+S"

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

_MODIFIER_ALIASES = {
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "alt": "Alt",
    "shift": "Shift",
    "win": "Win",
    "windows": "Win",
    "meta": "Win",
    "super": "Win",
}
_MODIFIER_ORDER = ("Ctrl", "Alt", "Shift", "Win")
_MODIFIER_FLAGS = {
    "Ctrl": MOD_CONTROL,
    "Alt": MOD_ALT,
    "Shift": MOD_SHIFT,
    "Win": MOD_WIN,
}

_SPECIAL_KEYS = {
    "space": ("Space", 0x20),
    "tab": ("Tab", 0x09),
    "enter": ("Enter", 0x0D),
    "return": ("Enter", 0x0D),
    "escape": ("Escape", 0x1B),
    "esc": ("Escape", 0x1B),
    "backspace": ("Backspace", 0x08),
    "insert": ("Insert", 0x2D),
    "delete": ("Delete", 0x2E),
    "home": ("Home", 0x24),
    "end": ("End", 0x23),
    "pageup": ("PageUp", 0x21),
    "page_up": ("PageUp", 0x21),
    "pagedown": ("PageDown", 0x22),
    "page_down": ("PageDown", 0x22),
    "left": ("Left", 0x25),
    "up": ("Up", 0x26),
    "right": ("Right", 0x27),
    "down": ("Down", 0x28),
    "printscreen": ("PrintScreen", 0x2C),
    "prtsc": ("PrintScreen", 0x2C),
    "pause": ("Pause", 0x13),
}


def _parse_key(token: str) -> tuple[str, int]:
    key = token.strip()
    low = key.lower()
    if low in _SPECIAL_KEYS:
        return _SPECIAL_KEYS[low]
    if len(key) == 1 and key.isalpha():
        letter = key.upper()
        return letter, ord(letter)
    if len(key) == 1 and key.isdigit():
        return key, ord(key)
    if low.startswith("f") and low[1:].isdigit():
        number = int(low[1:])
        if 1 <= number <= 24:
            return f"F{number}", 0x70 + number - 1
    raise ValueError(f"Unsupported hotkey key: {token!r}")


def parse_hotkey(text: str) -> tuple[int, int, str]:
    """Return (modifier_flags, virtual_key, canonical_label)."""
    if not isinstance(text, str) or not text.strip():
        raise ValueError("Hotkey cannot be empty")
    parts = [part.strip() for part in text.split("+") if part.strip()]
    if not parts:
        raise ValueError("Hotkey cannot be empty")
    modifiers: set[str] = set()
    for part in parts[:-1]:
        canonical = _MODIFIER_ALIASES.get(part.lower())
        if canonical is None:
            raise ValueError(f"Unsupported hotkey modifier: {part!r}")
        modifiers.add(canonical)
    key_label, vk = _parse_key(parts[-1])
    if not modifiers and not (key_label.startswith("F") or key_label == "PrintScreen"):
        raise ValueError("Global hotkey needs Ctrl, Alt, Shift or Win (or use an F1-F24 key)")
    ordered = [name for name in _MODIFIER_ORDER if name in modifiers]
    flags = 0
    for name in ordered:
        flags |= _MODIFIER_FLAGS[name]
    canonical = "+".join([*ordered, key_label])
    return flags, vk, canonical


def normalize_hotkey(text: str) -> str:
    return parse_hotkey(text)[2]


def register_hotkey(hwnd: int, hotkey_id: int, text: str) -> tuple[int, int]:
    """Register a global hotkey on Windows; raises OSError on failure."""
    if sys.platform != "win32":
        raise OSError("Global hotkey registration is only available on Windows")
    mods, vk, _canonical = parse_hotkey(text)
    user32 = ctypes.windll.user32
    user32.RegisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
    user32.RegisterHotKey.restype = ctypes.c_int
    if not user32.RegisterHotKey(hwnd or 0, int(hotkey_id), mods | MOD_NOREPEAT, vk):
        raise OSError(
            f"Could not register global hotkey {text!r} (it may already be in use)"
        )
    return mods, vk


def unregister_hotkey(hwnd: int, hotkey_id: int) -> None:
    if sys.platform != "win32":
        return
    try:
        user32 = ctypes.windll.user32
        user32.UnregisterHotKey.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.UnregisterHotKey.restype = ctypes.c_int
        user32.UnregisterHotKey(hwnd or 0, int(hotkey_id))
    except Exception:
        pass
