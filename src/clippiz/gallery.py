"""Clip gallery window for Clippiz (GTK4 + libadwaita).

The gallery shows saved clips from ``<project>/clips`` as thumbnail cards,
talks to the capture daemon for status/saving, and opens clips in the built-in
:mod:`clippiz.player` window (with external player fallback if FFmpeg is
unavailable).
"""

from __future__ import annotations

import datetime
import hashlib
import json
import logging
import math
import os
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Any, Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from . import __version__, categories, client, config, desktop, favorites, maintenance, merge, niri, paths, player_state, safe_fs, share, theme, trash, trim  # noqa: E402
from .clip_meta import DURATION_CACHE_MAX, DURATION_CACHE_NAME, load_duration_cache, save_duration_cache, thumbnail_cache_name  # noqa: E402
from .media import generate_thumbnail, probe_clip_info, probe_duration  # noqa: E402
from .clip_names import CLIP_EXTENSIONS, normalize_clip_filename  # noqa: E402

log = logging.getLogger("clippiz.gallery")

# Fixed app id gives single-instance behaviour in normal use. Tests can set
# CLIPPIZ_NON_UNIQUE=1 (or CLIPPIZ_APP_ID) so parallel runs on the
# same session bus don't forward activation to each other.
APP_ID = os.environ.get("CLIPPIZ_APP_ID") or "app.clippiz.Clippiz"
NON_UNIQUE = bool(os.environ.get("CLIPPIZ_NON_UNIQUE"))
NO_AUTOSTART = bool(os.environ.get("CLIPPIZ_NO_AUTOSTART"))
START_MINIMIZED = bool(os.environ.get("CLIPPIZ_START_MINIMIZED"))
ALL_CATEGORY = "__all__"
FAVORITES_CATEGORY = "__favorites__"
RECENT_CATEGORY = "__recent__"
RECENT_DAYS = 7
SORT_OPTIONS = [
    ("newest", "Newest first"),
    ("oldest", "Oldest first"),
    ("name_asc", "Name A–Z"),
    ("name_desc", "Name Z–A"),
    ("largest", "Largest first"),
    ("smallest", "Smallest first"),
    ("longest", "Longest first"),
    ("shortest", "Shortest first"),
]

def filter_sort_clips(
    clips: list[Clip],
    query: str = "",
    sort_mode: str = "newest",
    durations: Optional[dict[Any, Any]] = None,
) -> list[Clip]:
    """Filter *clips* by name/category text and sort by the chosen mode.

    ``durations`` may map either ``clip.cache_key()`` tuples or clip path
    strings to seconds; clips without a known duration sort after known ones
    for the duration-based modes.
    """
    needle = (query or "").strip().casefold()
    result = [
        clip
        for clip in clips
        if not needle
        or needle in clip.name.casefold()
        or needle in clip.category.casefold()
    ]

    def duration_of(clip: Clip) -> Optional[float]:
        if not durations:
            return None
        raw = durations.get(clip.cache_key())
        if raw is None:
            raw = durations.get(str(clip.path))
        try:
            value = float(raw)
        except (TypeError, ValueError, OverflowError):
            return None
        if not math.isfinite(value) or value <= 0:
            return None
        return value

    if sort_mode == "oldest":
        result.sort(key=lambda c: (c.mtime, c.name.casefold()))
    elif sort_mode == "name_asc":
        result.sort(key=lambda c: (c.name.casefold(), c.mtime))
    elif sort_mode == "name_desc":
        result.sort(key=lambda c: (c.name.casefold(), c.mtime), reverse=True)
    elif sort_mode == "largest":
        result.sort(key=lambda c: (c.size, c.mtime, c.name.casefold()), reverse=True)
    elif sort_mode == "smallest":
        result.sort(key=lambda c: (c.size, -c.mtime, c.name.casefold()))
    elif sort_mode in ("longest", "shortest"):
        def duration_key(clip: Clip) -> tuple:
            seconds = duration_of(clip)
            if seconds is None:
                return (1, 0.0, -clip.mtime, clip.name.casefold())
            ordered = -seconds if sort_mode == "longest" else seconds
            return (0, ordered, -clip.mtime, clip.name.casefold())

        result.sort(key=duration_key)
    else:
        result.sort(key=lambda c: (c.mtime, c.name.casefold()), reverse=True)
    return result


# ----------------------------------------------------------------- helpers
def _log_gui(message: str) -> None:
    """Append a line to logs/gui.log; never raise."""
    try:
        paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
        stamp = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with open(paths.GUI_LOG, "a", encoding="utf-8", errors="replace") as fh:
            fh.write(f"{stamp} {message}\n")
    except OSError:
        pass


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None:
        return ""
    try:
        total = int(round(float(seconds)))
    except (TypeError, ValueError):
        return ""
    if total < 0:
        total = 0
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_size(num: int) -> str:
    value = float(max(0, int(num)))
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            if unit == "B":
                return f"{int(value)} {unit}"
            return f"{value:.1f} {unit}"
        value /= 1024
    return f"{num} B"


def format_frame_rate_short(fps: Any) -> str:
    """Compact fps label for cards: 60 instead of 60.0, 59.94 when needed."""
    try:
        value = float(fps)
    except (TypeError, ValueError, OverflowError):
        return ""
    if not math.isfinite(value) or value <= 0:
        return ""
    rounded = round(value)
    if abs(value - rounded) < 0.05:
        return str(int(rounded))
    text = f"{value:.2f}".rstrip("0").rstrip(".")
    return text


def format_video_badge(info: Optional[dict[str, Any]]) -> str:
    """Return a compact ``1920×1080 · 60fps`` metadata pill label."""
    if not isinstance(info, dict):
        return ""
    try:
        width = int(info.get("width") or 0)
        height = int(info.get("height") or 0)
    except (TypeError, ValueError):
        width = height = 0
    parts: list[str] = []
    if width > 0 and height > 0:
        parts.append(f"{width}×{height}")
    fps = format_frame_rate_short(info.get("fps"))
    if fps:
        parts.append(f"{fps}fps")
    return " · ".join(parts)

def format_when(mtime: float) -> str:
    try:
        dt = datetime.datetime.fromtimestamp(mtime)
    except (OverflowError, OSError, ValueError):
        return ""
    now = datetime.datetime.now()
    if dt.date() == now.date():
        return f"Today {dt.strftime('%H:%M')}"
    if dt.year == now.year:
        return dt.strftime("%b %d, %H:%M")
    return dt.strftime("%Y-%m-%d %H:%M")


def format_uptime(seconds: Any) -> str:
    try:
        total = int(float(seconds or 0))
    except (TypeError, ValueError):
        total = 0
    total = max(0, total)
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def paths_from_uri_list(payload: str) -> list[Path]:
    """Parse local file:// URIs from a drag-and-drop text/uri-list payload."""
    if not isinstance(payload, str) or "\x00" in payload or len(payload) > 200000:
        return []
    paths: list[Path] = []
    seen: set[str] = set()
    for raw in payload.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parsed = urllib.parse.urlparse(line)
        if parsed.scheme != "file" or parsed.netloc not in ("", "localhost"):
            continue
        decoded = urllib.parse.unquote(parsed.path)
        if not decoded:
            continue
        path = Path(decoded)
        key = str(path)
        if key not in seen:
            seen.add(key)
            paths.append(path)
    return paths


def format_clip_paths(paths: list[Path | str]) -> str:
    """Return newline-separated absolute paths for clipboard copying."""
    cleaned: list[str] = []
    for raw in paths:
        text = str(raw).strip()
        if text and text not in cleaned:
            cleaned.append(text)
    return "\n".join(cleaned)


class Clip:
    """One saved clip on disk."""

    __slots__ = ("path", "name", "mtime", "mtime_ns", "size", "category")

    def __init__(self, path: Path, st: os.stat_result, category: str = ""):
        self.path = path
        self.name = path.name
        self.mtime = st.st_mtime
        self.mtime_ns = st.st_mtime_ns
        self.size = st.st_size
        self.category = category

    def cache_key(self) -> tuple[str, int, int]:
        return (str(self.path), self.mtime_ns, self.size)


def scan_clips(clips_dir: Optional[Path] = None) -> list[Clip]:
    """Return clips in *clips_dir* and its category subfolders, newest first."""
    directory = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    try:
        entries = list(directory.iterdir())
    except OSError:
        return []
    clips: list[Clip] = []

    def add(path: Path, category: str) -> None:
        if path.suffix.lower() not in CLIP_EXTENSIONS:
            return
        try:
            if path.is_symlink() or not path.is_file():
                return
            st = path.stat()
        except OSError:
            return
        if st.st_size <= 0:
            # Probably still being written; wait for a non-empty file.
            return
        clips.append(Clip(path, st, category))

    for entry in entries:
        try:
            if entry.is_file():
                add(entry, "")
            elif (
                entry.is_dir()
                and not entry.is_symlink()
                and not entry.name.startswith(".")
            ):
                try:
                    children = list(entry.iterdir())
                except OSError:
                    continue
                for child in children:
                    if child.is_file():
                        add(child, entry.name)
        except OSError:
            continue
    clips.sort(key=lambda c: (c.mtime, c.name), reverse=True)
    return clips


def delete_clip_file(
    clip_path: Path | str, clips_dir: Optional[Path] = None
) -> None:
    """Delete one regular clip inside clips/ or a one-level category folder.

    Refuses symlinks (including symlinked category parents), directories,
    non-video files and paths outside the clips directory. The symlink itself
    is never followed or unlinked.
    """
    root = Path(clips_dir) if clips_dir is not None else paths.CLIPS_DIR
    target = Path(clip_path)
    if not target.is_absolute():
        target = root / target
    if target.is_symlink():
        raise ValueError("Refusing to delete a symlink")
    try:
        resolved_root = root.resolve()
        resolved = target.resolve(strict=True)
    except OSError as exc:
        raise FileNotFoundError(f"Clip not found: {target}") from exc
    if resolved == resolved_root or resolved_root not in resolved.parents:
        raise ValueError("Refusing to delete a file outside the clips folder")
    if resolved.suffix.lower() not in CLIP_EXTENSIONS:
        raise ValueError("Refusing to delete a non-video file")
    if (
        resolved.parent != resolved_root
        and resolved.parent.parent != resolved_root
    ):
        raise ValueError("Refusing to delete outside clip folders")
    try:
        if target.parent.resolve() != resolved_root and target.parent.is_symlink():
            raise ValueError("Refusing to delete through a symlinked folder")
        st = os.lstat(target)
    except OSError as exc:
        raise FileNotFoundError(f"Clip not found: {target}") from exc
    if not stat.S_ISREG(st.st_mode):
        raise FileNotFoundError(f"Clip not found: {target}")
    target.unlink()


def filter_recent_clips(
    clips: list[Clip], days: float = RECENT_DAYS, now: Optional[float] = None
) -> list[Clip]:
    """Return clips modified within the last *days* days."""
    current = time.time() if now is None else float(now)
    try:
        window = max(0.0, float(days)) * 86400.0
    except (TypeError, ValueError, OverflowError):
        window = RECENT_DAYS * 86400.0
    cutoff = current - window
    return [clip for clip in clips if clip.mtime >= cutoff]


def thumbnail_cache_path(clip: Clip) -> Path:
    return paths.THUMB_DIR / thumbnail_cache_name(clip.path, clip.mtime_ns, clip.size)


def prune_thumbnail_cache(
    clips: list[Clip], thumb_dir: Optional[Path] = None
) -> list[Path]:
    """Delete cached JPEG thumbnails that no longer match any current clip.

    Symlinks, hidden in-progress temp files and non-JPEG entries are left
    untouched. Returns the removed thumbnail paths.
    """
    folder = Path(thumb_dir) if thumb_dir is not None else paths.THUMB_DIR
    try:
        if folder.is_symlink() or not folder.is_dir():
            return []
        entries = list(folder.iterdir())
    except OSError:
        return []
    valid = {thumbnail_cache_path(clip).name for clip in clips}
    removed: list[Path] = []
    for entry in entries:
        try:
            if entry.name.startswith("."):
                continue
            if entry.suffix.lower() != ".jpg":
                continue
            if entry.name in valid:
                continue
            if entry.is_symlink() or not entry.is_file():
                continue
            entry.unlink()
            removed.append(entry)
        except OSError:
            continue
    return removed


# ------------------------------------------------------------------- CSS
_CSS = b"""
.gallery-root {
    background-color: transparent;
}
.app-title {
    font-weight: 650;
}
.icon-button {
    border-radius: 4px;
    min-width: 28px;
    min-height: 28px;
    padding: 4px;
}
.save-primary {
    border-radius: 5px;
    padding: 4px 12px;
    font-weight: 650;
}
.status-bar {
    background-color: #10141b;
    background-image: none;
    border: 1px solid #222a35;
    border-radius: 6px;
    padding: 6px 10px;
    box-shadow: none;
    transition: background-color 120ms ease-out, border-color 120ms ease-out;
}
.status-bar.running {
    background-color: #10201b;
    border-color: #2b5843;
}
.status-bar.starting {
    background-color: #201c11;
    border-color: #564722;
}
.status-bar.error {
    background-color: #201416;
    border-color: #592b31;
}
.status-bar.stopped,
.status-bar.offline {
    background-color: #10141b;
    border-color: #222a35;
}
.status-dot {
    font-size: 10px;
    transition: color 120ms ease-out;
}
.status-dot.running { color: #43c98a; }
.status-dot.starting { color: #d8a840; }
.status-dot.error { color: #e36a73; }
.status-dot.stopped { color: #8a94a2; }
.status-dot.offline { color: #68727f; }
.status-message {
    font-weight: 550;
    font-size: 0.86em;
    color: #e4e9f0;
}
.status-bar button {
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 550;
    font-size: 0.80em;
    background-color: #151b24;
    border: 1px solid #2a3442;
    box-shadow: none;
}
.status-bar button:hover {
    background-color: #1c2430;
    border-color: #3a4a5f;
}
.hotkey-hint {
    background-color: #151b24;
    color: #cdd6e2;
    border: 1px solid #2a3442;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 0.72em;
    font-weight: 600;
}
.hotkey-banner {
    background-color: #1b1811;
    background-image: none;
    border: 1px solid #463a20;
    border-radius: 6px;
    padding: 8px 12px;
    box-shadow: none;
}
.hotkey-banner image {
    color: #d8a840;
}
.hotkey-banner-title {
    font-weight: 650;
    font-size: 0.88em;
}
.hotkey-banner-detail {
    color: #a39a86;
    font-size: 0.78em;
}
.hotkey-banner button {
    border-radius: 5px;
    font-weight: 550;
    padding: 4px 8px;
}
.library-heading {
    padding: 12px 16px 8px;
}
.library-title {
    font-size: 1.16em;
    font-weight: 700;
    color: #f1f5fa;
    letter-spacing: -0.2px;
}
.library-subtitle {
    color: #748090;
    font-size: 0.70em;
    font-family: monospace;
}
.library-count {
    background-color: #10141b;
    background-image: none;
    border: 1px solid #222a35;
    border-radius: 4px;
    padding: 3px 8px;
    font-weight: 600;
    font-size: 0.72em;
    color: #cbd4e0;
    box-shadow: none;
}
.heading-action {
    border-radius: 5px;
    padding: 4px 8px;
    font-weight: 550;
    font-size: 0.80em;
    color: #c7d0dc;
}
.category-sections {
    background-color: transparent;
}
.category-section {
    background-color: transparent;
}
.category-section-header {
    padding: 4px 0 2px 0;
}
.category-section-title {
    color: #dfe5ed;
    border-radius: 4px;
    padding: 0;
    font-weight: 650;
    font-size: 0.78em;
}
.category-section-count {
    color: #748090;
    font-size: 0.70em;
    font-weight: 550;
}
.category-section-drop .category-section-title {
    color: #77a9dc;
}
.filter-bar {
    background-color: #10141b;
    border: 1px solid #222a35;
    border-radius: 6px;
    padding: 8px;
    box-shadow: none;
}
.filter-bar searchentry,
.filter-bar .search-entry {
    background-color: #0b0e13;
    border: 1px solid #252e3a;
    border-radius: 4px;
    min-height: 28px;
    transition: background-color 120ms ease-out, border-color 120ms ease-out;
}
.filter-bar searchentry:focus-within,
.filter-bar .search-entry:focus-within {
    border-color: #5a93cc;
}
.filter-label {
    color: #748090;
    font-size: 0.68em;
    font-weight: 650;
    margin-left: 4px;
}
.filter-bar dropdown > button {
    border-radius: 4px;
    background-color: #151b24;
    border: 1px solid #2a3442;
    padding: 4px 8px;
    font-size: 0.80em;
}
flowboxchild.clip-flow-child {
    padding: 0;
    margin: 0;
    background: transparent;
}
.clip-card {
    border-radius: 8px;
    background-color: #151b24;
    background-image: none;
    border: 1px solid #252e3a;
    box-shadow: none;
    transition: background-color 120ms ease-out, border-color 120ms ease-out, opacity 120ms ease-out;
}
.clip-card:hover {
    background-color: #1a222d;
    border-color: #3a4d65;
}
.clip-card-selected {
    border-color: #6d9fd3;
    background-color: #172536;
}
.clip-card-selected .clip-name {
    color: #f5f8fc;
}
.clip-select-check {
    background-color: rgba(8, 11, 16, 0.84);
    border: 1px solid #364354;
    border-radius: 4px;
    padding: 2px;
    transition: background-color 120ms ease-out, border-color 120ms ease-out;
}
.clip-select-check:hover {
    background-color: #1a2431;
    border-color: #4a5d74;
}
.clip-select-check check {
    min-width: 14px;
    min-height: 14px;
    border-radius: 3px;
}
.clip-thumb-frame {
    background-color: transparent;
    border-radius: 7px 7px 0 0;
}
.clip-thumb-button {
    padding: 0;
    border-radius: 7px 7px 0 0;
    min-height: 126px;
    background-color: #0b0e13;
    border: none;
    transition: opacity 120ms ease-out;
}
.thumb-placeholder {
    background-color: #10161f;
    background-image: none;
    border-radius: 7px 7px 0 0;
    min-height: 126px;
}
.thumb-placeholder image {
    color: #566579;
    opacity: 0.75;
}
.thumb-scrim {
    background-image: linear-gradient(to top, rgba(5, 8, 12, 0.88) 0%, rgba(5, 8, 12, 0.48) 26%, rgba(5, 8, 12, 0.0) 58%);
    border-radius: 7px 7px 0 0;
    min-height: 126px;
}
.clip-badge {
    background-color: rgba(7, 10, 15, 0.86);
    border: 1px solid rgba(255, 255, 255, 0.16);
    color: #eef2f7;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 0.66em;
    font-weight: 650;
}
.clip-category-badge {
    background-color: rgba(7, 10, 15, 0.86);
    color: #e2e8f1;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 0.66em;
    font-weight: 650;
    border: 1px solid #3b4858;
    box-shadow: none;
}
.play-badge {
    background-color: rgba(10, 15, 22, 0.84);
    border: 1px solid #3e4c5f;
    color: #f2f6fb;
    border-radius: 6px;
    padding: 8px;
    opacity: 0;
    transition: opacity 120ms ease-out, background-color 120ms ease-out, border-color 120ms ease-out;
}
.clip-thumb-button:hover .play-badge,
.clip-thumb-button:focus .play-badge {
    opacity: 1;
    background-color: #2f69ad;
    border-color: #5f96cf;
}
.clip-body {
    background-color: transparent;
}
.clip-name {
    font-weight: 600;
    font-size: 0.88em;
    color: #e9eef5;
}
.clip-meta-row {
    min-height: 18px;
}
.clip-tech-pill {
    background-color: #0f141c;
    border: 1px solid #252e3a;
    border-radius: 4px;
    padding: 1px 5px;
    font-size: 0.62em;
    font-weight: 600;
    color: #aeb9c8;
}
.clip-meta {
    color: #748090;
    font-size: 0.66em;
}
.clip-actions {
    background-color: transparent;
    border: none;
    border-top: 1px solid #222a35;
    border-radius: 0;
    padding: 6px 0 0 0;
}
.clip-actions button {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 4px;
    min-width: 18px;
    min-height: 22px;
    padding: 0;
    color: #8f9cad;
    transition: background-color 120ms ease-out, border-color 120ms ease-out, color 120ms ease-out;
}
.clip-actions button:hover {
    background-color: #202a38;
    border-color: #34455b;
    color: #f0f4f9;
}
.clip-actions button.clip-play-btn {
    background-color: #2f69ad;
    background-image: none;
    border: 1px solid #4b84bf;
    color: #ffffff;
    padding: 0 4px;
    font-weight: 650;
    font-size: 0.72em;
    min-width: 30px;
}
.clip-actions button.clip-play-btn:hover {
    background-color: #3a79c0;
    border-color: #6da4dd;
}
.clip-actions button.favorite-star {
    color: #d8b45a;
}
.clip-actions button.favorite-star-off {
    color: #7c8795;
}
.selection-bar {
    background-color: #172333;
    border: 1px solid #35516e;
    border-radius: 6px;
    padding: 6px 10px;
    box-shadow: none;
    transition: background-color 120ms ease-out, border-color 120ms ease-out;
}
.selection-count {
    font-weight: 650;
    color: #e8eef6;
    font-size: 0.84em;
}
.selection-bar button.selection-action {
    border-radius: 4px;
    padding: 3px 8px;
    background-color: #1b2430;
    border: 1px solid #2e3c4f;
    color: #dde5ee;
    font-weight: 550;
    font-size: 0.78em;
}
.selection-bar button.selection-action:hover {
    background-color: #243244;
    border-color: #45617f;
}
.selection-bar button.selection-danger:hover {
    background-color: #3a1d21;
    border-color: #7a353c;
}
.storage-warning {
    color: #d8a840;
    background-color: #1c1810;
    border: 1px solid #4a3b1d;
    border-radius: 6px;
    padding: 6px 10px;
    font-weight: 550;
    font-size: 0.80em;
}
.category-chip {
    background-color: #10141b;
    color: #cbd3de;
    border: 1px solid #222a35;
    border-radius: 4px;
    padding: 4px 10px;
    font-weight: 550;
    font-size: 0.78em;
    box-shadow: none;
    transition: background-color 120ms ease-out, border-color 120ms ease-out, color 120ms ease-out;
}
.category-chip:hover {
    background-color: #18202b;
    border-color: #3a4d65;
    color: #eef2f7;
}
.category-chip-active {
    background-color: #2f69ad;
    background-image: none;
    border-color: #4b84bf;
    color: #ffffff;
    box-shadow: none;
    font-weight: 650;
}
.category-chip-active image {
    color: #ffffff;
}
.category-chip-drop {
    background-color: #1d2f44;
    border-color: #6d9fd3;
}
.stats-strip {
    background-color: #10141b;
    border: 1px solid #222a35;
    border-radius: 8px;
    margin-top: 0;
    box-shadow: none;
}
.stat-card {
    background-color: transparent;
    background-image: none;
    border: none;
    border-radius: 0;
    padding: 8px 12px;
    box-shadow: none;
    transition: background-color 120ms ease-out;
}
.stat-card-divided {
    border-left: 1px solid #222a35;
}
.stat-caption {
    color: #8591a1;
    font-size: 0.64em;
    font-weight: 650;
    letter-spacing: 0.5px;
}
.stat-value {
    color: #eaf0f6;
    font-size: 0.88em;
    font-weight: 650;
}
.stat-detail {
    color: #6f7b8a;
    font-size: 0.68em;
}
.stat-card-action:hover {
    background-color: #18212c;
}
.clip-card-recent {
    border-color: #2f5545;
}
.clip-new-badge {
    background-color: #2e9e5b;
    color: #06130c;
    border-radius: 4px;
    padding: 2px 5px;
    font-size: 0.60em;
    font-weight: 750;
    letter-spacing: 0.4px;
    box-shadow: none;
}
.empty-state,
.loading-state {
    background-color: #10141b;
    border: 1px solid #222a35;
    border-radius: 8px;
    margin: 16px;
    padding: 24px;
}
.empty-state image,
.loading-state image {
    color: #5d8ebd;
    opacity: 0.9;
}
.empty-state .title,
.loading-state .title {
    font-size: 1.08em;
    font-weight: 650;
    color: #e8edf4;
}
.empty-state .description,
.loading-state .description {
    font-size: 0.84em;
    color: #8995a5;
}
.empty-hint {
    color: #748090;
    font-size: 0.70em;
    margin-top: 4px;
}
.loading-state spinner {
    color: #6d9fd3;
}
.dialog-error {
    color: #e79097;
}
.dim {
    color: #7f8b9a;
    opacity: 0.88;
}
"""
_CSS += "".join(
    f"""
.cat-fg-{key} {{ color: {hex_color}; }}
.cat-bg-{key} {{ background-color: rgba(7, 10, 15, 0.88); color: {hex_color}; border-color: {hex_color}; }}
"""
    for key, _label, hex_color in categories.CATEGORY_COLORS
).encode("utf-8")


