"""Per-app profiles and clip filename templates for the Windows build.

This module is pure Python (no Qt/Windows-only imports) so matching, naming,
and config resolution can be unit-tested on any platform. Profiles match the
focused process basename wildcard and/or window-title substring and can
override Windows capture settings plus category and template context.
"""
from __future__ import annotations

import datetime as _dt
import fnmatch
import json
import re
from pathlib import Path
from typing import Any, Optional

from . import auto_category, config, library, paths

_UNSAFE_CHARS_RE = re.compile(
    r'[\\/:*?"<>|\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]+'
)
_WHITESPACE_RE = re.compile(r"\s+")
_PLACEHOLDER_RE = re.compile(r"\{([a-z]+)\}")
_RESERVED_WINDOWS_NAMES = {
    "CON",
    "PRN",
    "AUX",
    "NUL",
    *(f"COM{i}" for i in range(1, 10)),
    *(f"LPT{i}" for i in range(1, 10)),
}


def sanitize_component(text: object, limit: int = 120) -> str:
    """Turn arbitrary app/title text into a safe single filename component."""
    cleaned = _UNSAFE_CHARS_RE.sub(" ", str(text or ""))
    cleaned = _WHITESPACE_RE.sub(" ", cleaned).strip(" .")
    cleaned = cleaned[:limit].rstrip(" .")
    return cleaned


def _basename(value: object) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    return raw.replace("\\", "/").rsplit("/", 1)[-1].strip()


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
        "app": sanitize_component(_basename(app), 48),
        "title": sanitize_component(title, 64),
        "profile": sanitize_component(profile, 48),
        "date": moment.strftime("%Y-%m-%d"),
        "time": moment.strftime("%H%M%S"),
    }
    rendered = _PLACEHOLDER_RE.sub(
        lambda match: values.get(match.group(1), "") or "clip",
        cleaned_template,
    )
    base = sanitize_component(rendered, 120) or "clip"
    if base.split(".", 1)[0].strip().upper() in _RESERVED_WINDOWS_NAMES:
        base = (base + " clip")[:120].rstrip(" .")
    suffix = extension if extension.startswith(".") else f".{extension}"
    if not re.fullmatch(r"\.[A-Za-z0-9]{1,10}", suffix):
        suffix = ".mp4"
    if base.casefold().endswith(suffix.casefold()):
        base = base[: -len(suffix)].rstrip(" .") or "clip"
    return f"{base}{suffix}"


def find_profile(
    process_name: object,
    title: object,
    profiles: Any,
    *,
    enabled: bool = True,
) -> Optional[dict[str, Any]]:
    """Return the first matching profile, preserving list priority."""
    if not enabled or not isinstance(profiles, list):
        return None
    process_cf = _basename(process_name).casefold()
    title_cf = str(title or "").strip().casefold()
    for raw in profiles:
        if not isinstance(raw, dict):
            continue
        process_pattern = _basename(raw.get("match_process")).casefold()
        title_pattern = str(raw.get("match_title") or "").strip().casefold()
        if not process_pattern and not title_pattern:
            continue
        if process_pattern and not fnmatch.fnmatchcase(
            process_cf, process_pattern
        ):
            continue
        if title_pattern and title_pattern not in title_cf:
            continue
        return raw
    return None


def effective_config(
    base_cfg: dict[str, Any], profile: Optional[dict[str, Any]]
) -> dict[str, Any]:
    """Overlay capture overrides from *profile* and normalize the result."""
    merged = dict(base_cfg)
    if isinstance(profile, dict):
        for key in config.APP_PROFILE_CAPTURE_KEYS:
            if profile.get(key) is not None:
                merged[key] = profile[key]
    return config.normalize_config(merged)


def profile_capture_key(profile: Optional[dict[str, Any]]) -> str:
    """Capture-relevant identity for a profile (metadata-only profiles -> "")."""
    if not isinstance(profile, dict) or not profile:
        return ""
    payload = {
        key: profile.get(key)
        for key in config.APP_PROFILE_CAPTURE_KEYS
        if profile.get(key) is not None
    }
    if not payload:
        return ""
    try:
        return json.dumps(payload, sort_keys=True, separators=(",", ":"))
    except (TypeError, ValueError):
        return str(payload)


def resolve_category_name(
    process_name: object,
    title: object,
    profile: Optional[dict[str, Any]],
) -> str:
    return _profile_category(process_name, title, profile)


def _profile_category(
    process_name: object,
    title: object,
    profile: Optional[dict[str, Any]],
) -> str:
    if isinstance(profile, dict):
        configured = str(profile.get("category") or "").strip()
        if configured:
            cleaned = config._validate_profile_category(configured)
            if cleaned:
                return cleaned
    return auto_category.category_name_for_process(process_name, title)


