"""Shared clip filename validation/normalization helpers."""
from __future__ import annotations

from pathlib import Path

CLIP_EXTENSIONS = (".mp4", ".mkv", ".mov", ".webm")


def normalize_clip_filename(new_name: object, current_name: str) -> str:
    """Validate a new clip filename, preserving the current extension."""
    if not isinstance(new_name, str):
        raise ValueError("Clip name must be text")
    cleaned = new_name.strip()
    if not cleaned:
        raise ValueError("Clip name cannot be empty")
    if len(cleaned) > 240:
        raise ValueError("Clip name is too long")
    if cleaned in (".", "..") or cleaned.startswith("."):
        raise ValueError("Clip name cannot start with a dot or be . or ..")
    if "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
        raise ValueError("Clip name cannot contain / or \\")
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in cleaned):
        raise ValueError("Clip name cannot contain control characters")
    old_suffix = Path(current_name).suffix
    if not Path(cleaned).suffix and old_suffix:
        cleaned += old_suffix
    if Path(cleaned).suffix.lower() not in CLIP_EXTENSIONS:
        raise ValueError("Clip name must end with " + ", ".join(CLIP_EXTENSIONS))
    return cleaned