def _install_css() -> None:
    theme.install_theme()
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    try:
        if hasattr(provider, "load_from_string"):
            provider.load_from_string(_CSS.decode("utf-8"))
        else:
            provider.load_from_data(_CSS, -1)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 3
        )
    except (GLib.Error, TypeError) as exc:
        _log_gui(f"Could not load CSS: {exc}")


def _animations_enabled() -> bool:
    settings = Gtk.Settings.get_default()
    if settings is None:
        return True
    try:
        return bool(settings.get_property("gtk-enable-animations"))
    except (AttributeError, TypeError, GLib.Error):
        return True


def _fade_in(widget: Gtk.Widget, duration_ms: int = 0) -> None:
    """Render thumbnails immediately; Clippiz intentionally has no fades."""
    widget.set_opacity(1.0)


# ------------------------------------------------------------------ card
class _ThumbPicture(Gtk.Picture):
    """Cover picture whose size request is not inflated by thumbnail texture."""

    def __init__(self, width: int = 224, height: int = 126) -> None:
        super().__init__()
        self._measure_w = width
        self._measure_h = height

    def do_measure(self, orientation, for_size):  # noqa: N802 (GTK API)
        if orientation == Gtk.Orientation.HORIZONTAL:
            return (self._measure_w, self._measure_w, -1, -1)
        return (self._measure_h, self._measure_h, -1, -1)


class _ClipCard:
    """Widgets for one clip card in the flow box."""

    def __init__(self, window: "GalleryWindow", clip: Clip):
        self.window = window
        self.clip = clip
        self.duration: Optional[float] = None
        self.picture: Optional[Gtk.Picture] = None
        self.category_badge: Optional[Gtk.Label] = None
        self._base_meta = f"{format_size(clip.size)} · {format_when(clip.mtime)}"
        self._date_text = format_when(clip.mtime)
        self._tech_info: Optional[dict[str, Any]] = None

        self.child = Gtk.FlowBoxChild()
        self.child.add_css_class("clip-flow-child")
        self.child.set_can_focus(False)
        self.child.set_valign(Gtk.Align.START)
        self.child.set_halign(Gtk.Align.START)
        self.child.set_hexpand(False)
        self.child.set_hexpand_set(True)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
        card.add_css_class("clip-card")
        card.set_size_request(224, -1)
        card.set_hexpand(False)
        card.set_hexpand_set(True)
        card.set_halign(Gtk.Align.START)
        self.is_recent = 0 <= (time.time() - clip.mtime) <= 300
        if self.is_recent:
            card.add_css_class("clip-card-recent")
        self.card = card

        # Thumbnail button with overlays (play icon + duration badge).
        self.thumb_overlay = Gtk.Overlay()
        self.thumb_overlay.set_hexpand(True)
        self.thumb_overlay.set_vexpand(True)
        self.thumb_overlay.set_size_request(224, 126)
        self._set_placeholder()

        thumb_btn = Gtk.Button()
        thumb_btn.add_css_class("clip-thumb-button")
        thumb_btn.set_hexpand(True)
        thumb_btn.set_child(self.thumb_overlay)
        thumb_btn.set_tooltip_text(
            f"Play {clip.name} — drag to a category chip to move it"
        )
        thumb_btn.connect("clicked", lambda *_: window._play_clip(clip))
        drag_source = Gtk.DragSource()
        drag_source.set_actions(Gdk.DragAction.MOVE)
        drag_source.connect(
            "prepare",
            lambda _source, _x, _y, c=clip: window._clip_drag_prepare(c),
        )
        thumb_btn.add_controller(drag_source)
        thumb_frame = Gtk.AspectFrame()
        thumb_frame.set_xalign(0.5)
        thumb_frame.set_yalign(0.5)
        thumb_frame.set_ratio(16.0 / 9.0)
        thumb_frame.set_obey_child(False)
        thumb_frame.add_css_class("clip-thumb-frame")
        thumb_frame.set_hexpand(False)
        thumb_frame.set_child(thumb_btn)
        card.append(thumb_frame)

        scrim = Gtk.Box()
        scrim.add_css_class("thumb-scrim")
        scrim.set_halign(Gtk.Align.FILL)
        scrim.set_valign(Gtk.Align.FILL)
        scrim.set_hexpand(True)
        scrim.set_vexpand(True)
        scrim.set_can_target(False)
        self.thumb_overlay.add_overlay(scrim)

        play_box = Gtk.Box()
        play_box.add_css_class("play-badge")
        play_box.set_halign(Gtk.Align.CENTER)
        play_box.set_valign(Gtk.Align.CENTER)
        play_box.set_can_target(False)
        play_icon = Gtk.Image.new_from_icon_name("media-playback-start-symbolic")
        play_icon.set_pixel_size(20)
        play_box.append(play_icon)
        self.thumb_overlay.add_overlay(play_box)

        self.category_color_key = ""
        if clip.category:
            category_badge = Gtk.Label(label=clip.category)
            category_badge.add_css_class("clip-category-badge")
            color_key, _icon_key = categories.category_style(
                window._category_meta, clip.category
            )
            self.category_color_key = color_key
            category_badge.add_css_class(f"cat-bg-{color_key}")
            category_badge.set_halign(Gtk.Align.START)
            category_badge.set_valign(Gtk.Align.END)
            category_badge.set_margin_start(8)
            category_badge.set_margin_bottom(8)
            category_badge.set_can_target(False)
            category_badge.set_tooltip_text(f"Category: {clip.category}")
            self.category_badge = category_badge
            self.thumb_overlay.add_overlay(category_badge)

        self.badge = Gtk.Label(label="")
        self.badge.add_css_class("clip-badge")
        self.badge.set_halign(Gtk.Align.END)
        self.badge.set_valign(Gtk.Align.END)
        self.badge.set_margin_end(8)
        self.badge.set_margin_bottom(8)
        self.badge.set_can_target(False)
        self.badge.set_visible(False)
        self.thumb_overlay.add_overlay(self.badge)

        if self.is_recent:
            recent_badge = Gtk.Label(label="NEW")
            recent_badge.add_css_class("clip-new-badge")
            recent_badge.set_halign(Gtk.Align.START)
            recent_badge.set_valign(Gtk.Align.START)
            recent_badge.set_margin_start(8)
            recent_badge.set_margin_top(8)
            recent_badge.set_can_target(False)
            recent_badge.set_tooltip_text("Saved in the last 5 minutes")
            self.thumb_overlay.add_overlay(recent_badge)

        selected = window._is_clip_selected(clip)
        self.select_check = Gtk.CheckButton()
        self.select_check.add_css_class("clip-select-check")
        self.select_check.set_halign(Gtk.Align.END)
        self.select_check.set_valign(Gtk.Align.START)
        self.select_check.set_margin_end(8)
        self.select_check.set_margin_top(8)
        self.select_check.set_tooltip_text("Select clip for batch move/delete")
        self.select_check.set_active(selected)
        if selected:
            self.card.add_css_class("clip-card-selected")
        self.select_check.connect("toggled", self._on_select_toggled)
        self.thumb_overlay.add_overlay(self.select_check)

        # Info body: title + aligned technical pill and date row.
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        body.add_css_class("clip-body")
        body.set_margin_top(8)
        body.set_margin_bottom(8)
        body.set_margin_start(8)
        body.set_margin_end(8)

        name_label = Gtk.Label(label=clip.name)
        name_label.add_css_class("clip-name")
        name_label.set_xalign(0.0)
        name_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        name_label.set_max_width_chars(18)
        name_label.set_tooltip_text(clip.name)
        body.append(name_label)

        meta_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        meta_row.add_css_class("clip-meta-row")
        self.tech_label = Gtk.Label(label="")
        self.tech_label.add_css_class("clip-tech-pill")
        self.tech_label.add_css_class("mono")
        self.tech_label.set_xalign(0.0)
        self.tech_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.tech_label.set_max_width_chars(16)
        self.tech_label.set_tooltip_text("Resolution and frame rate")
        self.tech_label.set_visible(False)
        meta_row.append(self.tech_label)

        meta_spacer = Gtk.Box()
        meta_spacer.set_hexpand(True)
        meta_row.append(meta_spacer)

        self.meta_label = Gtk.Label(label=self._date_text)
        self.meta_label.add_css_class("clip-meta")
        self.meta_label.set_xalign(1.0)
        self.meta_label.set_ellipsize(Pango.EllipsizeMode.END)
        self.meta_label.set_tooltip_text(self._base_meta)
        meta_row.append(self.meta_label)
        body.append(meta_row)

        actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        actions.add_css_class("clip-actions")
        actions.set_margin_top(4)

        play_btn = Gtk.Button()
        play_btn.add_css_class("flat")
        play_btn.add_css_class("clip-play-btn")
        play_btn.set_tooltip_text("Play clip")
        play_content = Adw.ButtonContent()
        play_content.set_icon_name("media-playback-start-symbolic")
        play_content.set_label("Play")
        play_btn.set_child(play_content)
        play_btn.connect("clicked", lambda *_: window._play_clip(clip))
        actions.append(play_btn)

        trim_btn = Gtk.Button.new_from_icon_name("edit-cut-symbolic")
        trim_btn.add_css_class("flat")
        trim_btn.add_css_class("clip-action-btn")
        trim_btn.set_tooltip_text("Trim clip")
        trim_btn.connect("clicked", lambda *_: window._prompt_trim_clip(clip))
        self.trim_btn = trim_btn
        actions.append(trim_btn)

        move_btn = Gtk.Button.new_from_icon_name("folder-symbolic")
        move_btn.add_css_class("flat")
        move_btn.add_css_class("clip-action-btn")
        move_btn.set_tooltip_text("Move to category")
        move_btn.connect("clicked", lambda *_: window._prompt_move_clip(clip))
        actions.append(move_btn)

        folder_btn = Gtk.Button.new_from_icon_name("folder-open-symbolic")
        folder_btn.add_css_class("flat")
        folder_btn.add_css_class("clip-action-btn")
        folder_btn.set_tooltip_text("Open clips folder")
        folder_btn.connect("clicked", lambda *_: window._open_clips_folder())
        actions.append(folder_btn)

        share_btn = Gtk.Button.new_from_icon_name("document-send-symbolic")
        share_btn.add_css_class("flat")
        share_btn.add_css_class("clip-action-btn")
        share_btn.set_tooltip_text("Share — copy as MP4 to paste")
        share_btn.connect("clicked", lambda *_: window._share_clip(clip))
        self.share_btn = share_btn
        actions.append(share_btn)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        actions.append(spacer)

        is_favorite = window._is_favorite(clip)
        star_btn = Gtk.ToggleButton()
        star_btn.set_label("★" if is_favorite else "☆")
        star_btn.add_css_class("flat")
        star_btn.add_css_class("clip-action-btn")
        star_btn.add_css_class("favorite-star" if is_favorite else "favorite-star-off")
        star_btn.set_tooltip_text(
            "Remove from favorites" if is_favorite else "Add to favorites"
        )
        star_btn.set_active(is_favorite)
        star_btn.connect("toggled", lambda btn, c=clip: window._on_star_toggled(c, btn))
        self.star_btn = star_btn
        actions.append(star_btn)

        delete_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
        delete_btn.add_css_class("flat")
        delete_btn.add_css_class("clip-action-btn")
        delete_btn.set_tooltip_text("Delete clip")
        delete_btn.connect("clicked", lambda *_: window._confirm_delete(clip))
        actions.append(delete_btn)

        body.append(actions)
        card.append(body)

        right_click = Gtk.GestureClick()
        right_click.set_button(3)
        right_click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        right_click.connect(
            "pressed",
            lambda _gesture, _n_press, _x, _y, c=clip, anchor=card: window._show_clip_context_menu(
                c, anchor
            ),
        )
        card.add_controller(right_click)

        self.revealer = Gtk.Revealer()
        self.revealer.set_transition_type(Gtk.RevealerTransitionType.NONE)
        self.revealer.set_transition_duration(220)
        self.revealer.set_reveal_child(False)
        self.revealer.set_hexpand(False)
        self.revealer.set_hexpand_set(True)
        self.revealer.set_halign(Gtk.Align.START)
        self.revealer.set_child(card)
        self.child.set_child(self.revealer)

    def reveal(self) -> None:
        self.revealer.set_reveal_child(True)

    def _on_select_toggled(self, check: Gtk.CheckButton) -> None:
        selected = bool(check.get_active())
        if selected:
            self.card.add_css_class("clip-card-selected")
        else:
            self.card.remove_css_class("clip-card-selected")
        self.window._set_clip_selected(self.clip, selected)

    def set_selected(self, selected: bool) -> None:
        if bool(self.select_check.get_active()) != bool(selected):
            self.select_check.set_active(bool(selected))

    def _set_placeholder(self) -> None:
        placeholder = Gtk.Box()
        placeholder.add_css_class("thumb-placeholder")
        placeholder.set_halign(Gtk.Align.FILL)
        placeholder.set_valign(Gtk.Align.FILL)
        placeholder.set_hexpand(True)
        placeholder.set_vexpand(True)
        icon = Gtk.Image.new_from_icon_name("video-x-generic-symbolic")
        icon.set_pixel_size(52)
        icon.add_css_class("dim")
        icon.set_halign(Gtk.Align.CENTER)
        icon.set_valign(Gtk.Align.CENTER)
        icon.set_hexpand(True)
        icon.set_vexpand(True)
        placeholder.append(icon)
        self.thumb_overlay.set_child(placeholder)

    def set_meta(
        self,
        duration: Optional[float],
        thumb: Optional[Path],
        tech: Optional[dict[str, Any]] = None,
    ) -> None:
        self.duration = duration
        self.meta_label.set_label(self._date_text)
        self.meta_label.set_tooltip_text(self._base_meta)
        if tech is not None:
            self._tech_info = tech
        badge_text = format_video_badge(self._tech_info)
        if badge_text:
            self.tech_label.set_label(badge_text)
            self.tech_label.set_visible(True)
        else:
            self.tech_label.set_visible(False)
        if duration is not None:
            self.badge.set_label(format_duration(duration))
            self.badge.set_visible(True)
            self.card.set_tooltip_text(
                f"{self.clip.name}\n"
                f"Duration {format_duration(duration)} · {self._base_meta}"
            )
        if thumb is not None:
            texture = self.window._texture_for(thumb)
            if texture is None:
                return
            self._texture = texture
            picture = _ThumbPicture()
            picture.set_paintable(texture)
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_can_shrink(True)
            picture.set_hexpand(True)
            picture.set_vexpand(True)
            picture.set_halign(Gtk.Align.FILL)
            picture.set_valign(Gtk.Align.FILL)
            picture.set_size_request(224, 126)
            self.picture = picture
            self.thumb_overlay.set_child(picture)
            _fade_in(picture)


