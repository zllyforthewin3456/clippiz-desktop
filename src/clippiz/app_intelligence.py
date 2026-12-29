"""Per-app intelligence: match focused niri windows and organize clips.

This module is deliberately free of GTK/daemon dependencies so the matching,
naming and profile logic can be unit-tested in isolation.
"""

from __future__ import annotations

import datetime as _dt
import fnmatch
import json
import re
from pathlib import Path
from typing import Any, Optional

from . import categories, config, desktop, paths, safe_fs
from .window_capture import WindowInfo

# Windows belonging to Clippiz itself should not change the active profile or
# become the category/name of a clip when the user opens Clippiz to save or
# adjust settings.
SELF_APP_IDS = frozenset({desktop.APP_ID.casefold(), "app.clippiz.clippiz", "clippiz"})

_UNSAFE_CHARS_RE = re.compile(
    r'[\\/:*?"<>|\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]+'
)
_WHITESPACE_RE = re.compile(r"\s+")
_PLACEHOLDER_RE = re.compile(r"\{([a-z]+)\}")
_EXECUTABLE_SUFFIX_RE = re.compile(
    r"\.(?:exe|appimage|bin|sh)$", re.IGNORECASE
)
_GENERIC_APP_ID_RE = re.compile(
    r"^(?:steam_app_\d*|steam|wine\d*|wine-preloader|proton(?:[-_].*)?|"
    r"gamescope|game|application|unknown)$",
    re.IGNORECASE,
)


def is_self_window(window: Optional[WindowInfo]) -> bool:
    return bool(
        window is not None
        and window.app_id.strip().casefold() in SELF_APP_IDS
    )


def sanitize_component(text: object, limit: int = 120) -> str:
    """Turn arbitrary window/app text into a safe single filename component."""
    cleaned = _UNSAFE_CHARS_RE.sub(" ", str(text or ""))
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" .")
    cleaned = cleaned[:limit].rstrip(" .")
    return cleaned


def render_clip_name(
    template: str,
    *,
    app: str = "",
    title: str = "",
    profile: str = "",
    extension: str = ".mp4",
    now: Optional[_dt.datetime] = None,
) -> str:
    """Render a validated filename template into a safe basename + suffix."""
    cleaned_template = config.validate_clip_name_template(template)
    if not cleaned_template:
        raise ValueError("Clip filename template is empty")
    moment = now or _dt.datetime.now()
    values = {
        "app": sanitize_component(app, 48),
        "title": sanitize_component(title, 64),
        "profile": sanitize_component(profile, 48),
        "date": moment.strftime("%Y-%m-%d"),
        "time": moment.strftime("%H%M%S"),
    }
    # If the template asks only for an empty field, keep a readable fallback.
    rendered = _PLACEHOLDER_RE.sub(
        lambda match: values.get(match.group(1), "") or "clip",
        cleaned_template,
    )
    base = sanitize_component(rendered, 120) or "clip"
    suffix = extension if extension.startswith(".") else f".{extension}"
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", suffix):
        suffix = ".mp4"
    if base.casefold().endswith(suffix.casefold()):
        base = base[: -len(suffix)].rstrip(" .") or "clip"
    return f"{base}{suffix}"


def profile_key(profile: Optional[dict[str, Any]]) -> str:
    """Capture-relevant identity for a profile (None = global/default).

    Name/category/matcher changes do not restart capture unless they change
    effective capture overrides.
    """
    if not profile:
        return ""
    payload = {
        key: profile.get(key)
        for key in config.APP_PROFILE_OVERRIDE_KEYS
        if profile.get(key) is not None
    }
    if not payload:
        return ""
    try:
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return str(payload)


def find_profile(
    window: Optional[WindowInfo],
    profiles: Any,
    *,
    enabled: bool = True,
) -> Optional[dict[str, Any]]:
    """Return the first profile matching *window*, or None."""
    if not enabled or window is None or not isinstance(profiles, list):
        return None
    app_id = window.app_id.strip().casefold()
    title = window.title.strip().casefold()
    for raw in profiles:
        if not isinstance(raw, dict):
            continue
        app_pattern = str(raw.get("match_app_id") or "").strip().casefold()
        title_pattern = str(raw.get("match_title") or "").strip().casefold()
        if not app_pattern and not title_pattern:
            continue
        if app_pattern and not fnmatch.fnmatchcase(app_id, app_pattern):
            continue
        if title_pattern and title_pattern not in title:
            continue
        return raw
    return None


def effective_config(
    base_cfg: dict[str, Any], profile: Optional[dict[str, Any]]
) -> dict[str, Any]:
    """Merge *profile* overrides onto *base_cfg* and normalize the result."""
    merged = dict(base_cfg)
    if profile:
        for key in config.APP_PROFILE_OVERRIDE_KEYS:
            if profile.get(key) is not None:
                merged[key] = profile[key]
        return config.normalize_config(merged)
    return merged