def organize_saved_clip(
    clip_path: Path | str,
    *,
    process_name: object = "",
    title: object = "",
    profile: Optional[dict[str, Any]] = None,
    cfg: Optional[dict[str, Any]] = None,
    now: Optional[_dt.datetime] = None,
    clips_dir: Optional[Path | str] = None,
) -> Path:
    """Rename/move a freshly saved clip according to category + template rules.

    Never overwrites an existing clip and never touches paths outside the
    clips folder; on any filesystem problem the original path is returned.
    """
    source = Path(clip_path)
    root = Path(clips_dir) if clips_dir is not None else paths.default_clips_dir()
    active_cfg = cfg if isinstance(cfg, dict) else config.normalize_config({})
    try:
        if source.is_symlink() or not source.is_file():
            return source
        resolved_source = source.resolve()
        resolved_root = root.resolve()
        relative = resolved_source.relative_to(resolved_root)
        if not relative.parts:
            return source
    except (OSError, ValueError):
        return source

    dest_dir = root
    if bool(active_cfg.get("auto_categorize", True)):
        category = _profile_category(process_name, title, profile)
        if category:
            try:
                root.mkdir(parents=True, exist_ok=True)
                target_dir = root / category
                if target_dir.is_symlink():
                    target_dir = None
                elif not target_dir.is_dir():
                    try:
                        library.create_category(category, root)
                    except FileExistsError:
                        pass
                if (
                    target_dir is not None
                    and target_dir.is_dir()
                    and not target_dir.is_symlink()
                ):
                    try:
                        target_dir.resolve().relative_to(resolved_root)
                    except (OSError, ValueError):
                        target_dir = None
                if target_dir is not None and target_dir.is_dir():
                    dest_dir = target_dir
            except (OSError, ValueError):
                dest_dir = root

    filename = source.name
    template = str(active_cfg.get("clip_name_template") or "")
    if template:
        try:
            proposed = render_clip_name(
                template,
                app=str(process_name or ""),
                title=str(title or ""),
                profile=str(profile.get("name") or "")
                if isinstance(profile, dict)
                else "",
                extension=source.suffix or ".mp4",
                now=now,
            )
            proposed = library.normalize_clip_filename(proposed, source.name)
            if proposed and proposed == Path(proposed).name:
                filename = proposed
        except ValueError:
            filename = source.name
    if not filename or filename != Path(filename).name:
        filename = source.name

    try:
        same_folder = dest_dir.resolve() == source.parent.resolve()
    except OSError:
        same_folder = dest_dir == source.parent
    if same_folder and filename == source.name:
        return source

    try:
        return library.safe_move_no_replace(source, dest_dir, filename)
    except (OSError, ValueError):
        if dest_dir != root:
            try:
                return library.safe_move_no_replace(source, root, filename)
            except (OSError, ValueError):
                return source
        return source


def profile_summary(profile: dict[str, Any]) -> str:
    """Short human-readable summary for the Settings profile list."""
    parts: list[str] = []
    process_match = str(profile.get("match_process") or "").strip()
    title_match = str(profile.get("match_title") or "").strip()
    if process_match:
        parts.append(f"process {process_match}")
    if title_match:
        parts.append(f'title ~ "{title_match}"')
    category = str(profile.get("category") or "").strip()
    if category:
        parts.append(f"category {category}")
    if profile.get("buffer_seconds") is not None:
        parts.append(f"{profile['buffer_seconds']}s buffer")
    if profile.get("capture_fps") is not None:
        parts.append(f"{profile['capture_fps']} fps")
    if profile.get("capture_bitrate_kbps") is not None:
        parts.append(f"{profile['capture_bitrate_kbps']} kbps")
    if profile.get("capture_audio_device"):
        parts.append(f"desktop audio {profile['capture_audio_device']}")
    if profile.get("capture_mic_device"):
        parts.append(f"mic {profile['capture_mic_device']}")
    if profile.get("capture_quality"):
        parts.append(f"quality {profile['capture_quality']}")
    if profile.get("capture_rate_mode"):
        parts.append(f"rate {profile['capture_rate_mode']}")
    if profile.get("record_cursor") is not None:
        parts.append("cursor " + ("on" if profile["record_cursor"] else "off"))
    if profile.get("audio_output") is not None:
        parts.append("desktop audio " + ("on" if profile["audio_output"] else "off"))
    if profile.get("audio_mic") is not None:
        parts.append("mic " + ("on" if profile["audio_mic"] else "off"))
    return " · ".join(parts) or "Matches the app/game without overrides"