# ----------------------------------------------------------------- window
class GalleryWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application):
        super().__init__(application=app)
        self.set_title(theme.active_app_name())
        self.add_css_class("app-window")
        self.set_default_size(1120, 760)
        self.set_size_request(700, 500)

        try:
            paths.ensure_dirs()
        except OSError:
            pass
        self._cfg = config.load_config()

        self._closed = False
        self._saving = False
        self._retrying = False
        self._stopping = False
        self._status: Optional[dict] = None
        self._status_error: Optional[str] = None
        self._clips: list[Clip] = []
        self._all_clips: list[Clip] = []
        self._categories: list[str] = []
        self._search_text = str(self._cfg.get("gallery_search") or "")[:200]
        sort_mode = str(self._cfg.get("gallery_sort") or "newest")
        self._sort_mode = (
            sort_mode if sort_mode in {mode for mode, _label in SORT_OPTIONS} else "newest"
        )
        self._active_category = str(
            self._cfg.get("gallery_filter") or ALL_CATEGORY
        )
        self._favorites: set[str] = favorites.load_favorites()
        self._category_meta: dict[str, dict[str, str]] = (
            categories.load_category_meta()
        )
        self._state_save_id = 0
        self._context_popover = None
        self._selected_paths: set[str] = set()
        self._sharing_paths: set[str] = set()
        self._trimming_paths: set[str] = set()
        self._merge_active = False
        self._clip_sig: Any = None
        self._dialog_win = None
        self._cards_by_key: dict[tuple[str, int, int], _ClipCard] = {}
        self._section_headers: dict[str, Gtk.Box] = {}
        self._section_flows: dict[str, Gtk.FlowBox] = {}
        self._duration_cache: dict[tuple[str, int, int], float] = load_duration_cache()
        self._duration_save_id = 0
        self._duration_sort_refresh_id = 0
        self._texture_cache: dict[str, Gdk.Texture] = {}
        self._last_thumb_gc = 0.0
        self._last_position_prune = 0.0
        self._clips_monitor = None
        self._clips_monitor_source = 0
        self._clips_loaded = False
        self._last_clips_dir_sig: Any = None
        self._last_clip_marker: tuple[str, float] | None = None
        self._meta_cache: dict[tuple[str, int, int], tuple[Optional[float], Optional[Path]]] = {}
        self._video_meta_cache: dict[tuple[str, int, int], dict[str, Any]] = {}
        self._pending_jobs: set[tuple[str, int, int]] = set()
        self._thumb_sem = threading.Semaphore(2)
        self._poll_wake = threading.Event()
        self._settings_win = None
        self._player_win = None

        _install_css()
        self._build_ui()
        self._install_actions_and_shortcuts()
        self._update_cfg_dependent_ui()
        self._apply_status(None, None, initial=True)

        self.connect("close-request", self._on_close_request)
        GLib.timeout_add(200, self._bootstrap)
        GLib.timeout_add(700, self._tick)

    # ------------------------------------------------------------- UI build
    def _build_ui(self) -> None:
        header = Adw.HeaderBar()
        header.add_css_class("app-header")
        # The app name lives in the left start box; avoid a duplicate centered title.
        header.set_title_widget(Gtk.Box())

        title_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title_box.set_valign(Gtk.Align.CENTER)
        self._logo_slot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self._logo_slot.append(theme.make_app_logo(28))
        title_box.append(self._logo_slot)
        self._header_title_label = Gtk.Label(label=theme.active_app_name())
        self._header_title_label.add_css_class("app-header-title")
        title_box.append(self._header_title_label)
        refresh_btn = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        refresh_btn.add_css_class("flat")
        refresh_btn.add_css_class("icon-button")
        refresh_btn.set_valign(Gtk.Align.CENTER)
        refresh_btn.set_tooltip_text("Refresh clips (F5)")
        refresh_btn.connect("clicked", lambda *_: self._on_refresh())
        title_box.append(refresh_btn)
        header.pack_start(title_box)

        self._folder_btn = Gtk.Button.new_from_icon_name("folder-open-symbolic")
        self._folder_btn.add_css_class("flat")
        self._folder_btn.add_css_class("icon-button")
        self._folder_btn.set_tooltip_text("Open clips folder")
        self._folder_btn.connect("clicked", lambda *_: self._open_clips_folder())
        header.pack_end(self._folder_btn)

        self._settings_btn = Gtk.Button.new_from_icon_name("emblem-system-symbolic")
        self._settings_btn.add_css_class("flat")
        self._settings_btn.add_css_class("icon-button")
        self._settings_btn.set_tooltip_text("Settings")
        self._settings_btn.connect("clicked", lambda *_: self._open_settings())
        header.pack_end(self._settings_btn)

        self._save_btn = Gtk.Button()
        self._save_btn.add_css_class("suggested-action")
        self._save_btn.add_css_class("save-primary")
        save_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        save_icon = Gtk.Image.new_from_icon_name("media-record-symbolic")
        save_icon.set_pixel_size(16)
        self._save_label = Gtk.Label(label="Save Clip")
        save_box.append(save_icon)
        save_box.append(self._save_label)
        self._save_btn.set_child(save_box)
        self._save_btn.connect("clicked", lambda *_: self._on_save())
        header.pack_end(self._save_btn)

        # Status bar.
        status_bar = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        status_bar.add_css_class("status-bar")
        status_bar.set_margin_top(4)
        status_bar.set_margin_bottom(4)
        status_bar.set_margin_start(12)
        status_bar.set_margin_end(12)
        self._status_bar = status_bar

        self._dot = Gtk.Label(label="●")
        self._dot.add_css_class("status-dot")
        status_bar.append(self._dot)

        self._status_label = Gtk.Label(label="")
        self._status_label.add_css_class("status-message")
        self._status_label.set_xalign(0.0)
        self._status_label.set_hexpand(True)
        self._status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._status_label.set_single_line_mode(True)
        status_bar.append(self._status_label)

        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)
        status_bar.append(self._spinner)

        self._stop_btn = Gtk.Button(label="Stop capture")
        self._stop_btn.add_css_class("flat")
        self._stop_btn.set_tooltip_text(
            "Stop recording and clear the current replay buffer"
        )
        self._stop_btn.set_visible(False)
        self._stop_btn.connect("clicked", lambda *_: self._on_stop_capture())
        status_bar.append(self._stop_btn)

        self._retry_btn = Gtk.Button(label="Retry capture")
        self._retry_btn.add_css_class("flat")
        self._retry_btn.set_visible(False)
        self._retry_btn.connect("clicked", lambda *_: self._on_retry())
        status_bar.append(self._retry_btn)

        self._hotkey_hint = Gtk.Label(label="")
        self._hotkey_hint.add_css_class("hotkey-hint")
        self._hotkey_hint.set_tooltip_text("Save clip hotkey")
        status_bar.append(self._hotkey_hint)

        # "Hotkey not enabled in niri" banner.
        self._hotkey_banner = Gtk.Revealer()
        self._hotkey_banner.set_transition_type(Gtk.RevealerTransitionType.NONE)
        self._hotkey_banner.set_transition_duration(0)
        banner_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        banner_box.add_css_class("hotkey-banner")
        banner_box.set_margin_top(4)
        banner_box.set_margin_bottom(4)
        banner_box.set_margin_start(12)
        banner_box.set_margin_end(12)
        warn_icon = Gtk.Image.new_from_icon_name("dialog-warning-symbolic")
        banner_box.append(warn_icon)
        banner_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        banner_text.set_hexpand(True)
        self._hotkey_banner_label = Gtk.Label(label="")
        self._hotkey_banner_label.add_css_class("hotkey-banner-title")
        self._hotkey_banner_label.set_xalign(0.0)
        self._hotkey_banner_detail = Gtk.Label(
            label="Copy the include line into your niri config to enable it."
        )
        self._hotkey_banner_detail.add_css_class("hotkey-banner-detail")
        self._hotkey_banner_detail.set_xalign(0.0)
        self._hotkey_banner_detail.set_ellipsize(Pango.EllipsizeMode.END)
        banner_text.append(self._hotkey_banner_label)
        banner_text.append(self._hotkey_banner_detail)
        banner_box.append(banner_text)
        enable_btn = Gtk.Button(label="Enable automatically")
        enable_btn.add_css_class("suggested-action")
        enable_btn.set_tooltip_text(
            "Add the Clippiz include line to your niri config safely for you"
        )
        enable_btn.connect("clicked", lambda *_: self._enable_hotkey_automatically())
        banner_box.append(enable_btn)
        copy_btn = Gtk.Button(label="Copy include line")
        copy_btn.add_css_class("flat")
        copy_btn.connect("clicked", lambda *_: self._copy_include_line())
        banner_box.append(copy_btn)
        setup_btn = Gtk.Button(label="Open settings")
        setup_btn.add_css_class("flat")
        setup_btn.connect("clicked", lambda *_: self._open_settings())
        banner_box.append(setup_btn)
        self._hotkey_banner.set_child(banner_box)

        # Dense library header: title, clip path, and inline actions.
        library_heading = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        library_heading.add_css_class("library-heading")
        title_stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1)
        library_title = Gtk.Label(label="Your clips")
        library_title.add_css_class("library-title")
        library_title.set_xalign(0.0)
        self._library_title = library_title
        library_subtitle = Gtk.Label(label=str(paths.CLIPS_DIR))
        library_subtitle.add_css_class("library-subtitle")
        library_subtitle.add_css_class("mono")
        library_subtitle.set_xalign(0.0)
        library_subtitle.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        library_subtitle.set_tooltip_text(str(paths.CLIPS_DIR))
        self._library_subtitle = library_subtitle
        title_stack.append(library_title)
        title_stack.append(library_subtitle)
        library_heading.append(title_stack)
        count_spacer = Gtk.Box()
        count_spacer.set_hexpand(True)
        library_heading.append(count_spacer)

        heading_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        heading_actions.set_valign(Gtk.Align.CENTER)

        self._import_clips_btn = Gtk.Button()
        self._import_clips_btn.add_css_class("flat")
        self._import_clips_btn.add_css_class("heading-action")
        import_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        import_icon = Gtk.Image.new_from_icon_name("document-import-symbolic")
        import_icon.set_pixel_size(16)
        import_box.append(import_icon)
        import_box.append(Gtk.Label(label="Import"))
        self._import_clips_btn.set_child(import_box)
        self._import_clips_btn.set_tooltip_text(
            "Copy external video clips into the library"
        )
        self._import_clips_btn.connect(
            "clicked", lambda *_: self._prompt_import_clips()
        )
        heading_actions.append(self._import_clips_btn)

        self._new_category_btn = Gtk.Button()
        self._new_category_btn.add_css_class("flat")
        self._new_category_btn.add_css_class("heading-action")
        new_cat_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        new_cat_icon = Gtk.Image.new_from_icon_name("list-add-symbolic")
        new_cat_icon.set_pixel_size(16)
        new_cat_box.append(new_cat_icon)
        new_cat_box.append(Gtk.Label(label="New category"))
        self._new_category_btn.set_child(new_cat_box)
        self._new_category_btn.set_tooltip_text(
            "Create a category for organizing clips"
        )
        self._new_category_btn.connect(
            "clicked", lambda *_: self._prompt_new_category()
        )
        heading_actions.append(self._new_category_btn)

        self._style_category_btn = Gtk.Button(label="Style")
        self._style_category_btn.add_css_class("flat")
        self._style_category_btn.add_css_class("heading-action")
        self._style_category_btn.set_tooltip_text(
            "Choose a color and icon for the selected category"
        )
        self._style_category_btn.set_visible(False)
        self._style_category_btn.connect(
            "clicked", lambda *_: self._prompt_style_category()
        )
        heading_actions.append(self._style_category_btn)

        self._rename_category_btn = Gtk.Button(label="Rename")
        self._rename_category_btn.add_css_class("flat")
        self._rename_category_btn.add_css_class("heading-action")
        self._rename_category_btn.set_tooltip_text("Rename the selected category")
        self._rename_category_btn.set_visible(False)
        self._rename_category_btn.connect(
            "clicked", lambda *_: self._prompt_rename_category()
        )
        heading_actions.append(self._rename_category_btn)

        self._delete_category_btn = Gtk.Button(label="Delete")
        self._delete_category_btn.add_css_class("flat")
        self._delete_category_btn.add_css_class("heading-action")
        self._delete_category_btn.set_tooltip_text(
            "Delete the selected category (clips move to Uncategorized)"
        )
        self._delete_category_btn.set_visible(False)
        self._delete_category_btn.connect(
            "clicked", lambda *_: self._prompt_delete_category()
        )
        heading_actions.append(self._delete_category_btn)
        library_heading.append(heading_actions)

        self._clip_count_label = Gtk.Label(label="0 clips")
        self._clip_count_label.add_css_class("library-count")
        self._clip_count_label.set_valign(Gtk.Align.CENTER)
        self._clip_count_label.set_halign(Gtk.Align.END)
        library_heading.append(self._clip_count_label)

        # Compact metrics strip: buffer, latest clip, shortcut, library.
        self._stats_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=0)
        self._stats_row.add_css_class("stats-strip")
        self._stats_row.set_margin_start(16)
        self._stats_row.set_margin_end(16)
        self._stats_row.set_margin_bottom(8)
        stat_index = 0

        def make_stat_card(caption: str) -> tuple[Gtk.Box, Gtk.Label, Gtk.Label]:
            nonlocal stat_index
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
            box.add_css_class("stat-card")
            if stat_index > 0:
                box.add_css_class("stat-card-divided")
            stat_index += 1
            box.set_hexpand(True)
            label = Gtk.Label(label=caption)
            label.add_css_class("stat-caption")
            label.set_xalign(0.0)
            value = Gtk.Label(label="—")
            value.add_css_class("stat-value")
            value.set_xalign(0.0)
            value.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            detail = Gtk.Label(label="")
            detail.add_css_class("stat-detail")
            detail.set_xalign(0.0)
            detail.set_ellipsize(Pango.EllipsizeMode.END)
            box.append(label)
            box.append(value)
            box.append(detail)
            return box, value, detail

        stat_box, self._stat_buffer_val, self._stat_buffer_detail = make_stat_card(
            "REPLAY BUFFER"
        )
        self._stats_row.append(stat_box)
        stat_box, self._stat_clip_val, self._stat_clip_detail = make_stat_card(
            "LATEST CAPTURE"
        )
        stat_box.add_css_class("stat-card-action")
        stat_box.set_tooltip_text("Click to play the latest saved clip")
        latest_click = Gtk.GestureClick()
        latest_click.set_button(1)
        latest_click.connect("released", lambda *_: self._play_latest_clip())
        stat_box.add_controller(latest_click)
        self._stat_clip_box = stat_box
        self._stats_row.append(stat_box)
        stat_box, self._stat_hotkey_val, self._stat_hotkey_detail = make_stat_card(
            "SAVE SHORTCUT"
        )
        self._stats_row.append(stat_box)
        stat_box, self._stat_library_val, self._stat_library_detail = make_stat_card(
            "LIBRARY"
        )
        self._stats_row.append(stat_box)

        self._storage_warning_label = Gtk.Label(label="")
        self._storage_warning_label.add_css_class("storage-warning")
        self._storage_warning_label.set_xalign(0.0)
        self._storage_warning_label.set_wrap(True)
        self._storage_warning_label.set_margin_start(16)
        self._storage_warning_label.set_margin_end(16)
        self._storage_warning_label.set_margin_bottom(8)
        self._storage_warning_label.set_visible(False)

        # Category filter chips row.
        category_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        category_wrap.set_margin_start(16)
        category_wrap.set_margin_end(16)
        category_wrap.set_margin_bottom(8)
        self._category_chips = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, spacing=8
        )
        category_scroller = Gtk.ScrolledWindow()
        category_scroller.set_policy(
            Gtk.PolicyType.AUTOMATIC, Gtk.PolicyType.NEVER
        )
        category_scroller.set_propagate_natural_height(True)
        category_scroller.set_min_content_height(32)
        category_scroller.set_max_content_height(36)
        category_scroller.set_hexpand(True)
        category_scroller.set_child(self._category_chips)
        category_wrap.append(category_scroller)

        # Search and sort row.
        filter_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        filter_wrap.add_css_class("filter-bar")
        filter_wrap.set_margin_start(16)
        filter_wrap.set_margin_end(16)
        filter_wrap.set_margin_bottom(8)
        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text("Search clips by name or category")
        self._search_entry.set_hexpand(True)
        self._search_entry.set_text(self._search_text)
        self._search_entry.connect("search-changed", self._on_search_changed)
        filter_wrap.append(self._search_entry)
        sort_label = Gtk.Label(label="SORT")
        sort_label.add_css_class("filter-label")
        filter_wrap.append(sort_label)
        self._sort_dropdown = Gtk.DropDown.new_from_strings(
            [label for _mode, label in SORT_OPTIONS]
        )
        sort_mode_ids = [mode for mode, _label in SORT_OPTIONS]
        self._sort_dropdown.set_selected(
            sort_mode_ids.index(self._sort_mode) if self._sort_mode in sort_mode_ids else 0
        )
        self._sort_dropdown.set_tooltip_text("Sort the visible clips")
        self._sort_dropdown.connect("notify::selected", self._on_sort_changed)
        filter_wrap.append(self._sort_dropdown)

        # Batch selection action bar.
        self._selection_bar = Gtk.Revealer()
        self._selection_bar.set_transition_type(Gtk.RevealerTransitionType.NONE)
        self._selection_bar.set_transition_duration(0)
        self._selection_bar.set_reveal_child(False)
        selection_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        selection_box.add_css_class("selection-bar")
        selection_box.set_margin_start(16)
        selection_box.set_margin_end(16)
        selection_box.set_margin_bottom(8)
        self._selection_label = Gtk.Label(label="0 selected")
        self._selection_label.add_css_class("selection-count")
        self._selection_label.set_xalign(0.0)
        self._selection_label.set_hexpand(True)
        selection_box.append(self._selection_label)
        self._merge_sel_btn = Gtk.Button(label="Merge selected")
        self._merge_sel_btn.add_css_class("flat")
        self._merge_sel_btn.add_css_class("selection-action")
        self._merge_sel_btn.set_tooltip_text(
            "Combine selected clips into one MP4 in the first clip's folder"
        )
        self._merge_sel_btn.set_sensitive(False)
        self._merge_sel_btn.connect("clicked", lambda *_: self._merge_selected())
        selection_box.append(self._merge_sel_btn)
        self._fav_sel_btn = Gtk.Button(label="★ Favorite")
        self._fav_sel_btn.add_css_class("flat")
        self._fav_sel_btn.add_css_class("selection-action")
        self._fav_sel_btn.set_tooltip_text(
            "Add all selected clips to Favorites, or remove them if already starred"
        )
        self._fav_sel_btn.connect("clicked", lambda *_: self._toggle_selected_favorites())
        selection_box.append(self._fav_sel_btn)
        copy_paths_btn = Gtk.Button(label="Copy paths")
        copy_paths_btn.add_css_class("flat")
        copy_paths_btn.add_css_class("selection-action")
        copy_paths_btn.set_tooltip_text(
            "Copy the full file paths of selected clips to the clipboard"
        )
        copy_paths_btn.connect("clicked", lambda *_: self._copy_selected_paths())
        selection_box.append(copy_paths_btn)
        move_sel_btn = Gtk.Button(label="Move selected")
        move_sel_btn.add_css_class("flat")
        move_sel_btn.add_css_class("selection-action")
        move_sel_btn.connect("clicked", lambda *_: self._prompt_move_selected())
        selection_box.append(move_sel_btn)
        share_sel_btn = Gtk.Button(label="Share selected")
        share_sel_btn.add_css_class("flat")
        share_sel_btn.add_css_class("selection-action")
        share_sel_btn.set_tooltip_text(
            "Copy selected clips as MP4 files to paste into chat or email"
        )
        share_sel_btn.connect("clicked", lambda *_: self._share_selected())
        selection_box.append(share_sel_btn)
        delete_sel_btn = Gtk.Button(label="Delete selected")
        delete_sel_btn.add_css_class("flat")
        delete_sel_btn.add_css_class("selection-action")
        delete_sel_btn.add_css_class("selection-danger")
        delete_sel_btn.connect("clicked", lambda *_: self._confirm_delete_selected())
        selection_box.append(delete_sel_btn)
        clear_sel_btn = Gtk.Button(label="Clear")
        clear_sel_btn.add_css_class("flat")
        clear_sel_btn.add_css_class("selection-action")
        clear_sel_btn.connect("clicked", lambda *_: self._clear_selection())
        selection_box.append(clear_sel_btn)
        self._selection_bar.set_child(selection_box)

        # Main area: empty state / clip flow box.
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self._stack.set_transition_duration(0)
        self._stack.set_vexpand(True)
        self._stack.set_hexpand(True)

        self._empty_page = Adw.StatusPage()
        self._empty_page.add_css_class("empty-state")
        self._empty_page.set_icon_name("folder-videos-symbolic")
        self._empty_page.set_title("No clips yet")
        self._empty_page.set_description("Save a clip to see it here.")
        empty_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        empty_content.set_halign(Gtk.Align.CENTER)
        empty_btn = Gtk.Button(label="Save Clip")
        empty_btn.add_css_class("suggested-action")
        empty_btn.set_halign(Gtk.Align.CENTER)
        empty_btn.connect("clicked", lambda *_: self._on_save())
        empty_content.append(empty_btn)
        empty_actions = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        empty_actions.set_halign(Gtk.Align.CENTER)
        empty_folder_btn = Gtk.Button(label="Open clips folder")
        empty_folder_btn.add_css_class("flat")
        empty_folder_btn.connect("clicked", lambda *_: self._open_clips_folder())
        empty_actions.append(empty_folder_btn)
        empty_settings_btn = Gtk.Button(label="Capture settings")
        empty_settings_btn.add_css_class("flat")
        empty_settings_btn.connect("clicked", lambda *_: self._open_settings())
        empty_actions.append(empty_settings_btn)
        empty_content.append(empty_actions)
        self._empty_hint = Gtk.Label(label="Ctrl+S saves a clip from this window")
        self._empty_hint.add_css_class("empty-hint")
        self._empty_hint.add_css_class("mono")
        self._empty_hint.set_halign(Gtk.Align.CENTER)
        empty_content.append(self._empty_hint)
        self._empty_page.set_child(empty_content)
        self._stack.add_named(self._empty_page, "empty")

        self._loading_page = Adw.StatusPage()
        self._loading_page.add_css_class("loading-state")
        self._loading_page.set_title("Scanning clips")
        self._loading_page.set_description(str(paths.CLIPS_DIR))
        self._loading_spinner = Gtk.Spinner()
        self._loading_spinner.set_size_request(32, 32)
        self._loading_spinner.set_halign(Gtk.Align.CENTER)
        self._loading_spinner.start()
        self._loading_page.set_child(self._loading_spinner)
        self._stack.add_named(self._loading_page, "loading")
        self._stack.set_visible_child_name("loading")

        self._sections_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=12
        )
        self._sections_box.add_css_class("category-sections")
        self._sections_box.set_margin_top(4)
        self._sections_box.set_margin_bottom(16)
        self._sections_box.set_margin_start(16)
        self._sections_box.set_margin_end(16)

        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        scroller.set_child(self._sections_box)
        self._clips_scroller = scroller
        self._stack.add_named(scroller, "clips")

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.add_css_class("gallery-root")
        content.append(self._hotkey_banner)
        content.append(library_heading)
        content.append(self._stats_row)
        content.append(self._storage_warning_label)
        content.append(category_wrap)
        content.append(filter_wrap)
        content.append(self._selection_bar)
        content.append(self._stack)

        self._toasts = Adw.ToastOverlay()
        self._toasts.set_child(content)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.add_top_bar(status_bar)
        toolbar.set_content(self._toasts)
        self.set_content(toolbar)

    def _install_actions_and_shortcuts(self) -> None:
        try:
            def focus_search(*_args: Any) -> None:
                self._search_entry.grab_focus()

            actions = {
                "save": lambda *_: self._on_save(),
                "settings": lambda *_: self._open_settings(),
                "refresh": lambda *_: self._on_refresh(),
                "search": focus_search,
                "select-all": lambda *_: self._select_all_visible(),
                "clear-selection": lambda *_: self._clear_selection(),
                "toggle-favorite": lambda *_: self._toggle_selected_favorites(),
                "copy-paths": lambda *_: self._copy_selected_paths(),
                "open-folder": lambda *_: self._open_clips_folder(),
                "escape": lambda *_: self._handle_escape(),
            }
            for name, callback in actions.items():
                action = Gio.SimpleAction.new(name, None)
                action.connect("activate", callback)
                self.add_action(action)

            controller = Gtk.ShortcutController()
            try:
                controller.set_scope(Gtk.ShortcutScope.GLOBAL)
            except (AttributeError, TypeError):
                pass
            for accel, action_name in (
                ("<Control>s", "win.save"),
                ("<Control>comma", "win.settings"),
                ("<Control>f", "win.search"),
                ("<Control>a", "win.select-all"),
                ("<Control><Shift>a", "win.clear-selection"),
                ("<Control><Shift>f", "win.toggle-favorite"),
                ("<Control><Shift>c", "win.copy-paths"),
                ("<Control>o", "win.open-folder"),
                ("Escape", "win.escape"),
                ("F5", "win.refresh"),
            ):
                trigger = Gtk.ShortcutTrigger.parse_string(accel)
                if trigger is None:
                    continue
                shortcut_action = Gtk.NamedAction.new(action_name)
                shortcut = Gtk.Shortcut.new(trigger, shortcut_action)
                controller.add_shortcut(shortcut)
            self.add_controller(controller)
        except Exception as exc:  # shortcuts are a nicety, never fatal
            _log_gui(f"Could not install shortcuts: {exc}")

    # ------------------------------------------------------------ lifecycle
    def _bootstrap(self) -> bool:
        if self._closed:
            return False
        try:
            niri.write_binds(self._cfg["hotkey"])
            if (
                not niri.is_connected()
                and paths.user_niri_config_file().exists()
            ):
                ok, msg = niri.ensure_include()
                _log_gui(f"Hotkey auto-enable: {ok} {msg}")
        except Exception as exc:
            _log_gui(f"Could not write niri binds: {exc}")
        self._refresh_hotkey_banner()
        self._refresh_clips(force=True)
        theme.start_theme_monitor(self._on_theme_file_changed)
        try:
            monitor = Gio.File.new_for_path(str(paths.CLIPS_DIR)).monitor_directory(
                Gio.FileMonitorFlags.WATCH_MOVES, None
            )
            monitor.connect("changed", self._on_clips_dir_changed)
            self._clips_monitor = monitor
        except Exception as exc:  # noqa: BLE001 - polling fallback remains
            _log_gui(f"Clips folder monitor unavailable: {exc!r}")
        self._status_error = None
        threading.Thread(target=self._poll_loop, daemon=True, name="bm-status").start()
        return False

    def _on_close_request(self, *_args) -> bool:
        if self._state_save_id:
            try:
                GLib.source_remove(self._state_save_id)
            except Exception:  # noqa: BLE001
                pass
            self._state_save_id = 0
            self._save_gallery_state()
        if self._duration_save_id:
            try:
                GLib.source_remove(self._duration_save_id)
            except Exception:  # noqa: BLE001
                pass
            self._duration_save_id = 0
            save_duration_cache(self._duration_cache)
        if self._duration_sort_refresh_id:
            try:
                GLib.source_remove(self._duration_sort_refresh_id)
            except Exception:  # noqa: BLE001
                pass
            self._duration_sort_refresh_id = 0
        self._closed = True
        if self._clips_monitor is not None:
            try:
                self._clips_monitor.cancel()
            except Exception:
                pass
            self._clips_monitor = None
        if self._clips_monitor_source:
            try:
                GLib.source_remove(self._clips_monitor_source)
            except Exception:
                pass
            self._clips_monitor_source = 0
        self._poll_wake.set()
        if self._settings_win is not None:
            try:
                self._settings_win.close()
            except Exception:
                pass
        if self._player_win is not None:
            try:
                self._player_win.close()
            except Exception:
                pass
            self._player_win = None
        return False

    def _on_clips_dir_changed(self, *_args: Any) -> None:
        if self._closed:
            return
        if self._clips_monitor_source:
            return
        self._clips_monitor_source = GLib.timeout_add(120, self._refresh_from_monitor)

    def _refresh_from_monitor(self) -> bool:
        self._clips_monitor_source = 0
        if not self._closed:
            self._refresh_clips(force=False)
        return GLib.SOURCE_REMOVE

    def _tick(self) -> bool:
        if self._closed:
            return False
        self._refresh_clips(force=False)
        return True

    def _post(self, callback: Callable[..., Any], *args: Any) -> None:
        def run() -> bool:
            if self._closed:
                return False
            try:
                callback(*args)
            except Exception as exc:  # noqa: BLE001 - UI errors go to gui.log
                _log_gui(f"Error in UI callback {getattr(callback, '__name__', callback)}: {exc!r}")
            return False

        GLib.idle_add(run)

    def _toast(self, text: str, timeout: int = 3000) -> None:
        try:
            toast = Adw.Toast.new(text)
            toast.set_timeout(timeout)
            self._toasts.add_toast(toast)
        except Exception as exc:
            _log_gui(f"Toast failed: {exc}")

    # ------------------------------------------------------- config/helpers
    def _capture_source_display(self, status: dict) -> str:
        mode = status.get("capture_mode") or self._cfg.get("capture_mode") or "fullscreen"
        if mode == "window":
            app = str(
                status.get("capture_window_app_id")
                or self._cfg.get("capture_window_app_id")
                or ""
            ).strip()
            title = str(
                status.get("capture_window_title")
                or self._cfg.get("capture_window_title")
                or ""
            ).strip()
            if app and title and title.casefold() != app.casefold():
                target = f"{app} — {title}"
            else:
                target = title or app
            return f"Window: {target}" if target else "Specific App/Game"
        source = str(
            status.get("capture_source")
            or self._cfg.get("capture_source")
            or "portal"
        )
        if source == "portal":
            return "Full Screen (Portal picker)"
        if source == "screen":
            return "Full Screen (First monitor)"
        if source.startswith("monitor:"):
            return f"Full Screen ({source.split(':', 1)[1]})"
        return "Full Screen"

    def _update_cfg_dependent_ui(self) -> None:
        cfg = self._cfg
        hotkey = str(cfg.get("hotkey") or "")
        buffer_seconds = int(cfg.get("buffer_seconds") or 0)
        self._hotkey_hint.set_label(hotkey)
        self._hotkey_hint.set_tooltip_text(f"Save clip hotkey: {hotkey}")
        self._save_btn.set_tooltip_text(
            f"Save the last {buffer_seconds} seconds (hotkey: {hotkey})"
        )
        self._empty_page.set_description(
            f"Press {hotkey} or click Save Clip during a game to save the last "
            f"{buffer_seconds} seconds. Saved clips show up here."
        )
        if hasattr(self, "_empty_hint"):
            self._empty_hint.set_label(
                f"Hotkey {hotkey} · Ctrl+S saves a clip from this window"
            )
        self._refresh_stats()
        self._update_storage_warning()

    def _refresh_stats(self) -> None:
        try:
            cfg = self._cfg
            hotkey = str(cfg.get("hotkey") or "")
            buffer_seconds = int(cfg.get("buffer_seconds") or 0)
            fps = int(cfg.get("fps") or 0)
            encoder = str(cfg.get("encoder") or "gpu").upper()
            codec = str(cfg.get("codec") or "h264").upper()
            self._stat_buffer_val.set_label(f"{buffer_seconds}s · {fps} fps")
            self._stat_buffer_detail.set_label(f"Replay buffer · {encoder} {codec}")
            self._stat_hotkey_val.set_label(hotkey or "Not set")
            self._stat_hotkey_detail.set_label(
                f"Saves the last {buffer_seconds} seconds"
            )
            clips = getattr(self, "_all_clips", [])
            if clips:
                latest = clips[0]
                self._stat_clip_val.set_label(latest.name)
                self._stat_clip_detail.set_label(
                    f"{format_when(latest.mtime)} · {format_size(latest.size)}"
                )
            else:
                self._stat_clip_val.set_label("Nothing saved yet")
                self._stat_clip_detail.set_label(
                    f"Press {hotkey or 'Save Clip'} to capture a moment"
                )
            fav_count = sum(1 for clip in clips if self._is_favorite(clip))
            recent_count = len(filter_recent_clips(clips))
            self._stat_library_val.set_label(
                f"{len(clips)} clip{'s' if len(clips) != 1 else ''}"
            )
            self._stat_library_detail.set_label(
                f"{fav_count} favorite{'s' if fav_count != 1 else ''} · "
                f"{recent_count} recent"
            )
        except Exception:
            pass

    def _update_storage_warning(self) -> None:
        try:
            warning = maintenance.disk_space_warning(self._cfg)
        except Exception as exc:  # noqa: BLE001 - warning is best effort
            _log_gui(f"Disk-space check failed: {exc!r}")
            warning = None
        if warning:
            self._storage_warning_label.set_label(f"⚠ {warning}")
            self._storage_warning_label.set_visible(True)
        else:
            self._storage_warning_label.set_visible(False)

    def _refresh_hotkey_banner(self) -> None:
        try:
            status = niri.status()
            connected = bool(status.get("connected"))
        except Exception as exc:
            _log_gui(f"Could not read niri status: {exc}")
            connected = True
        if connected:
            self._hotkey_banner.set_reveal_child(False)
            return
        hotkey = str(self._cfg.get("hotkey") or "")
        self._hotkey_banner_label.set_label(f"Enable {hotkey} in niri")
        self._hotkey_banner_detail.set_label(
            "Click Enable automatically to let Clippiz add its include line safely."
        )
        self._hotkey_banner.set_tooltip_text(niri.include_line())
        self._hotkey_banner.set_reveal_child(True)

    def _enable_hotkey_automatically(self) -> None:
        try:
            niri.write_binds(self._cfg["hotkey"])
            ok, msg = niri.ensure_include()
        except Exception as exc:  # noqa: BLE001
            ok, msg = False, str(exc)
        self._refresh_hotkey_banner()
        self._toast(msg, 4500 if ok else 6500)

    def _copy_include_line(self) -> None:
        try:
            niri.write_binds(self._cfg["hotkey"])
        except Exception:
            pass
        line = niri.include_line()
        display = Gdk.Display.get_default()
        if display is None:
            self._toast("No display available to copy")
            return
        try:
            clipboard = display.get_clipboard()
            clipboard.set(GObject.Value(str, line))
            self._toast("Include line copied — paste it into your niri config.kdl", 4500)
        except Exception as exc:
            self._toast(f"Could not copy include line: {exc}")

    def _schedule_gallery_state_save(self) -> None:
        if self._closed or self._state_save_id:
            return
        try:
            self._state_save_id = GLib.timeout_add(450, self._save_gallery_state)
        except Exception:  # noqa: BLE001
            self._state_save_id = 0

    def _save_gallery_state(self) -> bool:
        self._state_save_id = 0
        try:
            cfg = config.load_config()
            cfg["gallery_search"] = self._search_text.strip()
            cfg["gallery_sort"] = self._sort_mode
            cfg["gallery_filter"] = self._active_category
            self._cfg = config.save_config(cfg)
        except Exception as exc:  # noqa: BLE001 - UI state persistence is best effort
            _log_gui(f"Could not save gallery view state: {exc!r}")
        return GLib.SOURCE_REMOVE

    # ------------------------------------------------------------- clips
    def _clips_directory_signature(self) -> tuple:
        root = paths.CLIPS_DIR
        items: list[tuple[str, int]] = []
        try:
            items.append((str(root), int(root.stat().st_mtime_ns)))
            entries = list(root.iterdir())
        except OSError:
            return (str(root), 0, ())
        for entry in entries:
            try:
                if (
                    entry.is_symlink()
                    or not entry.is_dir()
                    or entry.name.startswith(".")
                ):
                    continue
                items.append((entry.name, int(entry.stat().st_mtime_ns)))
            except OSError:
                continue
        return (str(root), tuple(sorted(items)))

    def _refresh_clips(self, force: bool = False) -> None:
        try:
            paths.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        dir_sig = self._clips_directory_signature()
        if (
            not force
            and self._clips_loaded
            and dir_sig == self._last_clips_dir_sig
        ):
            all_clips = self._all_clips
            category_names = self._categories
        else:
            all_clips = scan_clips()
            category_names = categories.list_categories()
            if categories.prune_category_meta(set(category_names)):
                _log_gui("Pruned stale category styles for missing folders")
            self._category_meta = categories.load_category_meta()
            self._last_clips_dir_sig = self._clips_directory_signature()
            self._clips_loaded = True
            now_mono = time.monotonic()
            if now_mono - self._last_thumb_gc >= 60.0:
                self._last_thumb_gc = now_mono
                for stale_thumb in prune_thumbnail_cache(all_clips):
                    self._texture_cache.pop(str(stale_thumb), None)
            if now_mono - self._last_position_prune >= 300.0:
                self._last_position_prune = now_mono
                try:
                    player_state.prune_missing_positions(
                        [clip.path for clip in all_clips]
                    )
                except Exception as exc:  # noqa: BLE001 - cleanup is best effort
                    _log_gui(f"Could not prune player positions: {exc!r}")
        existing_fav_keys = {favorites.clip_key(c.path) for c in all_clips}
        pruned_favs = self._favorites & existing_fav_keys
        if pruned_favs != self._favorites:
            self._favorites = pruned_favs
            favorites.save_favorites(self._favorites)
        if (
            self._active_category
            not in (ALL_CATEGORY, "", FAVORITES_CATEGORY, RECENT_CATEGORY)
            and self._active_category not in category_names
        ):
            self._active_category = ALL_CATEGORY
        if self._active_category == ALL_CATEGORY:
            category_clips = list(all_clips)
        elif self._active_category == "":
            category_clips = [c for c in all_clips if not c.category]
        elif self._active_category == FAVORITES_CATEGORY:
            category_clips = [c for c in all_clips if self._is_favorite(c)]
        elif self._active_category == RECENT_CATEGORY:
            category_clips = filter_recent_clips(all_clips)
        else:
            category_clips = [c for c in all_clips if c.category == self._active_category]
        query = self._search_text.strip()
        durations = dict(self._duration_cache)
        for meta_key, (meta_duration, _thumb) in self._meta_cache.items():
            if meta_duration is not None:
                durations[meta_key] = meta_duration
        clips = filter_sort_clips(
            category_clips, query, self._sort_mode, durations=durations
        )
        sig = (
            self._active_category,
            query.casefold(),
            self._sort_mode,
            tuple(sorted(self._favorites)),
            tuple(category_names),
            tuple(
                (
                    name,
                    tuple(
                        sorted((self._category_meta.get(name) or {}).items())
                    ),
                )
                for name in category_names
            ),
            tuple((str(c.path), c.mtime_ns, c.size, c.category) for c in all_clips),
        )
        if not force and sig == self._clip_sig:
            return
        previous_view = (
            self._clip_sig[:3] if isinstance(self._clip_sig, tuple) else None
        )
        preserve_scroll = previous_view is not None and previous_view == sig[:3]
        self._clip_sig = sig
        self._all_clips = all_clips
        self._categories = category_names
        self._clips = clips
        existing_paths = {str(c.path) for c in all_clips}
        self._selected_paths &= existing_paths
        count = len(clips)
        if query:
            base_count = len(category_clips)
            self._clip_count_label.set_label(
                f"{count} of {base_count} clip" if base_count == 1
                else f"{count} of {base_count} clips"
            )
        else:
            self._clip_count_label.set_label(
                f"{count} clip" if count == 1 else f"{count} clips"
            )
        self._update_storage_warning()
        self._rebuild_category_bar()
        self._update_selection_ui()
        self._rebuild_cards(preserve_scroll=preserve_scroll)
        self._refresh_stats()

    def _rebuild_category_bar(self) -> None:
        child = self._category_chips.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self._category_chips.remove(child)
            child = next_child

        total = len(self._all_clips)
        uncategorized = sum(1 for c in self._all_clips if not c.category)
        favorite_count = sum(1 for c in self._all_clips if self._is_favorite(c))
        recent_count = len(filter_recent_clips(self._all_clips))
        category_counts: dict[str, int] = {name: 0 for name in self._categories}
        for clip in self._all_clips:
            if clip.category in category_counts:
                category_counts[clip.category] += 1

        chips: list[tuple[str, str, int, str, Optional[str]]] = [
            (ALL_CATEGORY, "All clips", total, "view-grid-symbolic", None),
            (RECENT_CATEGORY, f"Recent {RECENT_DAYS}d", recent_count, "document-open-recent-symbolic", "teal"),
            ("", "Uncategorized", uncategorized, "folder-symbolic", "gray"),
            (FAVORITES_CATEGORY, "★ Favorites", favorite_count, "starred-symbolic", "orange"),
        ]
        for name in self._categories:
            color_key, icon_key = categories.category_style(
                self._category_meta, name
            )
            chips.append(
                (
                    name,
                    name,
                    category_counts.get(name, 0),
                    categories.category_icon_name(icon_key),
                    color_key,
                )
            )

        for value, label, count, icon_name, color_key in chips:
            button = Gtk.Button()
            button.add_css_class("category-chip")
            if value == self._active_category:
                button.add_css_class("category-chip-active")
            chip_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            icon = Gtk.Image.new_from_icon_name(icon_name)
            icon.set_pixel_size(16)
            if color_key:
                icon.add_css_class(f"cat-fg-{color_key}")
            chip_label = Gtk.Label(label=f"{label}  {count}")
            chip_box.append(icon)
            chip_box.append(chip_label)
            button.set_child(chip_box)
            button._chip_category = value
            button._chip_label = chip_label
            button._chip_text = label
            if value not in (ALL_CATEGORY, FAVORITES_CATEGORY, RECENT_CATEGORY):
                self._attach_category_drop_target(button, value)
                button.set_tooltip_text(
                    f"Show {label or 'Uncategorized'} ({count}) — "
                    "drop clips here to move them"
                )
            elif value == RECENT_CATEGORY:
                button.set_tooltip_text(
                    f"Show clips saved in the last {RECENT_DAYS} days ({count})"
                )
            else:
                button.set_tooltip_text(
                    f"Show {'all clips' if value == ALL_CATEGORY else label} ({count})"
                )
            button.connect(
                "clicked",
                lambda _button, selected=value: self._select_category(selected),
            )
            self._category_chips.append(button)

        editable = self._active_category in self._categories
        self._style_category_btn.set_visible(editable)
        self._rename_category_btn.set_visible(editable)
        self._delete_category_btn.set_visible(editable)

    def _select_category(self, value: str) -> None:
        if value == self._active_category:
            return
        self._active_category = value
        self._schedule_gallery_state_save()
        self._refresh_clips(force=False)

    def _on_search_changed(self, entry: Gtk.SearchEntry) -> None:
        self._search_text = entry.get_text() or ""
        self._schedule_gallery_state_save()
        self._refresh_clips(force=False)

    def _on_sort_changed(self, dropdown: Gtk.DropDown, *_args: Any) -> None:
        try:
            index = int(dropdown.get_selected())
        except (TypeError, ValueError):
            index = 0
        if 0 <= index < len(SORT_OPTIONS):
            self._sort_mode = SORT_OPTIONS[index][0]
        else:
            self._sort_mode = "newest"
        self._schedule_gallery_state_save()
        self._refresh_clips(force=False)

    # ----------------------------------------------------------- favorites
    def _is_favorite(self, clip: Clip) -> bool:
        return favorites.clip_key(clip.path) in self._favorites

    def _on_star_toggled(self, clip: Clip, button: Gtk.ToggleButton) -> None:
        desired = bool(button.get_active())
        if desired == self._is_favorite(clip):
            return
        self._set_clip_favorite(clip, desired)

    def _set_clip_favorite(self, clip: Clip, favorite: bool) -> None:
        key = favorites.clip_key(clip.path)
        currently = key in self._favorites
        if bool(favorite) == currently:
            return
        if favorite:
            self._favorites.add(key)
        else:
            self._favorites.discard(key)
        favorites.save_favorites(self._favorites)
        self._toast(
            "Added to favorites" if favorite else "Removed from favorites", 2000
        )
        if self._active_category == FAVORITES_CATEGORY:
            self._refresh_clips(force=True)
        else:
            self._rebuild_category_bar()
            self._sync_favorite_cards()
            self._update_selection_ui()

    def _copy_selected_paths(self) -> None:
        clips = self._selected_clips()
        if not clips:
            self._toast("Select one or more clips first", 2500)
            return
        display = Gdk.Display.get_default()
        if display is None:
            self._toast("No display available to copy paths", 3000)
            return
        text = format_clip_paths([clip.path for clip in clips])
        try:
            display.get_clipboard().set(GObject.Value(str, text))
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not copy paths: {exc}", 4000)
            return
        noun = "path" if len(clips) == 1 else "paths"
        self._toast(f"Copied {len(clips)} clip {noun}", 2200)

    def _toggle_selected_favorites(self) -> None:
        clips = self._selected_clips()
        if not clips:
            self._toast("Select one or more clips first", 3000)
            return
        keys = [favorites.clip_key(clip.path) for clip in clips]
        all_fav = all(key in self._favorites for key in keys)
        desired = not all_fav
        changed = 0
        for key in keys:
            if desired and key not in self._favorites:
                self._favorites.add(key)
                changed += 1
            elif not desired and key in self._favorites:
                self._favorites.discard(key)
                changed += 1
        if changed:
            favorites.save_favorites(self._favorites)
        noun = "clip" if len(clips) == 1 else "clips"
        if changed:
            self._toast(
                f"{'Added' if desired else 'Removed'} {len(clips)} {noun} "
                f"{'to' if desired else 'from'} favorites",
                2500,
            )
        else:
            self._toast(
                f"Selected {noun} already {'favorites' if desired else 'not favorites'}",
                2200,
            )
        if self._active_category == FAVORITES_CATEGORY:
            self._refresh_clips(force=True)
        else:
            self._rebuild_category_bar()
            self._sync_favorite_cards()
            self._update_selection_ui()

    def _sync_favorite_cards(self) -> None:
        """Update star buttons in place without rebuilding the whole grid."""
        for card in self._cards_by_key.values():
            favorite = self._is_favorite(card.clip)
            card.star_btn.set_label("★" if favorite else "☆")
            card.star_btn.set_tooltip_text(
                "Remove from favorites" if favorite else "Add to favorites"
            )
            if favorite:
                card.star_btn.add_css_class("favorite-star")
                card.star_btn.remove_css_class("favorite-star-off")
            else:
                card.star_btn.remove_css_class("favorite-star")
                card.star_btn.add_css_class("favorite-star-off")

    def _remap_favorite_key(self, old_key: str, new_key: str) -> None:
        if old_key == new_key or old_key not in self._favorites:
            return
        self._favorites.discard(old_key)
        self._favorites.add(new_key)
        favorites.save_favorites(self._favorites)

    def _remove_favorite_key(self, key: str) -> None:
        if key in self._favorites:
            self._favorites.discard(key)
            favorites.save_favorites(self._favorites)

    # ---------------------------------------------------------- selection
    def _is_clip_selected(self, clip: Clip) -> bool:
        return str(clip.path) in self._selected_paths

    def _set_clip_selected(self, clip: Clip, selected: bool) -> None:
        key = str(clip.path)
        if selected:
            self._selected_paths.add(key)
        else:
            self._selected_paths.discard(key)
        self._update_selection_ui()

    def _selected_clips(self) -> list[Clip]:
        return [
            clip
            for clip in self._all_clips
            if str(clip.path) in self._selected_paths
        ]

    def _update_selection_ui(self) -> None:
        if not hasattr(self, "_selection_bar"):
            return
        count = len(self._selected_paths)
        self._selection_bar.set_reveal_child(count > 0)
        self._selection_label.set_label(
            "1 clip selected" if count == 1 else f"{count} clips selected"
        )
        try:
            self._merge_sel_btn.set_sensitive(
                count >= 2 and not self._merge_active
            )
        except Exception:
            pass
        try:
            selected = self._selected_clips()
            all_fav = bool(selected) and all(
                self._is_favorite(clip) for clip in selected
            )
            self._fav_sel_btn.set_label(
                "☆ Unfavorite" if all_fav else "★ Favorite"
            )
            self._fav_sel_btn.set_sensitive(bool(selected))
        except Exception:
            pass
        for key, card in self._cards_by_key.items():
            if key[0] in self._selected_paths:
                card.card.add_css_class("clip-card-selected")
            else:
                card.card.remove_css_class("clip-card-selected")

    def _select_all_visible(self) -> None:
        focus = self.get_focus()
        if focus is self._search_entry:
            # Let Ctrl+A select search text when the user is typing there.
            return
        if not self._clips:
            self._toast("No clips to select", 2000)
            return
        self._selected_paths = {str(clip.path) for clip in self._clips}
        for key, card in self._cards_by_key.items():
            card.set_selected(key[0] in self._selected_paths)
        self._update_selection_ui()
        count = len(self._selected_paths)
        self._toast(
            f"Selected {count} clip{'s' if count != 1 else ''}", 1800
        )

    def _clear_selection(self) -> None:
        self._selected_paths.clear()
        for card in self._cards_by_key.values():
            card.set_selected(False)
        self._update_selection_ui()

    def _handle_escape(self) -> None:
        if self._search_text.strip() or self._search_entry.get_text():
            self._search_entry.set_text("")
            self._on_search_changed(self._search_entry)
            return
        if self._selected_paths:
            self._clear_selection()
            return
        if self._active_category != ALL_CATEGORY:
            self._select_category(ALL_CATEGORY)

    def _make_clip_flow(self) -> Gtk.FlowBox:
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_homogeneous(False)
        flow.set_min_children_per_line(1)
        flow.set_max_children_per_line(8)
        flow.set_valign(Gtk.Align.START)
        flow.set_halign(Gtk.Align.FILL)
        flow.set_row_spacing(8)
        flow.set_column_spacing(8)
        return flow

    def _rebuild_cards(self, preserve_scroll: bool = False) -> None:
        scroll_value = 0.0
        if preserve_scroll:
            try:
                scroll_value = float(
                    self._clips_scroller.get_vadjustment().get_value()
                )
            except Exception:
                scroll_value = 0.0
        previous_keys = set(self._cards_by_key)
        reusable_cards = dict(self._cards_by_key)
        self._cards_by_key = {}
        self._section_headers = {}
        self._section_flows = {}
        child = self._sections_box.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            self._sections_box.remove(child)
            child = next_child

        if not self._clips:
            query = self._search_text.strip()
            if query and self._all_clips:
                self._empty_page.set_title("No matching clips")
                self._empty_page.set_description(
                    f"No clips match “{query}”. Try another search or clear it."
                )
            elif not self._all_clips:
                self._empty_page.set_title("No clips yet")
                self._empty_page.set_description("Save a clip to see it here.")
            elif self._active_category == "":
                self._empty_page.set_title("No uncategorized clips")
                self._empty_page.set_description(
                    "Use Move on a clip to move it back here."
                )
            elif self._active_category == RECENT_CATEGORY:
                self._empty_page.set_title("No recent clips")
                self._empty_page.set_description(
                    f"Clips saved in the last {RECENT_DAYS} days appear here."
                )
            else:
                self._empty_page.set_title(f"No clips in {self._active_category}")
                self._empty_page.set_description(
                    "Use Move on a clip to put it in this category."
                )
            try:
                self._loading_spinner.stop()
            except Exception:
                pass
            self._stack.set_visible_child_name("empty")
            return
        try:
            self._loading_spinner.stop()
        except Exception:
            pass
        self._stack.set_visible_child_name("clips")

        groups: dict[str, list[Clip]] = {}
        for clip in self._clips:
            groups.setdefault(clip.category or "", []).append(clip)
        if self._active_category in (ALL_CATEGORY, FAVORITES_CATEGORY):
            ordered = [name for name in self._categories if name in groups]
            ordered.extend(key for key in groups if key not in ordered)
        else:
            ordered = list(groups)

        delay_index = 0
        for category in ordered:
            group_clips = groups[category]
            section = Gtk.Box(
                orientation=Gtk.Orientation.VERTICAL, spacing=8
            )
            section.add_css_class("category-section")
            header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            header.add_css_class("category-section-header")
            if category:
                color_key, icon_key = categories.category_style(
                    self._category_meta, category
                )
                icon_name = categories.category_icon_name(icon_key)
            else:
                color_key, icon_name = "gray", "folder-symbolic"
            icon = Gtk.Image.new_from_icon_name(icon_name)
            icon.set_pixel_size(16)
            if color_key:
                icon.add_css_class(f"cat-fg-{color_key}")
            title = Gtk.Label(label=category or "Uncategorized")
            title.add_css_class("category-section-title")
            title.set_tooltip_text(
                f"Drop clips here or click to filter {category or 'Uncategorized'}"
            )
            count_label = Gtk.Label(
                label=f"{len(group_clips)} clip"
                + ("" if len(group_clips) == 1 else "s")
            )
            count_label.add_css_class("category-section-count")
            header.append(icon)
            header.append(title)
            header.append(count_label)
            header._section_category = category
            header._section_title = title
            header._section_icon = icon
            click = Gtk.GestureClick()
            click.set_button(1)
            click.connect(
                "released",
                lambda _g, _n, _x, _y, cat=category: self._select_category(cat),
            )
            header.add_controller(click)
            if category == "" or category in self._categories:
                self._attach_category_drop_target(header, category)
            section.append(header)

            flow = self._make_clip_flow()
            expected_color = color_key if category else ""
            for clip in group_clips:
                key = clip.cache_key()
                reused = reusable_cards.pop(key, None)
                if reused is not None and (
                    reused.clip.category != clip.category
                    or reused.category_color_key != expected_color
                ):
                    reused = None
                if reused is not None:
                    try:
                        old_parent = reused.child.get_parent()
                        if old_parent is not None:
                            old_parent.remove(reused.child)
                    except Exception:
                        reused = None
                if reused is not None:
                    card = reused
                    card.clip = clip
                    card.set_selected(self._is_clip_selected(clip))
                else:
                    card = _ClipCard(self, clip)
                self._cards_by_key[key] = card
                cached = self._meta_cache.get(key)
                if cached is None:
                    known_duration = self._duration_cache.get(key)
                    if known_duration is not None:
                        thumb_path = thumbnail_cache_path(clip)
                        thumb: Optional[Path] = None
                        try:
                            if thumb_path.is_file() and thumb_path.stat().st_size > 0:
                                thumb = thumb_path
                        except OSError:
                            thumb = None
                        cached = (known_duration, thumb)
                        self._meta_cache[key] = cached
                is_reused = reused is not None
                tech = self._video_meta_cache.get(key)
                if cached is not None:
                    if not is_reused or card.picture is None or tech is not None:
                        card.set_meta(cached[0], cached[1], tech)
                    if cached[0] is None or cached[1] is None or tech is None:
                        self._schedule_meta_job(clip, key)
                elif not is_reused or card.picture is None or tech is None:
                    self._schedule_meta_job(clip, key)
                flow.insert(card.child, -1)
                card.reveal()
                delay_index += 1
            section.append(flow)
            self._sections_box.append(section)
            self._section_headers[category] = header
            self._section_flows[category] = flow
        self._sync_favorite_cards()
        if preserve_scroll and scroll_value > 0:
            GLib.idle_add(self._restore_scroll_position, scroll_value)

    def _restore_scroll_position(self, value: float) -> bool:
        if self._closed:
            return False
        try:
            adjustment = self._clips_scroller.get_vadjustment()
        except Exception:
            return False
        upper = float(adjustment.get_upper())
        page = float(adjustment.get_page_size())
        adjustment.set_value(max(0.0, min(float(value), max(0.0, upper - page))))
        return False

    def _reveal_card(self, card: _ClipCard) -> bool:
        if not self._closed and self._cards_by_key.get(card.clip.cache_key()) is card:
            card.reveal()
        return GLib.SOURCE_REMOVE

    def _schedule_meta_job(self, clip: Clip, key: tuple[str, int, int]) -> None:
        if key in self._pending_jobs:
            return
        self._pending_jobs.add(key)

        def worker() -> None:
            try:
                with self._thumb_sem:
                    if self._closed:
                        return
                    known = self._meta_cache.get(key)
                    duration: Optional[float] = None
                    thumb: Optional[Path] = None
                    if known is not None:
                        duration = known[0]
                        thumb = known[1]
                    if duration is None:
                        cached_duration = self._duration_cache.get(key)
                        if cached_duration is not None:
                            duration = float(cached_duration)
                    thumb_path = thumbnail_cache_path(clip)
                    if thumb is None:
                        try:
                            if thumb_path.exists() and thumb_path.stat().st_size > 0:
                                thumb = thumb_path
                        except OSError:
                            thumb = None
                    if thumb is None and not self._closed:
                        # Thumbnail first so the card gets a picture immediately;
                        # probing metadata can happen while the user already sees it.
                        thumb = generate_thumbnail(clip.path, thumb_path, duration)
                    if self._closed:
                        return
                    if thumb is not None:
                        self._meta_cache[key] = (duration, thumb)
                        if duration is None:
                            self._post(self._meta_ready, key)
                    tech = self._video_meta_cache.get(key)
                    if duration is None or tech is None:
                        info = probe_clip_info(clip.path)
                        if duration is None:
                            duration = info.get("duration")
                            if duration is not None:
                                try:
                                    duration = float(duration)
                                except (TypeError, ValueError):
                                    duration = None
                        if tech is None:
                            tech = info
                            self._video_meta_cache[key] = tech
                    if self._closed:
                        return
                    self._meta_cache[key] = (duration, thumb)
                self._post(self._meta_ready, key)
            except Exception as exc:  # noqa: BLE001
                _log_gui(f"Metadata job failed for {clip.name}: {exc!r}")
            finally:
                self._pending_jobs.discard(key)

        threading.Thread(target=worker, daemon=True, name="bm-meta").start()

    def _meta_ready(self, key: tuple[str, int, int]) -> None:
        meta = self._meta_cache.get(key)
        if meta is not None and meta[0] is not None:
            known = self._duration_cache.get(key)
            if known is None or abs(known - float(meta[0])) > 0.001:
                self._duration_cache[key] = float(meta[0])
                self._schedule_duration_save()
                if self._sort_mode in ("longest", "shortest"):
                    self._schedule_duration_sort_refresh()
        card = self._cards_by_key.get(key)
        if meta is None or card is None:
            return
        card.set_meta(meta[0], meta[1], self._video_meta_cache.get(key))

    def _schedule_duration_sort_refresh(self) -> None:
        if self._duration_sort_refresh_id or self._closed:
            return
        self._duration_sort_refresh_id = GLib.timeout_add(
            250, self._duration_sort_refresh_now
        )

    def _duration_sort_refresh_now(self) -> bool:
        self._duration_sort_refresh_id = 0
        if not self._closed:
            self._refresh_clips(force=True)
        return GLib.SOURCE_REMOVE

    def _texture_for(self, thumb: Path) -> Optional[Gdk.Texture]:
        key = str(thumb)
        cached = self._texture_cache.get(key)
        if cached is not None:
            return cached
        try:
            texture = Gdk.Texture.new_from_filename(key)
        except (GLib.Error, OSError) as exc:
            _log_gui(f"Could not load thumbnail {thumb}: {exc}")
            return None
        if len(self._texture_cache) >= 512:
            try:
                self._texture_cache.pop(next(iter(self._texture_cache)))
            except (StopIteration, KeyError):
                pass
        self._texture_cache[key] = texture
        return texture

    def _schedule_duration_save(self) -> None:
        if self._duration_save_id or self._closed:
            return
        try:
            self._duration_save_id = GLib.timeout_add(
                900, self._save_duration_cache_now
            )
        except Exception:
            self._duration_save_id = 0

    def _save_duration_cache_now(self) -> bool:
        self._duration_save_id = 0
        if not self._closed:
            save_duration_cache(self._duration_cache)
        return GLib.SOURCE_REMOVE

    def _remove_cached_files(self, clip: Clip) -> None:
        thumb = thumbnail_cache_path(clip)
        try:
            thumb.unlink()
        except OSError:
            pass
        self._texture_cache.pop(str(thumb), None)
        stale = [k for k in self._meta_cache if k[0] == str(clip.path)]
        for key in stale:
            self._meta_cache.pop(key, None)
            self._video_meta_cache.pop(key, None)
            self._duration_cache.pop(key, None)
        if stale:
            self._schedule_duration_save()

    # ----------------------------------------------------------- categories
    def _set_dialog(self, dialog: Adw.Window) -> None:
        if self._dialog_win is not None:
            try:
                self._dialog_win.close()
            except Exception:
                pass
        self._dialog_win = dialog

        def on_close(dlg: Gtk.Window, *_args: Any) -> bool:
            if self._dialog_win is dlg:
                self._dialog_win = None
            return False

        dialog.connect("close-request", on_close)
        dialog.present()

    def _prompt_new_category(self, then_move_clip: Optional[Clip] = None) -> None:
        dialog = Adw.Window()
        dialog.add_css_class("app-window")
        dialog.set_title("New category")
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        dialog.set_default_size(440, -1)
        dialog.set_resizable(False)

        header = Adw.HeaderBar()
        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda *_: dialog.close())
        header.pack_start(cancel_btn)
        create_btn = Gtk.Button(label="Create")
        create_btn.add_css_class("suggested-action")
        header.pack_end(create_btn)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        entry_list = Gtk.ListBox()
        entry_list.add_css_class("boxed-list")
        entry_list.set_selection_mode(Gtk.SelectionMode.NONE)
        entry = Adw.EntryRow()
        entry.set_title("Category name")
        entry.set_show_apply_button(False)
        entry_list.append(entry)
        color_combo = Adw.ComboRow()
        color_combo.set_title("Color")
        color_combo.set_model(
            Gtk.StringList.new(
                [label for _key, label, _hex in categories.CATEGORY_COLORS]
            )
        )
        color_combo.set_selected(0)
        entry_list.append(color_combo)
        icon_combo = Adw.ComboRow()
        icon_combo.set_title("Icon")
        icon_combo.set_model(
            Gtk.StringList.new(
                [label for _key, label, _icon in categories.CATEGORY_ICONS]
            )
        )
        icon_combo.set_selected(0)
        entry_list.append(icon_combo)
        box.append(entry_list)
        hint = Gtk.Label(
            label=(
                "Categories are folders inside clips/. After creating one, use "
                "Move, drag clips onto its chip, or use Style to change its "
                "color and icon."
            )
        )
        hint.set_xalign(0.0)
        hint.set_wrap(True)
        hint.add_css_class("dim")
        box.append(hint)
        error_label = Gtk.Label()
        error_label.add_css_class("dialog-error")
        error_label.set_xalign(0.0)
        error_label.set_wrap(True)
        error_label.set_visible(False)
        box.append(error_label)

        def do_create(*_args: Any) -> None:
            try:
                name = categories.create_category(entry.get_text())
            except (ValueError, FileExistsError, OSError) as exc:
                error_label.set_label(str(exc))
                error_label.set_visible(True)
                entry.grab_focus()
                return
            color_idx = int(color_combo.get_selected())
            icon_idx = int(icon_combo.get_selected())
            color_key = (
                categories.CATEGORY_COLORS[color_idx][0]
                if 0 <= color_idx < len(categories.CATEGORY_COLORS)
                else categories.DEFAULT_CATEGORY_COLOR
            )
            icon_key = (
                categories.CATEGORY_ICONS[icon_idx][0]
                if 0 <= icon_idx < len(categories.CATEGORY_ICONS)
                else categories.DEFAULT_CATEGORY_ICON
            )
            style_ok, style_err = self._save_category_style(
                name, color_key, icon_key
            )
            if self._dialog_win is dialog:
                self._dialog_win = None
            dialog.close()
            if then_move_clip is not None:
                self._active_category = name
                self._move_clip_to(then_move_clip, name)
            else:
                self._active_category = name
                if not style_ok:
                    self._toast(
                        f"Category created, but style was not saved: {style_err}",
                        5000,
                    )
                else:
                    self._toast(f"Category created — {name}", 3000)
                self._refresh_clips(force=True)

        create_btn.connect("clicked", do_create)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(box)
        dialog.set_content(toolbar)
        self._set_dialog(dialog)
        entry.grab_focus()

    def _prune_category_cache(self, category_name: str) -> None:
        prefix = str(paths.CLIPS_DIR / category_name) + os.sep
        for key in list(self._meta_cache):
            if key[0].startswith(prefix):
                self._meta_cache.pop(key, None)
                self._video_meta_cache.pop(key, None)
        duration_pruned = False
        for key in list(self._duration_cache):
            if key[0].startswith(prefix):
                self._duration_cache.pop(key, None)
                duration_pruned = True
        if duration_pruned:
            self._schedule_duration_save()

    def _save_category_style(
        self, name: str, color: str, icon: str
    ) -> tuple[bool, str]:
        try:
            ok = categories.set_category_meta(name, color, icon)
        except ValueError as exc:
            return False, str(exc)
        if not ok:
            return False, "Could not save category style"
        if color or icon:
            entry: dict[str, str] = {}
            if color:
                entry["color"] = color
            if icon:
                entry["icon"] = icon
            self._category_meta[name] = entry
        else:
            self._category_meta.pop(name, None)
        return True, ""

    def _prompt_style_category(self) -> None:
        name = self._active_category
        if name not in self._categories:
            self._toast("Select a category first to style it", 3000)
            return
        current_color, current_icon = categories.category_style(
            self._category_meta, name
        )
        dialog = Adw.Window()
        dialog.add_css_class("app-window")
        dialog.set_title("Category style")
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        dialog.set_default_size(440, -1)
        dialog.set_resizable(False)

        header = Adw.HeaderBar()
        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda *_: dialog.close())
        header.pack_start(cancel_btn)
        save_btn = Gtk.Button(label="Save")
        save_btn.add_css_class("suggested-action")
        header.pack_end(save_btn)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        row_list = Gtk.ListBox()
        row_list.add_css_class("boxed-list")
        row_list.set_selection_mode(Gtk.SelectionMode.NONE)
        color_combo = Adw.ComboRow()
        color_combo.set_title("Color")
        color_combo.set_model(
            Gtk.StringList.new(
                [label for _key, label, _hex in categories.CATEGORY_COLORS]
            )
        )
        color_keys = [key for key, _label, _hex in categories.CATEGORY_COLORS]
        color_combo.set_selected(
            color_keys.index(current_color) if current_color in color_keys else 0
        )
        row_list.append(color_combo)
        icon_combo = Adw.ComboRow()
        icon_combo.set_title("Icon")
        icon_combo.set_model(
            Gtk.StringList.new(
                [label for _key, label, _icon in categories.CATEGORY_ICONS]
            )
        )
        icon_keys = [key for key, _label, _icon in categories.CATEGORY_ICONS]
        icon_combo.set_selected(
            icon_keys.index(current_icon) if current_icon in icon_keys else 0
        )
        row_list.append(icon_combo)
        box.append(row_list)
        hint = Gtk.Label(
            label=(
                "The color and icon appear on the category chip and on clip "
                "badges for clips in this category."
            )
        )
        hint.set_xalign(0.0)
        hint.set_wrap(True)
        hint.add_css_class("dim")
        box.append(hint)
        error_label = Gtk.Label()
        error_label.add_css_class("dialog-error")
        error_label.set_xalign(0.0)
        error_label.set_wrap(True)
        error_label.set_visible(False)
        box.append(error_label)

        def do_save(*_args: Any) -> None:
            color_idx = int(color_combo.get_selected())
            icon_idx = int(icon_combo.get_selected())
            color_key = (
                color_keys[color_idx] if 0 <= color_idx < len(color_keys) else "blue"
            )
            icon_key = (
                icon_keys[icon_idx] if 0 <= icon_idx < len(icon_keys) else "folder"
            )
            ok, err = self._save_category_style(name, color_key, icon_key)
            if not ok:
                error_label.set_label(err)
                error_label.set_visible(True)
                return
            if self._dialog_win is dialog:
                self._dialog_win = None
            dialog.close()
            self._toast(f"Updated style for {name}", 3000)
            self._refresh_clips(force=True)

        save_btn.connect("clicked", do_save)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(box)
        dialog.set_content(toolbar)
        self._set_dialog(dialog)

    def _prompt_rename_category(self) -> None:
        old_name = self._active_category
        if old_name not in self._categories:
            self._toast("Select a category first to rename it", 3000)
            return
        dialog = Adw.Window()
        dialog.add_css_class("app-window")
        dialog.set_title("Rename category")
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        dialog.set_default_size(440, -1)
        dialog.set_resizable(False)

        header = Adw.HeaderBar()
        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda *_: dialog.close())
        header.pack_start(cancel_btn)
        rename_btn = Gtk.Button(label="Rename")
        rename_btn.add_css_class("suggested-action")
        header.pack_end(rename_btn)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        entry_list = Gtk.ListBox()
        entry_list.add_css_class("boxed-list")
        entry_list.set_selection_mode(Gtk.SelectionMode.NONE)
        entry = Adw.EntryRow()
        entry.set_title("Category name")
        entry.set_text(old_name)
        entry.set_show_apply_button(False)
        entry_list.append(entry)
        box.append(entry_list)
        hint = Gtk.Label(label="Clips inside this category stay in it; only the category name changes.")
        hint.set_xalign(0.0)
        hint.set_wrap(True)
        hint.add_css_class("dim")
        box.append(hint)
        error_label = Gtk.Label()
        error_label.add_css_class("dialog-error")
        error_label.set_xalign(0.0)
        error_label.set_wrap(True)
        error_label.set_visible(False)
        box.append(error_label)

        def do_rename(*_args: Any) -> None:
            ok, err = self._rename_category(old_name, entry.get_text())
            if not ok:
                error_label.set_label(err)
                error_label.set_visible(True)
                entry.grab_focus()
                return
            if self._dialog_win is dialog:
                self._dialog_win = None
            dialog.close()

        rename_btn.connect("clicked", do_rename)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(box)
        dialog.set_content(toolbar)
        self._set_dialog(dialog)
        entry.grab_focus()

    def _rename_category(self, old_name: str, new_name: str) -> tuple[bool, str]:
        try:
            renamed = categories.rename_category(old_name, new_name)
        except (ValueError, FileNotFoundError, FileExistsError, OSError) as exc:
            return False, str(exc)
        if not categories.rename_category_meta(old_name, renamed):
            _log_gui(f"Could not rename category style for {old_name}")
        old_prefix = old_name + "/"
        remapped = set()
        favs_changed = False
        for key in self._favorites:
            if key.startswith(old_prefix):
                remapped.add(renamed + "/" + key[len(old_prefix):])
                favs_changed = True
            else:
                remapped.add(key)
        if favs_changed:
            self._favorites = remapped
            favorites.save_favorites(self._favorites)
        player_state.remap_prefix_positions(
            paths.CLIPS_DIR / old_name, paths.CLIPS_DIR / renamed
        )
        if self._active_category == old_name:
            self._active_category = renamed
            self._schedule_gallery_state_save()
        self._prune_category_cache(old_name)
        self._toast(f"Renamed category to {renamed}", 3000)
        self._refresh_clips(force=True)
        return True, ""

    def _prompt_delete_category(self) -> None:
        name = self._active_category
        if name not in self._categories:
            self._toast("Select a category first to delete it", 3000)
            return
        count = sum(1 for clip in self._all_clips if clip.category == name)
        dialog = Gtk.AlertDialog()
        dialog.set_message(f"Delete category “{name}”?")
        if count:
            noun = "clip" if count == 1 else "clips"
            dialog.set_detail(
                f"{count} {noun} inside will be moved to Uncategorized. "
                "Clips are not deleted."
            )
        else:
            dialog.set_detail("This empty category will be removed.")
        dialog.set_buttons(["Cancel", "Delete category"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)
        dialog.set_modal(True)
        try:
            dialog.choose(self, None, self._on_delete_category_response, name)
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not show delete dialog: {exc}")

    def _on_delete_category_response(
        self, dialog: Gtk.AlertDialog, result: Gio.AsyncResult, name: str
    ) -> None:
        try:
            response = dialog.choose_finish(result)
        except GLib.Error:
            return
        if response != 1:
            return
        ok, err = self._delete_category(name)
        if not ok:
            self._toast(f"Could not delete category: {err}", 5000)

    def _delete_category(self, name: str) -> tuple[bool, str]:
        old_fav_keys = [k for k in self._favorites if k.startswith(name + "/")]
        try:
            moved_map = categories.delete_category_with_map(name)
        except (ValueError, FileNotFoundError, OSError) as exc:
            return False, str(exc)
        moved = list(moved_map.values())
        player_state.remap_positions(moved_map)
        if not categories.delete_category_meta(name):
            _log_gui(f"Could not remove category style for {name}")
        if old_fav_keys:
            by_old_name = {old_path.name: new_path for old_path, new_path in moved_map.items()}
            for old_key in old_fav_keys:
                old_path = paths.CLIPS_DIR / old_key
                new_path = moved_map.get(old_path) or by_old_name.get(Path(old_key).name)
                if new_path is not None and new_path.exists():
                    self._remap_favorite_key(old_key, favorites.clip_key(new_path))
                else:
                    self._favorites.discard(old_key)
            favorites.save_favorites(self._favorites)
        if self._active_category == name:
            self._active_category = ALL_CATEGORY
            self._schedule_gallery_state_save()
        self._prune_category_cache(name)
        if moved:
            noun = "clip" if len(moved) == 1 else "clips"
            self._toast(
                f"Moved {len(moved)} {noun} to Uncategorized and deleted category {name}",
                4500,
            )
        else:
            self._toast(f"Deleted category {name}", 3000)
        self._refresh_clips(force=True)
        return True, ""

    def _prompt_move_clip(self, clip: Clip) -> None:
        if not clip.path.exists():
            self._toast("Clip file no longer exists")
            self._refresh_clips(force=True)
            return
        dialog = Adw.Window()
        dialog.add_css_class("app-window")
        dialog.set_title("Move clip")
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        dialog.set_default_size(460, 560)

        header = Adw.HeaderBar()
        close_btn = Gtk.Button(label="Close")
        close_btn.connect("clicked", lambda *_: dialog.close())
        header.pack_start(close_btn)

        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup()
        group.set_title("Move to category")
        group.set_description(clip.name)

        destinations: list[str] = [""] + [
            name for name in categories.list_categories() if name != clip.category
        ]
        if clip.category:
            destinations.append(clip.category)

        for dest in destinations:
            row = Adw.ActionRow()
            row.set_title(dest if dest else "Uncategorized")
            if dest == clip.category:
                row.set_subtitle("Current category")
                row.set_activatable(False)
                row.set_sensitive(False)
            else:
                row.set_subtitle("Move here")
                row.set_activatable(True)
                arrow = Gtk.Image.new_from_icon_name("go-next-symbolic")
                arrow.add_css_class("dim")
                row.add_suffix(arrow)
                row.connect(
                    "activated",
                    lambda _row, target=dest, dlg=dialog: self._move_from_dialog(
                        dlg, clip, target
                    ),
                )
            group.add(row)

        new_row = Adw.ActionRow()
        new_row.set_title("New category…")
        new_row.set_subtitle("Create a category and move this clip into it")
        new_row.set_activatable(True)
        plus = Gtk.Image.new_from_icon_name("list-add-symbolic")
        plus.add_css_class("dim")
        new_row.add_suffix(plus)
        new_row.connect(
            "activated",
            lambda _row, dlg=dialog: self._new_category_for_clip(dlg, clip),
        )
        group.add(new_row)

        page.add(group)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(page)
        dialog.set_content(toolbar)
        self._set_dialog(dialog)

    def _move_from_dialog(self, dialog: Adw.Window, clip: Clip, target: str) -> None:
        if self._dialog_win is dialog:
            self._dialog_win = None
        dialog.close()
        self._move_clip_to(clip, target)

    def _new_category_for_clip(self, dialog: Adw.Window, clip: Clip) -> None:
        if self._dialog_win is dialog:
            self._dialog_win = None
        dialog.close()
        self._prompt_new_category(then_move_clip=clip)

    def _move_clip_to(self, clip: Clip, category: str) -> bool:
        old_fav_key = favorites.clip_key(clip.path)
        try:
            new_path = categories.move_clip(clip.path, category or None)
        except (ValueError, FileNotFoundError, FileExistsError, OSError) as exc:
            self._toast(f"Could not move {clip.name}: {exc}", 5000)
            return False
        if new_path != clip.path:
            self._remap_favorite_key(old_fav_key, favorites.clip_key(new_path))
            player_state.move_position(clip.path, new_path)
            self._remove_cached_files(clip)
        dest_label = category or "Uncategorized"
        self._toast(f"Moved {clip.name} to {dest_label}", 3000)
        self._selected_paths.discard(str(clip.path))
        self._update_selection_ui()
        self._refresh_clips(force=True)
        return True

    def _prompt_move_selected(self) -> None:
        clips = self._selected_clips()
        if not clips:
            self._toast("Select one or more clips first", 3000)
            return
        dialog = Adw.Window()
        dialog.add_css_class("app-window")
        dialog.set_title("Move selected clips")
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        dialog.set_default_size(460, 560)

        header = Adw.HeaderBar()
        close_btn = Gtk.Button(label="Close")
        close_btn.connect("clicked", lambda *_: dialog.close())
        header.pack_start(close_btn)

        page = Adw.PreferencesPage()
        group = Adw.PreferencesGroup()
        group.set_title(f"Move {len(clips)} clip" + ("s" if len(clips) != 1 else ""))
        group.set_description("Choose a destination category for the selected clips.")
        destinations = [""] + categories.list_categories()
        for dest in destinations:
            row = Adw.ActionRow()
            row.set_title(dest if dest else "Uncategorized")
            arrow = Gtk.Image.new_from_icon_name("go-next-symbolic")
            arrow.add_css_class("dim")
            row.add_suffix(arrow)
            row.set_activatable(True)
            row.connect(
                "activated",
                lambda _row, target=dest, dlg=dialog: self._move_selected_from_dialog(
                    dlg, target
                ),
            )
            group.add(row)
        page.add(group)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(page)
        dialog.set_content(toolbar)
        self._set_dialog(dialog)

    def _move_selected_from_dialog(self, dialog: Adw.Window, target: str) -> None:
        if self._dialog_win is dialog:
            self._dialog_win = None
        dialog.close()
        self._move_selected_to(target)

    def _move_selected_to(self, category: str) -> None:
        clips = self._selected_clips()
        moved = 0
        failed = 0
        for clip in clips:
            old_fav_key = favorites.clip_key(clip.path)
            try:
                new_path = categories.move_clip(clip.path, category or None)
                if new_path != clip.path:
                    self._remap_favorite_key(old_fav_key, favorites.clip_key(new_path))
                    player_state.move_position(clip.path, new_path)
                    self._remove_cached_files(clip)
                    moved += 1
            except (ValueError, FileNotFoundError, FileExistsError, OSError) as exc:
                failed += 1
                _log_gui(f"Could not move {clip.name}: {exc}")
        self._selected_paths.clear()
        self._update_selection_ui()
        dest_label = category or "Uncategorized"
        if moved:
            self._toast(
                f"Moved {moved} clip{'s' if moved != 1 else ''} to {dest_label}",
                3000,
            )
        if failed:
            self._toast(f"Could not move {failed} clip{'s' if failed != 1 else ''}", 5000)
        if not moved and not failed:
            self._toast("Selected clips are already in that category", 3000)
        self._refresh_clips(force=True)

    # --------------------------------------------------------- clip actions
    # ---------------------------------------------------- drag & drop moves
    def _clips_for_drag(self, clip: Clip) -> list[Clip]:
        if self._is_clip_selected(clip):
            selected = [c for c in self._all_clips if self._is_clip_selected(c)]
            if selected:
                return selected
        return [clip]

    def _clip_drag_payload(self, clip: Clip) -> str:
        clips = self._clips_for_drag(clip)
        return json.dumps({"paths": [str(c.path) for c in clips]})

    def _clip_drag_prepare(self, clip: Clip) -> Gdk.ContentProvider:
        payload = self._clip_drag_payload(clip)
        return Gdk.ContentProvider.new_for_value(GObject.Value(str, payload))

    def _attach_category_drop_target(
        self, widget: Gtk.Widget, category: str
    ) -> None:
        target = Gtk.DropTarget.new(GObject.TYPE_STRING, Gdk.DragAction.MOVE)

        drop_class = (
            "category-chip-drop"
            if widget.has_css_class("category-chip")
            else "category-section-drop"
        )

        def on_enter(_target: Gtk.DropTarget, _x: float, _y: float) -> Gdk.DragAction:
            widget.add_css_class(drop_class)
            return Gdk.DragAction.MOVE

        def on_leave(_target: Gtk.DropTarget) -> None:
            widget.remove_css_class(drop_class)

        def on_drop(
            _target: Gtk.DropTarget, value: str, _x: float, _y: float
        ) -> bool:
            widget.remove_css_class(drop_class)
            return self._handle_clip_drop(category, value)

        target.connect("enter", on_enter)
        target.connect("leave", on_leave)
        target.connect("drop", on_drop)
        widget.add_controller(target)
        try:
            file_target = Gtk.DropTarget.new(Gdk.FileList, Gdk.DragAction.COPY)

            def on_file_drop(_target, value, _x, _y):
                widget.remove_css_class(drop_class)
                paths: list[Path] = []
                try:
                    for item in value.get_files():
                        raw_path = item.get_path() if item is not None else None
                        if raw_path:
                            paths.append(Path(raw_path))
                except Exception:  # noqa: BLE001 - bad drag payload
                    return False
                if not paths:
                    return False
                if category != "" and category not in self._categories:
                    self._toast("That category no longer exists", 3500)
                    return False
                self._start_import_paths(paths, category)
                return True

            file_target.connect("enter", on_enter)
            file_target.connect("leave", on_leave)
            file_target.connect("drop", on_file_drop)
            widget.add_controller(file_target)
        except Exception as exc:  # noqa: BLE001 - older GTK/FileList unavailable
            _log_gui(f"External file drop target unavailable: {exc!r}")

    def _handle_external_drop(self, category: str, payload: str) -> bool:
        paths = paths_from_uri_list(payload)
        if not paths:
            return False
        if category != "" and category not in self._categories:
            self._toast("That category no longer exists", 3500)
            return False
        self._start_import_paths(paths, category)
        return True

    def _handle_clip_drop(self, category: str, payload: object) -> bool:
        if not isinstance(payload, str) or "\x00" in payload or len(payload) > 200000:
            return False
        try:
            data = json.loads(payload)
        except (TypeError, ValueError, json.JSONDecodeError):
            return self._handle_external_drop(category, payload)
        if not isinstance(data, dict):
            # Could be a text/uri-list dropped as plain text.
            return self._handle_external_drop(category, payload)
        paths = data.get("paths")
        if not isinstance(paths, list):
            return False
        clip_map = {str(c.path): c for c in self._all_clips}
        clips: list[Clip] = []
        seen: set[str] = set()
        for raw in paths[:500]:
            if not isinstance(raw, str):
                continue
            clip = clip_map.get(raw)
            if clip is not None and raw not in seen:
                seen.add(raw)
                clips.append(clip)
        if not clips:
            self._toast("Those clips are no longer available", 3500)
            return False
        if category != "" and category not in self._categories:
            self._toast("That category no longer exists", 3500)
            self._refresh_clips(force=True)
            return False
        moved = 0
        failed = 0
        moved_paths: set[str] = set()
        for clip in clips:
            old_fav_key = favorites.clip_key(clip.path)
            try:
                new_path = categories.move_clip(clip.path, category or None)
                if new_path != clip.path:
                    self._remap_favorite_key(
                        old_fav_key, favorites.clip_key(new_path)
                    )
                    player_state.move_position(clip.path, new_path)
                    self._remove_cached_files(clip)
                    moved += 1
                    moved_paths.add(str(clip.path))
            except (ValueError, FileNotFoundError, FileExistsError, OSError) as exc:
                failed += 1
                _log_gui(f"Could not move dropped clip {clip.name}: {exc}")
        self._selected_paths -= moved_paths
        self._update_selection_ui()
        dest_label = category or "Uncategorized"
        if moved:
            self._toast(
                f"Moved {moved} clip{'s' if moved != 1 else ''} to {dest_label}",
                3000,
            )
        if failed:
            self._toast(
                f"Could not move {failed} clip{'s' if failed != 1 else ''}", 5000
            )
        if not moved and not failed:
            self._toast(f"Clips are already in {dest_label}", 3000)
        self._refresh_clips(force=True)
        return True

    def _show_clip_context_menu(self, clip: Clip, anchor: Gtk.Widget) -> None:
        if self._context_popover is not None:
            try:
                self._context_popover.popdown()
            except Exception:
                pass
            self._context_popover = None
        popover = Gtk.Popover()
        try:
            popover.set_parent(anchor)
            popover.set_has_arrow(True)
        except Exception as exc:  # noqa: BLE001
            _log_gui(f"Could not anchor clip context menu: {exc!r}")
            return
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.add_css_class("clip-context-menu")

        def add_item(label: str, callback: Callable[[], Any]) -> None:
            button = Gtk.Button(label=label)
            button.add_css_class("flat")
            button.set_halign(Gtk.Align.FILL)

            def clicked(*_args: Any) -> None:
                try:
                    popover.popdown()
                except Exception:
                    pass
                callback()

            button.connect("clicked", clicked)
            box.append(button)

        add_item("Play", lambda: self._play_clip(clip))
        add_item("Play in external player", lambda: self._play_clip_externally(clip))
        add_item("Trim clip…", lambda: self._prompt_trim_clip(clip))
        add_item("Share (copy MP4 to paste)", lambda: self._share_clip(clip))
        add_item("Open in folder", lambda: self._open_clip_location(clip))
        add_item("Copy path", lambda: self._copy_clip_path(clip))
        add_item("Duplicate clip", lambda: self._duplicate_clip(clip))
        add_item("Rename…", lambda: self._prompt_rename_clip(clip))
        if self._is_favorite(clip):
            add_item("Remove from favorites", lambda: self._set_clip_favorite(clip, False))
        else:
            add_item("Add to favorites", lambda: self._set_clip_favorite(clip, True))
        add_item("Move to category…", lambda: self._prompt_move_clip(clip))
        add_item("Delete…", lambda: self._confirm_delete(clip))
        popover.set_child(box)

        def on_closed(*_args: Any) -> None:
            if self._context_popover is popover:
                self._context_popover = None
            try:
                popover.unparent()
            except Exception:  # noqa: BLE001
                pass

        popover.connect("closed", on_closed)
        self._context_popover = popover
        popover.popup()

    def _open_clip_location(self, clip: Clip) -> None:
        if clip.path.is_file() and desktop.reveal_file_in_file_manager(clip.path):
            return
        try:
            paths.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
            folder = clip.path.parent if clip.path.parent.is_dir() else paths.CLIPS_DIR
            subprocess.Popen(
                ["xdg-open", str(folder)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            self._toast(f"Could not open clip folder: {exc}", 4000)

    def _copy_clip_path(self, clip: Clip) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            self._toast("No display available to copy path", 3000)
            return
        try:
            display.get_clipboard().set(GObject.Value(str, str(clip.path)))
            self._toast("Clip path copied", 2000)
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not copy clip path: {exc}", 4000)

    def _prompt_trim_clip(self, clip: Clip) -> None:
        if not clip.path.exists():
            self._toast("Clip file no longer exists")
            self._refresh_clips(force=True)
            return
        if str(clip.path) in self._trimming_paths:
            self._toast("This clip is already being trimmed", 2500)
            return
        duration: Optional[float] = None
        cached_meta = self._meta_cache.get(clip.cache_key())
        if cached_meta is not None and cached_meta[0] is not None:
            duration = float(cached_meta[0])
        if duration is None:
            for card in self._cards_by_key.values():
                if card.clip.path == clip.path and card.duration is not None:
                    duration = float(card.duration)
                    break
        if duration is None:
            duration = probe_duration(clip.path)
        if duration is None or duration <= trim.MIN_TRIM_SECONDS:
            self._toast("Could not read this clip's duration", 4000)
            return
        duration = float(duration)

        dialog = Adw.Window()
        dialog.add_css_class("app-window")
        dialog.set_title("Trim clip")
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        dialog.set_default_size(500, -1)
        dialog.set_resizable(False)

        header = Adw.HeaderBar()
        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda *_: dialog.close())
        header.pack_start(cancel_btn)
        trim_btn = Gtk.Button(label="Trim")
        trim_btn.add_css_class("suggested-action")
        header.pack_end(trim_btn)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)

        intro = Gtk.Label(
            label=f"{clip.name} · {format_duration(duration)}"
        )
        intro.set_xalign(0.0)
        intro.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        intro.set_tooltip_text(clip.name)
        intro.add_css_class("dim")
        box.append(intro)

        group = Adw.PreferencesGroup()
        group.set_title("Trim range")
        group.set_description(
            "Creates a new MP4 clip in the same folder and keeps the original."
        )
        start_adjustment = Gtk.Adjustment(
            value=0.0,
            lower=0.0,
            upper=max(duration, trim.MIN_TRIM_SECONDS),
            step_increment=0.1,
            page_increment=5.0,
        )
        end_adjustment = Gtk.Adjustment(
            value=duration,
            lower=0.0,
            upper=max(duration, trim.MIN_TRIM_SECONDS),
            step_increment=0.1,
            page_increment=5.0,
        )
        start_row = Adw.SpinRow.new(start_adjustment, 0.1, 2)
        start_row.set_title("Start")
        start_row.set_subtitle("Seconds from the beginning")
        end_row = Adw.SpinRow.new(end_adjustment, 0.1, 2)
        end_row.set_title("End")
        end_row.set_subtitle("Seconds from the beginning")
        group.add(start_row)
        group.add(end_row)
        box.append(group)

        preview = Gtk.Label()
        preview.set_xalign(0.0)
        preview.set_wrap(True)
        preview.add_css_class("dim")
        box.append(preview)

        error_label = Gtk.Label()
        error_label.add_css_class("dialog-error")
        error_label.set_xalign(0.0)
        error_label.set_wrap(True)
        error_label.set_visible(False)
        box.append(error_label)

        def refresh_preview(*_args: Any) -> None:
            try:
                start_val, end_val = trim.validate_trim_range(
                    float(start_row.get_value()),
                    float(end_row.get_value()),
                    duration,
                )
            except trim.TrimError as exc:
                preview.set_label(str(exc))
                return
            preview.set_label(
                f"New clip: {trim.output_name(clip.path)} · "
                f"{format_duration(end_val - start_val)}"
            )

        def do_trim(*_args: Any) -> None:
            ok, err = self._start_trim_clip(
                clip,
                float(start_row.get_value()),
                float(end_row.get_value()),
                duration,
            )
            if not ok:
                error_label.set_label(err)
                error_label.set_visible(True)
                return
            if self._dialog_win is dialog:
                self._dialog_win = None
            dialog.close()

        start_row.connect("notify::value", refresh_preview)
        end_row.connect("notify::value", refresh_preview)
        trim_btn.connect("clicked", do_trim)
        refresh_preview()

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(box)
        dialog.set_content(toolbar)
        self._set_dialog(dialog)
        start_row.grab_focus()

    def _start_trim_clip(
        self,
        clip: Clip,
        start: float,
        end: float,
        duration: Optional[float] = None,
    ) -> tuple[bool, str]:
        key = str(clip.path)
        if key in self._trimming_paths:
            return False, "This clip is already being trimmed."
        try:
            start_f, end_f = trim.validate_trim_range(start, end, duration)
        except trim.TrimError as exc:
            return False, str(exc)
        if not clip.path.is_file():
            self._refresh_clips(force=True)
            return False, "Clip file no longer exists."
        self._trimming_paths.add(key)
        self._toast(f"Trimming {clip.name}…", 3000)

        def worker() -> None:
            result: Optional[Path] = None
            error = ""
            try:
                result = trim.trim_clip(
                    clip.path,
                    start=start_f,
                    end=end_f,
                    duration=duration,
                )
            except Exception as exc:  # noqa: BLE001 - report trim errors
                error = str(exc) or exc.__class__.__name__
            self._post(self._trim_done, key, result, error)

        try:
            threading.Thread(
                target=worker, daemon=True, name="clippiz-trim"
            ).start()
        except Exception as exc:  # noqa: BLE001
            self._trimming_paths.discard(key)
            return False, f"Could not start trim: {exc}"
        return True, ""

    def _trim_done(
        self, key: str, result: Optional[Path], error: str
    ) -> None:
        self._trimming_paths.discard(key)
        if error or result is None:
            self._toast(
                f"Could not trim clip: {error or 'unknown error'}", 6000
            )
            return
        self._toast(f"Trimmed clip saved: {result.name}", 4500)
        self._refresh_clips(force=True)

    def _merge_selected(self) -> None:
        clips = self._selected_clips()
        if len(clips) < 2:
            self._toast("Select at least two clips to merge", 3000)
            return
        if self._merge_active:
            self._toast("A merge is already in progress", 3000)
            return
        missing = [clip for clip in clips if not clip.path.exists()]
        if missing:
            self._toast("Some selected clips no longer exist", 4000)
            self._refresh_clips(force=True)
            return
        self._merge_active = True
        self._update_selection_ui()
        self._toast(f"Merging {len(clips)} clips…", 3500)
        clip_paths = [clip.path for clip in clips]

        def worker() -> None:
            result: Optional[Path] = None
            error = ""
            try:
                result = merge.merge_clips(clip_paths)
            except Exception as exc:  # noqa: BLE001 - report merge errors
                error = str(exc) or exc.__class__.__name__
            self._post(self._merge_done, result, error)

        try:
            threading.Thread(
                target=worker, daemon=True, name="clippiz-merge"
            ).start()
        except Exception as exc:  # noqa: BLE001
            self._merge_active = False
            self._update_selection_ui()
            self._toast(f"Could not start merge: {exc}", 4500)

    def _merge_done(self, result: Optional[Path], error: str) -> None:
        self._merge_active = False
        self._update_selection_ui()
        if error or result is None:
            self._toast(
                f"Could not merge clips: {error or 'unknown error'}", 6000
            )
            return
        self._toast(f"Merged clip saved: {result.name}", 4500)
        self._refresh_clips(force=True)

    def _share_selected(self) -> None:
        clips = self._selected_clips()
        if not clips:
            self._toast("Select one or more clips first", 2500)
            return
        if len(clips) == 1:
            self._share_clip(clips[0])
            return
        missing = [clip for clip in clips if not clip.path.exists()]
        if missing:
            self._toast("Some selected clips no longer exist", 4000)
            self._refresh_clips(force=True)
            return
        keys = [str(clip.path) for clip in clips]
        if any(key in self._sharing_paths for key in keys):
            self._toast("Some selected clips are already being prepared…", 3000)
            return
        self._sharing_paths.update(keys)
        self._toast(f"Preparing {len(clips)} clips as MP4…", 3500)

        def worker() -> None:
            mp4s: list[Path] = []
            error = ""
            try:
                for clip in clips:
                    mp4s.append(share.prepare_mp4_for_paste(clip.path))
            except Exception as exc:  # noqa: BLE001 - report conversion errors
                mp4s = []
                error = str(exc) or exc.__class__.__name__
            GLib.idle_add(self._share_clips_done, keys, mp4s, error)

        try:
            threading.Thread(
                target=worker, daemon=True, name="clippiz-share-many"
            ).start()
        except Exception as exc:  # noqa: BLE001
            self._sharing_paths.difference_update(keys)
            self._toast(f"Could not start MP4 conversion: {exc}", 4500)

    def _share_clips_done(
        self, keys: list[str], mp4s: list[Path], error: str
    ) -> bool:
        self._sharing_paths.difference_update(keys)
        if error or not mp4s:
            self._toast(
                f"Could not prepare clips as MP4: {error or 'unknown error'}",
                6000,
            )
            return False
        self._copy_mp4_to_clipboard(mp4s)
        return False

    def _share_clip(self, clip: Clip) -> None:
        if not clip.path.exists():
            self._toast("Clip file no longer exists")
            self._refresh_clips(force=True)
            return
        key = str(clip.path)
        if key in self._sharing_paths:
            self._toast("MP4 is already being prepared…", 2500)
            return
        if clip.path.suffix.lower() == ".mp4":
            self._copy_mp4_to_clipboard(clip.path)
            return
        self._sharing_paths.add(key)
        self._toast(f"Converting {clip.name} to MP4…", 3000)

        def worker() -> None:
            mp4: Optional[Path] = None
            error = ""
            try:
                mp4 = share.prepare_mp4_for_paste(clip.path)
            except Exception as exc:  # noqa: BLE001 - report conversion errors
                error = str(exc)
            GLib.idle_add(self._share_clip_done, key, mp4, error)

        try:
            threading.Thread(
                target=worker, daemon=True, name="clippiz-share"
            ).start()
        except Exception as exc:  # noqa: BLE001
            self._sharing_paths.discard(key)
            self._toast(f"Could not start MP4 conversion: {exc}", 4500)

    def _share_clip_done(
        self, key: str, mp4: Optional[Path], error: str
    ) -> bool:
        self._sharing_paths.discard(key)
        if error or mp4 is None:
            self._toast(
                f"Could not prepare MP4: {error or 'unknown error'}", 6000
            )
            return False
        self._copy_mp4_to_clipboard(mp4)
        return False

    def _copy_mp4_to_clipboard(self, path: Path | list[Path]) -> bool:
        display = Gdk.Display.get_default()
        if display is None:
            self._toast("No display available to copy the clip", 3500)
            return False
        paths = [path] if isinstance(path, (str, Path)) else list(path)
        if not paths:
            self._toast("No clips selected to share", 3000)
            return False
        try:
            providers = [
                Gdk.ContentProvider.new_for_bytes(
                    mime, GLib.Bytes.new(data)
                )
                for mime, data in share.clipboard_mime_data_many(paths)
            ]
            if not providers:
                raise RuntimeError("no clipboard data was prepared")
            provider = (
                providers[0]
                if len(providers) == 1
                else Gdk.ContentProvider.new_union(providers)
            )
            if not display.get_clipboard().set_content(provider):
                raise RuntimeError("the clipboard rejected the file")
            if len(paths) == 1:
                self._toast("MP4 copied — press Ctrl+V to paste", 4000)
            else:
                self._toast(
                    f"{len(paths)} clips copied — press Ctrl+V to paste", 4000
                )
            return True
        except Exception as exc:  # noqa: BLE001
            _log_gui(f"Could not copy MP4 to clipboard: {exc!r}")
            self._toast(f"Could not copy clip to clipboard: {exc}", 5000)
            return False

    def _prompt_rename_clip(self, clip: Clip) -> None:
        if not clip.path.exists():
            self._toast("Clip file no longer exists")
            self._refresh_clips(force=True)
            return
        dialog = Adw.Window()
        dialog.add_css_class("app-window")
        dialog.set_title("Rename clip")
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        dialog.set_default_size(460, -1)
        dialog.set_resizable(False)

        header = Adw.HeaderBar()
        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda *_: dialog.close())
        header.pack_start(cancel_btn)
        rename_btn = Gtk.Button(label="Rename")
        rename_btn.add_css_class("suggested-action")
        header.pack_end(rename_btn)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        entry_list = Gtk.ListBox()
        entry_list.add_css_class("boxed-list")
        entry_list.set_selection_mode(Gtk.SelectionMode.NONE)
        entry = Adw.EntryRow()
        entry.set_title("Clip filename")
        entry.set_text(clip.name)
        entry.set_show_apply_button(False)
        entry_list.append(entry)
        box.append(entry_list)
        hint = Gtk.Label(
            label=(
                "The clip stays in the same category folder. Supported extensions: "
                + ", ".join(CLIP_EXTENSIONS)
            )
        )
        hint.set_xalign(0.0)
        hint.set_wrap(True)
        hint.add_css_class("dim")
        box.append(hint)
        error_label = Gtk.Label()
        error_label.add_css_class("dialog-error")
        error_label.set_xalign(0.0)
        error_label.set_wrap(True)
        error_label.set_visible(False)
        box.append(error_label)

        def do_rename(*_args: Any) -> None:
            ok, err = self._rename_clip(clip, entry.get_text())
            if not ok:
                error_label.set_label(err)
                error_label.set_visible(True)
                entry.grab_focus()
                return
            if self._dialog_win is dialog:
                self._dialog_win = None
            dialog.close()

        rename_btn.connect("clicked", do_rename)
        entry.connect("activate", do_rename)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(box)
        dialog.set_content(toolbar)
        self._set_dialog(dialog)
        entry.grab_focus()

    def _rename_clip(self, clip: Clip, new_name: str) -> tuple[bool, str]:
        try:
            cleaned = normalize_clip_filename(new_name, clip.name)
        except ValueError as exc:
            return False, str(exc)
        old_fav_key = favorites.clip_key(clip.path)
        old_path = clip.path
        if old_path.with_name(cleaned) == old_path:
            return True, ""
        try:
            target = safe_fs.rename_no_replace(old_path, cleaned)
        except FileExistsError:
            return False, f"A clip named “{cleaned}” already exists here."
        except (OSError, ValueError) as exc:
            return False, str(exc)
        self._remap_favorite_key(old_fav_key, favorites.clip_key(target))
        player_state.move_position(old_path, target)
        self._remove_cached_files(clip)
        self._selected_paths.discard(str(old_path))
        self._toast(f"Renamed clip to {cleaned}", 3000)
        self._refresh_clips(force=True)
        return True, ""

    def _play_latest_clip(self) -> None:
        if not getattr(self, "_all_clips", []):
            self._toast("Save a clip first, then click here to play it", 3000)
            return
        self._play_clip(self._all_clips[0])

    def _duplicate_clip(self, clip: Clip) -> Optional[Path]:
        if not clip.path.is_file() or clip.path.is_symlink():
            self._toast("Clip file no longer exists", 3500)
            self._refresh_clips(force=True)
            return None
        try:
            target = safe_fs.copy_no_replace(clip.path, clip.path.parent)
        except (OSError, ValueError) as exc:
            self._toast(f"Could not duplicate {clip.name}: {exc}", 5000)
            return None
        self._toast(f"Duplicated clip as {target.name}", 3000)
        self._refresh_clips(force=True)
        return target

    def _play_clip(self, clip: Clip) -> None:
        if not clip.path.exists():
            self._toast("Clip file no longer exists")
            self._refresh_clips(force=True)
            return
        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            if self._player_win is not None:
                try:
                    self._player_win.close()
                except Exception:
                    pass
                self._player_win = None
            try:
                from .player import PlayerWindow

                win = PlayerWindow(clip.path, clip.name, parent=self)
                self._player_win = win

                def on_player_close(*_args: Any) -> bool:
                    if self._player_win is win:
                        self._player_win = None
                    return False

                win.connect("close-request", on_player_close)
                win.present()
                return
            except Exception as exc:  # noqa: BLE001 - fall back to external player
                self._player_win = None
                _log_gui(f"Could not open built-in player: {exc!r}")
                self._toast(f"Built-in player unavailable: {exc}", 5000)
        self._play_clip_externally(clip)

    def _play_clip_externally(self, clip: Clip) -> None:
        cmd = desktop.external_player_command(clip.path, clip.name)
        if cmd is None:
            self._toast("No video player found (ffplay or mpv is needed)")
            return
        try:
            paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
            log_fh = open(paths.LOG_DIR / "ffplay.log", "ab", buffering=0)
        except OSError:
            log_fh = None
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=log_fh if log_fh is not None else subprocess.DEVNULL,
                stderr=subprocess.STDOUT if log_fh is not None else subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            self._toast(f"Could not start player: {exc}")
            return
        finally:
            if log_fh is not None:
                try:
                    log_fh.close()
                except OSError:
                    pass
        self._toast(f"Playing {clip.name}", 2000)

        def watch() -> None:
            try:
                rc = proc.wait()
            except OSError:
                return
            if rc not in (0, None) and not self._closed:
                self._post(
                    self._toast,
                    f"Player exited with code {rc} (see logs/ffplay.log)",
                    4000,
                )

        threading.Thread(target=watch, daemon=True, name="bm-ffplay-watch").start()

    def _prompt_import_clips(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Import video clips")
        dialog.set_modal(True)
        video_filter = Gtk.FileFilter()
        video_filter.set_name("Video clips (MP4, MKV, MOV, WebM)")
        for pattern in ("*.mp4", "*.MP4", "*.mkv", "*.MKV", "*.mov", "*.MOV", "*.webm", "*.WEBM"):
            video_filter.add_pattern(pattern)
        try:
            filters = Gio.ListStore.new(Gtk.FileFilter)
            filters.append(video_filter)
            dialog.set_filters(filters)
            dialog.set_default_filter(video_filter)
        except Exception:
            pass
        try:
            dialog.open_multiple(self, None, self._on_import_dialog_done)
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not open import dialog: {exc}", 5000)

    def _on_import_dialog_done(
        self, dialog: Gtk.FileDialog, result: Gio.AsyncResult
    ) -> None:
        try:
            files = dialog.open_multiple_finish(result)
        except GLib.Error:
            return
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not import clips: {exc}", 5000)
            return
        paths: list[Path] = []
        for index in range(files.get_n_items()):
            item = files.get_item(index)
            raw = item.get_path() if item is not None else None
            if raw:
                paths.append(Path(raw))
        if not paths:
            return
        self._start_import_paths(paths)

    def _start_import_paths(self, paths: list[Path], category: Optional[str] = None) -> None:
        target_category = (
            category
            if category is not None
            else (self._active_category if self._active_category in self._categories else "")
        )
        self._toast(f"Importing {len(paths)} clip(s)…", 2500)

        def worker() -> None:
            imported, errors = self._import_paths(paths, target_category)
            self._post(self._import_done, imported, errors)

        threading.Thread(target=worker, daemon=True, name="bm-import-clips").start()

    def _import_paths(
        self, paths: list[Path], category: str = ""
    ) -> tuple[list[Path], list[str]]:
        imported: list[Path] = []
        errors: list[str] = []
        for source in paths:
            try:
                imported.append(categories.import_clip(source, category or None))
            except (ValueError, FileNotFoundError, FileExistsError, OSError) as exc:
                errors.append(f"{source.name}: {exc}")
        return imported, errors

    def _import_done(self, imported: list[Path], errors: list[str]) -> None:
        if imported:
            noun = "clip" if len(imported) == 1 else "clips"
            self._toast(f"Imported {len(imported)} {noun}", 4000)
            self._refresh_clips(force=True)
        if errors:
            self._toast(f"Could not import {len(errors)} file(s): {errors[0]}", 6000)

    def _open_clips_folder(self) -> None:
        try:
            paths.CLIPS_DIR.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(
                ["xdg-open", str(paths.CLIPS_DIR)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            self._toast(f"Could not open clips folder: {exc}")

    def _confirm_delete(self, clip: Clip) -> None:
        dialog = Gtk.AlertDialog()
        dialog.set_message("Delete clip?")
        dialog.set_detail(f"{clip.name} will be moved to Trash (restorable).")
        dialog.set_buttons(["Cancel", "Delete"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)
        dialog.set_modal(True)
        try:
            dialog.choose(self, None, self._on_delete_response, clip)
        except Exception as exc:
            self._toast(f"Could not show delete dialog: {exc}")

    def _on_delete_response(
        self, dialog: Gtk.AlertDialog, result: Gio.AsyncResult, clip: Clip
    ) -> None:
        try:
            response = dialog.choose_finish(result)
        except GLib.Error:
            return
        if response != 1:
            return
        fav_key = favorites.clip_key(clip.path)
        if clip.path.exists():
            if trash.move_clip_to_trash(clip.path) is None:
                self._toast(f"Could not move {clip.name} to Trash", 5000)
                return
        self._remove_favorite_key(fav_key)
        player_state.clear_position(clip.path)
        self._remove_cached_files(clip)
        self._toast(f"Moved {clip.name} to Trash")
        self._selected_paths.discard(str(clip.path))
        self._update_selection_ui()
        self._refresh_clips(force=True)

    def _confirm_delete_selected(self) -> None:
        clips = self._selected_clips()
        if not clips:
            self._toast("Select one or more clips first", 3000)
            return
        dialog = Gtk.AlertDialog()
        noun = "clip" if len(clips) == 1 else "clips"
        dialog.set_message(f"Delete {len(clips)} {noun}?")
        names = [clip.name for clip in clips[:5]]
        detail = ", ".join(names)
        if len(clips) > 5:
            detail += f" and {len(clips) - 5} more"
        dialog.set_detail(f"{detail} will be moved to Trash (restorable).")
        dialog.set_buttons(["Cancel", "Delete"])
        dialog.set_cancel_button(0)
        dialog.set_default_button(0)
        dialog.set_modal(True)
        try:
            dialog.choose(
                self,
                None,
                self._on_delete_selected_response,
                [str(clip.path) for clip in clips],
            )
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not show delete dialog: {exc}")

    def _on_delete_selected_response(
        self, dialog: Gtk.AlertDialog, result: Gio.AsyncResult, clip_paths: list[str]
    ) -> None:
        try:
            response = dialog.choose_finish(result)
        except GLib.Error:
            return
        if response != 1:
            return
        by_path = {str(clip.path): clip for clip in self._all_clips}
        deleted = 0
        failed = 0
        for raw in clip_paths:
            candidate = Path(raw)
            if not candidate.exists():
                continue
            if trash.move_clip_to_trash(candidate) is None:
                failed += 1
                continue
            self._remove_favorite_key(favorites.clip_key(candidate))
            player_state.clear_position(candidate)
            clip = by_path.get(raw)
            if clip is not None:
                self._remove_cached_files(clip)
            deleted += 1
        self._selected_paths.clear()
        self._update_selection_ui()
        if deleted:
            self._toast(
                f"Moved {deleted} clip{'s' if deleted != 1 else ''} to Trash", 4000
            )
        if failed:
            self._toast(f"Could not delete {failed} clip{'s' if failed != 1 else ''}", 5000)
        self._refresh_clips(force=True)

    # --------------------------------------------------------------- saving
    def _on_save(self) -> None:
        if self._saving:
            return
        self._saving = True
        self._sync_busy()
        status_at_click = self._status

        def worker() -> None:
            error: Optional[str] = None
            clip: Optional[dict] = None
            try:
                status = status_at_click
                if status is None:
                    if NO_AUTOSTART:
                        raise client.DaemonUnavailable("Capture daemon is not running")
                    status = client.ensure_daemon(wait=10.0)
                    self._post(self._apply_status, status, None)
                clip = client.request("save", None, timeout=240.0)
            except Exception as exc:  # noqa: BLE001 - surfaced to the user
                error = str(exc) or exc.__class__.__name__
            self._post(self._save_done, clip, error)

        threading.Thread(target=worker, daemon=True, name="bm-save").start()

    def _save_done(self, clip: Optional[dict], error: Optional[str]) -> None:
        self._saving = False
        self._sync_busy()
        if error:
            self._toast(f"Clip not saved: {error}", 6000)
        else:
            name = ""
            if isinstance(clip, dict):
                name = str(clip.get("filename") or "")
                if not name and clip.get("path"):
                    name = Path(str(clip["path"])).name
            self._toast(f"Clip saved — {name}" if name else "Clip saved", 4000)
            if isinstance(clip, dict) and clip.get("path"):
                try:
                    saved_at = float(clip.get("saved_at") or 0)
                except (TypeError, ValueError):
                    saved_at = 0.0
                self._last_clip_marker = (str(clip["path"]), saved_at)
            self._refresh_clips(force=True)
        self._poll_wake.set()

    def _sync_busy(self) -> None:
        status_saving = bool(self._status and self._status.get("save_in_progress"))
        busy = self._saving or status_saving
        stopped = bool(self._status and self._status.get("state") == "stopped")
        try:
            self._save_btn.set_sensitive(not busy and not self._stopping and not stopped)
            self._save_label.set_label("Saving…" if busy else "Save Clip")
            capture_starting = bool(
                self._status and self._status.get("state") == "starting"
            )
            show_spinner = (
                busy or self._retrying or self._stopping or capture_starting
            )
            self._spinner.set_visible(show_spinner)
            if show_spinner:
                self._spinner.start()
            else:
                self._spinner.stop()
        except Exception:
            pass

    # --------------------------------------------------------------- status
    def _poll_loop(self) -> None:
        first = True
        boot_error: Optional[str] = None
        while not self._closed:
            status = client.daemon_status(timeout=0.5)
            if first:
                first = False
                if status is None and not NO_AUTOSTART:
                    try:
                        # Opening the gallery starts the background daemon
                        # (tray/hotkey service) but never starts recording by
                        # itself; the user presses Start capture when ready.
                        status = client.ensure_daemon(wait=12.0, start_capture=False)
                    except Exception as exc:  # noqa: BLE001
                        boot_error = str(exc)
                        status = None
            if self._closed:
                break
            self._post(self._apply_status, status, boot_error if status is None else None)
            boot_error = None
            self._poll_wake.wait(0.4)
            self._poll_wake.clear()

    def _apply_status(
        self,
        status: Optional[dict],
        error: Optional[str] = None,
        initial: bool = False,
    ) -> None:
        self._status = status
        self._status_error = error
        dot = self._dot
        status_bar = self._status_bar
        for css in ("running", "starting", "error", "stopped", "offline"):
            dot.remove_css_class(css)
            status_bar.remove_css_class(css)

        if status is None:
            visual_state = "starting" if initial else "offline"
            dot.add_css_class(visual_state)
            status_bar.add_css_class(visual_state)
            if initial:
                message = "Starting capture service…"
            elif error:
                message = f"Capture service error: {error}"
            else:
                message = "Capture service is not running"
            self._status_label.set_label(message)
            self._status_label.set_tooltip_text(message)
            self._stop_btn.set_visible(False)
            if not initial:
                self._retry_btn.set_label("Start capture")
                self._retry_btn.set_visible(True)
                self._retry_btn.set_sensitive(not self._retrying)
            else:
                self._retry_btn.set_visible(False)
            self._sync_busy()
            return

        state = str(status.get("state") or "unknown")
        msg = str(status.get("message") or "")
        last_error = str(status.get("last_error") or "")
        tooltip = ""

        # Keep config in sync if it was changed externally (e.g. CLI reload).
        try:
            sync_keys = (
                "hotkey",
                "buffer_seconds",
                "fps",
                "encoder",
                "codec",
                "capture_mode",
                "capture_window_id",
                "capture_window_app_id",
                "capture_window_title",
            )
            if any(
                status.get(key) is not None and status.get(key) != self._cfg.get(key)
                for key in sync_keys
            ):
                self._cfg = config.load_config()
                self._update_cfg_dependent_ui()
                self._refresh_hotkey_banner()
        except Exception:
            pass

        # Refresh the grid as soon as the daemon reports a newly saved clip
        # (hotkey/tray saves) instead of waiting for the next directory tick.
        try:
            last_clip = status.get("last_clip")
            if isinstance(last_clip, dict) and last_clip.get("path"):
                marker = (
                    str(last_clip.get("path") or ""),
                    float(last_clip.get("saved_at") or 0),
                )
                previous = self._last_clip_marker
                self._last_clip_marker = marker
                if previous is not None and marker != previous:
                    self._refresh_clips(force=True)
                elif previous is None and self._clips_loaded:
                    known = {str(c.path) for c in self._all_clips}
                    if marker[0] not in known:
                        self._refresh_clips(force=True)
        except Exception as exc:  # noqa: BLE001
            _log_gui(f"Last-clip status handling failed: {exc!r}")

        if state == "running":
            dot.add_css_class("running")
            status_bar.add_css_class("running")
            uptime = format_uptime(status.get("uptime"))
            encoder = status.get("encoder") or self._cfg.get("encoder")
            codec = status.get("codec") or self._cfg.get("codec")
            buffer_seconds = status.get("buffer_seconds") or self._cfg.get("buffer_seconds")
            fps = status.get("fps") or self._cfg.get("fps")
            source_display = self._capture_source_display(status)
            message = (
                f"Capturing — {source_display} · {uptime} · "
                f"{buffer_seconds}s buffer · {fps} fps · {encoder}/{codec}"
            )
            if status.get("save_in_progress"):
                message += " · saving clip…"
            self._stop_btn.set_visible(True)
            self._stop_btn.set_sensitive(
                not self._stopping and not status.get("save_in_progress")
            )
            self._retry_btn.set_visible(False)
        elif state == "starting":
            dot.add_css_class("starting")
            status_bar.add_css_class("starting")
            message = msg or "Starting capture…"
            self._stop_btn.set_visible(True)
            self._stop_btn.set_sensitive(
                not self._stopping and not status.get("save_in_progress")
            )
            self._retry_btn.set_visible(False)
            tooltip = msg
        elif state == "stopped":
            dot.add_css_class("stopped")
            status_bar.add_css_class("stopped")
            message = msg or "Capture stopped"
            self._stop_btn.set_visible(False)
            self._retry_btn.set_label("Start capture")
            self._retry_btn.set_visible(True)
            self._retry_btn.set_sensitive(not self._retrying)
            tooltip = (
                "Recording is stopped. Click Start capture to choose a screen "
                "and resume."
            )
        elif state == "error":
            dot.add_css_class("error")
            status_bar.add_css_class("error")
            detail = last_error or msg or "Unknown error"
            if msg and msg.lower() not in detail.lower():
                message = f"{msg}: {detail}"
            else:
                message = detail
            self._stop_btn.set_visible(False)
            self._retry_btn.set_label("Retry capture")
            self._retry_btn.set_visible(True)
            self._retry_btn.set_sensitive(not self._retrying)
            tooltip = message
        else:
            dot.add_css_class("offline")
            status_bar.add_css_class("offline")
            message = msg or f"Capture state: {state}"
            self._stop_btn.set_visible(False)
            self._retry_btn.set_label("Start capture")
            self._retry_btn.set_visible(True)
            self._retry_btn.set_sensitive(not self._retrying)
            tooltip = message

        self._status_label.set_label(message)
        self._status_label.set_tooltip_text(tooltip or message)
        self._sync_busy()

    def _on_stop_capture(self) -> None:
        if self._stopping:
            return
        if self._status is None:
            self._toast("Capture service is not running", 3000)
            return
        self._stopping = True
        self._stop_btn.set_sensitive(False)
        self._sync_busy()

        def worker() -> None:
            err: Optional[str] = None
            try:
                client.request("stop-capture", timeout=20.0)
            except Exception as exc:  # noqa: BLE001
                err = str(exc) or exc.__class__.__name__
            self._post(self._stop_done, err)

        threading.Thread(target=worker, daemon=True, name="bm-stop-capture").start()

    def _stop_done(self, error: Optional[str]) -> None:
        self._stopping = False
        if error:
            self._toast(f"Could not stop capture: {error}", 6000)
        else:
            self._toast("Capture stopped — replay buffer cleared", 3500)
        self._sync_busy()
        self._poll_wake.set()

    def _on_retry(self) -> None:
        if self._retrying:
            return
        self._retrying = True
        self._retry_btn.set_sensitive(False)
        self._sync_busy()
        status = self._status
        was_stopped = bool(status and status.get("state") == "stopped")

        def worker() -> None:
            err: Optional[str] = None
            try:
                if status is None:
                    if NO_AUTOSTART:
                        raise client.DaemonUnavailable("Capture daemon is not running")
                    client.ensure_daemon(wait=10.0)
                else:
                    client.request("restart", timeout=8.0)
            except Exception as exc:  # noqa: BLE001
                err = str(exc) or exc.__class__.__name__
            self._post(self._retry_done, err, was_stopped)

        threading.Thread(target=worker, daemon=True, name="bm-retry").start()

    def _retry_done(
        self, error: Optional[str], was_stopped: bool = False
    ) -> None:
        self._retrying = False
        if error:
            self._toast(f"Could not restart capture: {error}", 6000)
        elif was_stopped:
            self._toast("Starting capture — pick a screen if prompted", 3500)
        else:
            self._toast("Restarting capture — pick a screen if prompted", 3500)
        self._sync_busy()
        self._poll_wake.set()

    # -------------------------------------------------------------- settings
    def _open_settings(self) -> None:
        if self._settings_win is not None:
            try:
                self._settings_win.present()
                return
            except Exception:
                self._settings_win = None
        try:
            from .settings import SettingsWindow
        except Exception as exc:
            self._toast(f"Could not open settings: {exc}", 6000)
            return
        try:
            win = SettingsWindow(parent=self, on_applied=self._on_settings_applied)
            self._settings_win = win

            def on_close(*_args: Any) -> bool:
                self._settings_win = None
                return False

            win.connect("close-request", on_close)
            win.present()
        except Exception as exc:
            self._settings_win = None
            _log_gui(f"Could not build settings window: {exc!r}")
            self._toast(f"Could not open settings: {exc}", 6000)

    def _on_theme_file_changed(self, _palette: dict) -> None:
        self.refresh_theme_branding()
        sw = self._settings_win
        if sw is not None:
            try:
                sw.refresh_theme_branding_from_disk()
            except Exception as exc:  # noqa: BLE001
                _log_gui(f"Settings theme refresh failed: {exc!r}")

    def refresh_theme_branding(self) -> None:
        try:
            name = theme.active_app_name()
            self.set_title(name)
            self._header_title_label.set_label(name)
            child = self._logo_slot.get_first_child()
            if child is not None:
                self._logo_slot.remove(child)
            self._logo_slot.append(theme.make_app_logo(28))
        except Exception as exc:  # noqa: BLE001 - branding refresh is best effort
            _log_gui(f"Could not refresh theme branding: {exc!r}")

    def _on_settings_applied(self, cfg: dict, message: Optional[str]) -> None:
        try:
            self._cfg = config.load_config()
        except Exception:
            self._cfg = cfg
        if self._player_win is not None:
            try:
                self._player_win.reload_hotkeys(self._cfg)
            except Exception:
                pass
        self._update_cfg_dependent_ui()
        self.refresh_theme_branding()
        self._refresh_hotkey_banner()
        self._refresh_clips(force=False)
        self._update_storage_warning()
        self._toast(message or "Settings saved", 4000)
        self._poll_wake.set()

    def _on_refresh(self) -> None:
        self._refresh_clips(force=True)
        self._poll_wake.set()
        self._toast("Clips refreshed", 1500)


# ------------------------------------------------------------------- app
class ClippizApp(Adw.Application):
    def __init__(self) -> None:
        flags = (
            Gio.ApplicationFlags.NON_UNIQUE
            if NON_UNIQUE
            else Gio.ApplicationFlags.DEFAULT_FLAGS
        )
        super().__init__(application_id=APP_ID, flags=flags)
        self.window: Optional[GalleryWindow] = None

    def do_activate(self) -> None:
        if self.window is None:
            self.window = GalleryWindow(self)
            if not START_MINIMIZED:
                self.window.present()
        else:
            self.window.present()


def run(argv: Optional[list[str]] = None) -> int:
    """Launch the gallery window (blocks until it is closed)."""
    try:
        paths.ensure_dirs()
    except OSError:
        pass
    app = ClippizApp()
    if START_MINIMIZED:
        app.hold()

    def on_terminate(*_args: Any) -> bool:
        # Tray Quit / SIGTERM: close the gallery (and player) cleanly.
        if app.window is not None:
            try:
                app.window.close()
            except Exception:
                pass
        app.quit()
        return GLib.SOURCE_REMOVE

    try:
        GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, signal.SIGTERM, on_terminate)
    except Exception:
        pass
    return int(app.run(argv if argv is not None else sys.argv[:1]))


if __name__ == "__main__":
    raise SystemExit(run())