def suggested_category_name(window: Optional[WindowInfo]) -> str:
    """Choose a friendly auto-category name for a focused window.

    Native app IDs are kept as-is (e.g. Minecraft, org.mozilla.firefox).
    Windows executables and generic Wine/Steam/Proton launcher IDs use the
    window title when available, so ``Valorant.exe``/``steam_app_...`` become
    the actual game name (e.g. ``Valorant``, ``Dota 2``).
    """
    if window is None:
        return ""
    raw_app_id = window.app_id.strip()
    app_id = sanitize_component(raw_app_id, categories.MAX_CATEGORY_NAME)
    title = sanitize_component(window.title, categories.MAX_CATEGORY_NAME)
    is_executable = bool(_EXECUTABLE_SUFFIX_RE.search(app_id))
    app_base = _EXECUTABLE_SUFFIX_RE.sub("", app_id).strip(" .")
    is_generic_launcher = bool(
        _GENERIC_APP_ID_RE.match(app_base)
        or _GENERIC_APP_ID_RE.match(app_id)
    )
    if (is_executable or is_generic_launcher) and title:
        candidate = title
    else:
        candidate = app_base or title
    if not candidate:
        return ""
    try:
        return categories.validate_category_name(candidate)
    except ValueError:
        return ""


def _category_for(
    window: Optional[WindowInfo],
    profile: Optional[dict[str, Any]],
) -> str:
    if isinstance(profile, dict):
        configured = str(profile.get("category") or "").strip()
        if configured:
            try:
                return categories.validate_category_name(configured)
            except ValueError:
                pass
    return suggested_category_name(window)


def organize_saved_clip(
    clip_path: Path | str,
    *,
    window: Optional[WindowInfo],
    profile: Optional[dict[str, Any]],
    cfg: dict[str, Any],
    now: Optional[_dt.datetime] = None,
    clips_dir: Optional[Path] = None,
) -> Path:
    """Rename/move a freshly saved clip according to the app settings.

    Never overwrites an existing clip and never touches paths outside the
    clips folder; on any unexpected filesystem problem the original path is
    returned unchanged.
    """
    source = Path(clip_path)
    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    try:
        if source.is_symlink() or not source.is_file():
            return source
        resolved_source = source.resolve()
        resolved_root = root.resolve()
        if not resolved_source.is_relative_to(resolved_root):
            return source
    except OSError:
        return source

    dest_dir = root
    if cfg.get("auto_categorize"):
        category = _category_for(window, profile)
        if category:
            try:
                target_dir = categories.category_dir(category, root)
                if not target_dir.exists():
                    try:
                        categories.create_category(category, root)
                    except FileExistsError:
                        pass
                if target_dir.is_dir() and not target_dir.is_symlink():
                    dest_dir = target_dir
            except (OSError, ValueError):
                dest_dir = root

    filename = source.name
    template = str(cfg.get("clip_name_template") or "")
    if template:
        try:
            filename = render_clip_name(
                template,
                app=window.app_id if window is not None else "",
                title=window.title if window is not None else "",
                profile=str(profile.get("name") or "")
                if isinstance(profile, dict)
                else "",
                extension=source.suffix or ".mp4",
                now=now,
            )
        except ValueError:
            filename = source.name
    if not filename or filename != Path(filename).name:
        filename = source.name

    try:
        if (
            dest_dir.resolve() == source.parent.resolve()
            and filename == source.name
        ):
            return source
    except OSError:
        if dest_dir == source.parent and filename == source.name:
            return source

    try:
        if dest_dir != root:
            resolved_dest = dest_dir.resolve()
            if (
                dest_dir.is_symlink()
                or not dest_dir.is_dir()
                or not resolved_dest.is_relative_to(resolved_root)
            ):
                dest_dir = root
        return safe_fs.move_no_replace(source, dest_dir, filename)
    except OSError:
        if dest_dir != root:
            try:
                return safe_fs.move_no_replace(source, root, filename)
            except (OSError, ValueError):
                return source
        return source


def profile_summary(profile: dict[str, Any]) -> str:
    """Short human-readable summary for the Settings profile list."""
    parts: list[str] = []
    app_match = str(profile.get("match_app_id") or "").strip()
    title_match = str(profile.get("match_title") or "").strip()
    if app_match:
        parts.append(f"app {app_match}")
    if title_match:
        parts.append(f'title ~ "{title_match}"')
    category = str(profile.get("category") or "").strip()
    if category:
        parts.append(f"category {category}")
    if profile.get("fps") is not None:
        parts.append(f"{profile['fps']} fps")
    if profile.get("buffer_seconds") is not None:
        parts.append(f"{profile['buffer_seconds']}s buffer")
    if profile.get("bitrate_kbps") is not None:
        parts.append(f"{profile['bitrate_kbps']} kbps")
    encoder = profile.get("encoder")
    codec = profile.get("codec")
    if encoder and codec:
        parts.append(f"{encoder}/{codec}")
    if profile.get("audio_output") is not None:
        parts.append("desktop audio " + ("on" if profile["audio_output"] else "off"))
    if profile.get("audio_mic") is not None:
        parts.append("mic " + ("on" if profile["audio_mic"] else "off"))
    if profile.get("audio_output_device"):
        parts.append(f"out {profile['audio_output_device']}")
    if profile.get("audio_input_device"):
        parts.append(f"mic {profile['audio_input_device']}")
    return " · ".join(parts) or "Matches the app/game without overrides"
