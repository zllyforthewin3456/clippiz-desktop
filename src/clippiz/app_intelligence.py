"""Per-app intelligence: match focused niri windows and organize clips.

This module is deliberately free of GTK/daemon dependencies so the matching,
naming and profile logic can be unit-tested in isolation.
"""

from __future__ import annotations

import datetime as _dt
import errno
import fnmatch
import json
import os
import re
from pathlib import Path
from typing import Any, Optional

from . import categories, config, paths
from .window_capture import WindowInfo

# Windows belonging to Clippiz itself should not change the active profile or
# become the category/name of a clip when the user opens Clippiz to save or
# adjust settings.
SELF_APP_IDS = frozenset({"app.clippiz.clippiz", "clippiz"})

_UNSAFE_CHARS_RE = re.compile(
    r'[\\/:*?"<>|\x00-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]+'
)
_WHITESPACE_RE = re.compile(r"\s+")
_PLACEHOLDER_RE = re.compile(r"\{([a-z]+)\}")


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
    raw = ""
    if window is not None:
        raw = window.app_id or window.title
    if not raw:
        return ""
    cleaned = sanitize_component(raw, categories.MAX_CATEGORY_NAME)
    if not cleaned:
        return ""
    try:
        return categories.validate_category_name(cleaned)
    except ValueError:
        return ""


def _copy_exclusive(
    src_fd: int,
    src_name: str,
    dst_fd: int,
    candidate_name: str,
) -> bool:
    """Copy one file into a new destination with O_EXCL; False on collision."""
    try:
        src_file = os.open(
            src_name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=src_fd
        )
    except OSError:
        return False
    try:
        try:
            dst_file = os.open(
                candidate_name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o644,
                dir_fd=dst_fd,
            )
        except FileExistsError:
            return False
        try:
            while True:
                chunk = os.read(src_file, 1024 * 1024)
                if not chunk:
                    break
                view = memoryview(chunk)
                while view:
                    written = os.write(dst_file, view)
                    if written <= 0:
                        raise OSError("short write while moving clip")
                    view = view[written:]
            os.fsync(dst_file)
        except OSError:
            try:
                os.close(dst_file)
            except OSError:
                pass
            try:
                os.unlink(candidate_name, dir_fd=dst_fd)
            except OSError:
                pass
            raise
        else:
            os.close(dst_file)
        return True
    finally:
        try:
            os.close(src_file)
        except OSError:
            pass


def _move_no_replace(source: Path, dest_dir: Path, filename: str) -> Path:
    """Move *source* into *dest_dir* without overwriting existing entries.

    Uses hard-link + unlink on the same filesystem (atomic no-replace), with
    an O_EXCL copy fallback for filesystems that reject hard links. Directory
    descriptors opened with O_NOFOLLOW prevent symlinked category folders
    from redirecting the move outside ``clips/``.
    """
    src_fd = os.open(source.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        dst_fd = os.open(
            dest_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        )
        try:
            stem = Path(filename).stem or "clip"
            suffix = Path(filename).suffix
            number = 1
            while True:
                candidate_name = (
                    filename if number == 1 else f"{stem} ({number}){suffix}"
                )
                try:
                    os.link(
                        source.name,
                        candidate_name,
                        src_dir_fd=src_fd,
                        dst_dir_fd=dst_fd,
                        follow_symlinks=False,
                    )
                except FileExistsError:
                    number += 1
                    continue
                except OSError as exc:
                    if exc.errno not in (
                        errno.EXDEV,
                        errno.EPERM,
                        errno.EOPNOTSUPP,
                        errno.EMLINK,
                        errno.ENOSYS,
                    ):
                        raise
                    if not _copy_exclusive(
                        src_fd, source.name, dst_fd, candidate_name
                    ):
                        number += 1
                        continue
                os.unlink(source.name, dir_fd=src_fd)
                return dest_dir / candidate_name
        finally:
            os.close(dst_fd)
    finally:
        os.close(src_fd)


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
        return _move_no_replace(source, dest_dir, filename)
    except OSError:
        if dest_dir != root:
            try:
                return _move_no_replace(source, root, filename)
            except OSError:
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
