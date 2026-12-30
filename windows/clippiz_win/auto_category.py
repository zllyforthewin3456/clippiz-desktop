"""Automatic game/app category naming for the Windows build.

This module is pure Python (no Windows or Qt imports) so the naming and
validation rules can be unit-tested on any OS.
"""
from __future__ import annotations

import re

MAX_CATEGORY_NAME = 48

_EXECUTABLE_SUFFIX_RE = re.compile(
    r"\.(?:exe|appimage|bin|sh)$", re.IGNORECASE
)
_UNSAFE_CHARS_RE = re.compile(
    r'[<>:"/\\|?*\x00-\x1f\x7f]+'
)
_WHITESPACE_RE = re.compile(r"\s+")
_GENERIC_LAUNCHER_RE = re.compile(
    r"^(?:steam_app_\d*|steam|wine\d*|wine-preloader|proton(?:[-_].*)?|"
    r"gamescope|game|application|unknown|javaw?|electron)$",
    re.IGNORECASE,
)
_RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_category_text(value: object, limit: int = MAX_CATEGORY_NAME) -> str:
    """Turn arbitrary process/title text into a safe Windows folder name."""
    cleaned = _UNSAFE_CHARS_RE.sub(" ", str(value or ""))
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" .")
    cleaned = cleaned[:limit].rstrip(" .")
    return cleaned


def _process_basename(process_name: object) -> str:
    raw = str(process_name or "").strip()
    if not raw:
        return ""
    # Process paths may use either separator; tests also pass bare names.
    return raw.replace("\\", "/").rsplit("/", 1)[-1]


def category_name_for_process(
    process_name: object,
    window_title: object,
) -> str:
    """Choose a readable category name for a foreground process/title.

    Executables and generic Java/Steam/Wine/Electron launchers use the window
    title when available (e.g. ``VALORANT-Win64-Shipping.exe`` + ``Valorant``
    -> ``Valorant``; ``javaw.exe`` + ``Minecraft* 1.21`` -> ``Minecraft 1.21``).
    Other processes use their stable executable basename.
    """
    raw_process = _process_basename(process_name)
    is_executable = bool(_EXECUTABLE_SUFFIX_RE.search(raw_process))
    process_base = sanitize_category_text(
        _EXECUTABLE_SUFFIX_RE.sub("", raw_process)
    )
    title = sanitize_category_text(window_title)
    is_generic = bool(
        _GENERIC_LAUNCHER_RE.match(process_base)
        or _GENERIC_LAUNCHER_RE.match(sanitize_category_text(raw_process))
    )
    if (is_executable or is_generic) and title:
        candidate = title
    else:
        candidate = process_base or title
    if not candidate:
        return ""
    first_component = candidate.split(".", 1)[0].upper()
    if first_component in _RESERVED_WINDOWS_NAMES:
        suffix = " App"
        candidate = (
            candidate[: MAX_CATEGORY_NAME - len(suffix)].rstrip(" .") + suffix
        )
    if not candidate or candidate in (".", "..") or candidate.startswith("."):
        return ""
    return candidate
