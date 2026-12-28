"""App theme personalization loaded from a user-editable folder.

A ``theme/`` folder in the app data root can contain ``theme.json`` plus an
optional custom app icon and background image. Missing or invalid fields fall
back to the built-in defaults so a bad edit can never break startup.
"""

from __future__ import annotations

import json
import math
import os
from pathlib import Path
from typing import Any, Optional

THEME_DIR_NAME = "theme"
THEME_MANIFEST_NAME = "theme.json"
THEME_README_NAME = "README.md"
MAX_ICON_BYTES = 8 * 1024 * 1024
MAX_BACKGROUND_BYTES = 32 * 1024 * 1024
_IMAGE_EXTENSIONS = {".svg", ".png", ".jpg", ".jpeg", ".webp"}

DEFAULT_THEME: dict[str, Any] = {
    "name": "Default",
    "app_name": "Clippiz",
    "accent": "#2f69ad",
    "background": "#070a0f",
    "background_alt": "#0c1524",
    "surface": "#0d131d",
    "surface_alt": "#111b29",
    "text": "#e7eef8",
    "icon": "",
    "background_image": "",
}


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    text = value.strip().lstrip("#")
    if len(text) == 3:
        text = "".join(ch * 2 for ch in text)
    if len(text) != 6:
        raise ValueError("invalid hex color")
    return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)


def rgb_to_hex(rgb: tuple[float, float, float]) -> str:
    channels = [max(0, min(255, int(round(value)))) for value in rgb]
    return "#" + "".join(f"{channel:02x}" for channel in channels)


def normalize_hex(value: object, default: str) -> str:
    if not isinstance(value, str):
        return default
    raw = value.strip()
    if raw and not raw.startswith("#"):
        raw = "#" + raw
    try:
        return rgb_to_hex(tuple(float(v) for v in hex_to_rgb(raw)))
    except (ValueError, TypeError):
        return default


def blend(first: str, second: str, amount: float) -> str:
    """Mix two hex colors; amount 0 = first, 1 = second."""
    try:
        a = hex_to_rgb(first)
        b = hex_to_rgb(second)
    except ValueError:
        return first
    t = max(0.0, min(1.0, float(amount)))
    return rgb_to_hex(tuple(a[i] * (1.0 - t) + b[i] * t for i in range(3)))


def lighten(color: str, amount: float) -> str:
    return blend(color, "#ffffff", amount)


def darken(color: str, amount: float) -> str:
    return blend(color, "#000000", amount)


def _luminance(color: str) -> float:
    try:
        r, g, b = (channel / 255.0 for channel in hex_to_rgb(color))
    except ValueError:
        return 0.0

    def linear(channel: float) -> float:
        return channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4

    return 0.2126 * linear(r) + 0.7152 * linear(g) + 0.0722 * linear(b)


def contrast_text(*colors: str) -> str:
    """Pick a readable foreground for an accent surface."""
    try:
        avg = sum(_luminance(color) for color in colors) / max(1, len(colors))
    except Exception:
        return "#ffffff"
    return "#0a111a" if avg > 0.48 else "#ffffff"


def rgba(color: str, alpha: float) -> str:
    try:
        r, g, b = hex_to_rgb(color)
    except ValueError:
        return color
    return f"rgba({r}, {g}, {b}, {max(0.0, min(1.0, float(alpha))):.3f})"


def _asset_path(theme_dir: Path, raw: object, max_bytes: int) -> str:
    if not isinstance(raw, str) or not raw.strip():
        return ""
    candidate = Path(os.path.expanduser(raw.strip()))
    if not candidate.is_absolute():
        candidate = theme_dir / candidate
    try:
        root = theme_dir.resolve()
        resolved = candidate.resolve(strict=True)
    except OSError:
        return ""
    if resolved == root or root not in resolved.parents:
        return ""
    if resolved.suffix.lower() not in _IMAGE_EXTENSIONS:
        return ""
    try:
        if not resolved.is_file():
            return ""
        size = resolved.stat().st_size
    except OSError:
        return ""
    if size <= 0 or size > max_bytes:
        return ""
    return str(resolved)


def theme_dir(root: Path | str) -> Path:
    return Path(root) / THEME_DIR_NAME


def load_theme(
    folder: Path | str,
    *,
    defaults: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Load and validate ``theme.json`` from *folder*, returning a palette."""
    base = dict(DEFAULT_THEME)
    if isinstance(defaults, dict):
        base.update({key: value for key, value in defaults.items() if value is not None})
    folder = Path(folder)
    manifest: dict[str, Any] = {}
    manifest_path = folder / THEME_MANIFEST_NAME
    try:
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(raw, dict):
            manifest = raw
    except (OSError, ValueError, json.JSONDecodeError):
        manifest = {}

    def text_field(key: str, fallback: str, limit: int = 80) -> str:
        value = manifest.get(key)
        if not isinstance(value, str):
            return fallback
        cleaned = " ".join(value.strip().split())
        return cleaned[:limit] if cleaned else fallback

    name = text_field("name", str(base.get("name") or "Default"), 64)
    app_name = text_field("app_name", str(base.get("app_name") or "Clippiz"), 48)
    accent = normalize_hex(manifest.get("accent"), normalize_hex(base["accent"], "#2f69ad"))
    background = normalize_hex(
        manifest.get("background"), normalize_hex(base["background"], "#070a0f")
    )
    background_alt = normalize_hex(
        manifest.get("background_alt"),
        normalize_hex(base["background_alt"], "#0c1524"),
    )
    surface = normalize_hex(
        manifest.get("surface"), normalize_hex(base["surface"], "#0d131d")
    )
    surface_alt = normalize_hex(
        manifest.get("surface_alt"), normalize_hex(base["surface_alt"], "#111b29")
    )
    text = normalize_hex(manifest.get("text"), normalize_hex(base["text"], "#e7eef8"))

    accent_bright = normalize_hex(manifest.get("accent_bright"), lighten(accent, 0.24))
    accent_dark = normalize_hex(manifest.get("accent_dark"), darken(accent, 0.22))
    accent_text = normalize_hex(
        manifest.get("accent_text"), contrast_text(accent, accent_dark)
    )
    muted = normalize_hex(manifest.get("muted"), blend(text, background, 0.44))
    border = normalize_hex(manifest.get("border"), blend(surface, text, 0.17))
    surface_hover = normalize_hex(
        manifest.get("surface_hover"), blend(surface_alt, text, 0.08)
    )
    background_dark = normalize_hex(
        manifest.get("background_dark"), darken(background, 0.28)
    )
    header_bg = normalize_hex(
        manifest.get("header_bg"), blend(background, surface, 0.52)
    )
    palette: dict[str, Any] = {
        "name": name,
        "app_name": app_name,
        "accent": accent,
        "accent_bright": accent_bright,
        "accent_dark": accent_dark,
        "accent_text": accent_text,
        "accent_soft": blend(background, accent, 0.22),
        "background": background,
        "background_alt": background_alt,
        "background_dark": background_dark,
        "surface": surface,
        "surface_alt": surface_alt,
        "surface_hover": surface_hover,
        "header_bg": header_bg,
        "text": text,
        "muted": muted,
        "border": border,
        "icon_path": _asset_path(folder, manifest.get("icon", ""), MAX_ICON_BYTES),
        "background_image": _asset_path(
            folder, manifest.get("background_image", ""), MAX_BACKGROUND_BYTES
        ),
        "theme_dir": str(folder),
        "manifest_exists": manifest_path.is_file(),
    }
    return palette


_THEME_README = """# Clippiz app theme folder

Edit `theme.json` in this folder, then use **Settings → About → Reload theme**
or restart Clippiz.

Fields:
- `name`: theme label
- `app_name`: name shown in the app header/window (e.g. "My Clippiz")
- `accent`: main highlight/button color (`#rrggbb`)
- `accent_bright` / `accent_dark` / `accent_text`: optional accent overrides
- `background`: main window background color
- `background_alt`: lighter gradient background color
- `surface`: card/panel color
- `surface_alt`: elevated card/panel color
- `text`: primary text color
- `icon`: optional image in this folder (`.svg`, `.png`, `.jpg`, `.webp`)
- `background_image`: optional window background image in this folder

Example:
```json
{
  "name": "Ocean",
  "app_name": "Clippiz",
  "accent": "#1ea8d8",
  "background": "#061018",
  "background_alt": "#0b2233",
  "surface": "#0b1723",
  "surface_alt": "#102335",
  "text": "#eaf7ff",
  "icon": "icon.svg",
  "background_image": ""
}
```

Paths for `icon` and `background_image` must stay inside this theme folder.
"""


def ensure_theme_folder(
    folder: Path | str,
    *,
    defaults: Optional[dict[str, Any]] = None,
) -> bool:
    """Create the theme folder, example manifest, and README if missing."""
    folder = Path(folder)
    base = dict(DEFAULT_THEME)
    if isinstance(defaults, dict):
        base.update({key: value for key, value in defaults.items() if value is not None})
    try:
        folder.mkdir(parents=True, exist_ok=True)
        manifest = folder / THEME_MANIFEST_NAME
        if not manifest.exists():
            sample = {
                "name": str(base.get("name") or "Default"),
                "app_name": str(base.get("app_name") or "Clippiz"),
                "accent": normalize_hex(base.get("accent"), "#2f69ad"),
                "background": normalize_hex(base.get("background"), "#070a0f"),
                "background_alt": normalize_hex(base.get("background_alt"), "#0c1524"),
                "surface": normalize_hex(base.get("surface"), "#0d131d"),
                "surface_alt": normalize_hex(base.get("surface_alt"), "#111b29"),
                "text": normalize_hex(base.get("text"), "#e7eef8"),
                "icon": "",
                "background_image": "",
            }
            manifest.write_text(
                json.dumps(sample, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
        readme = folder / THEME_README_NAME
        if not readme.exists():
            readme.write_text(_THEME_README, encoding="utf-8")
        return True
    except OSError:
        return False
