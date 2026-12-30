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
import queue
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, Gio, GLib, GObject, Gtk, Pango  # noqa: E402

from . import __version__, categories, client, config, desktop, favorites, gsr, maintenance, merge, niri, paths, player_state, safe_fs, share, theme, trash, trim  # noqa: E402
from .clip_meta import DURATION_CACHE_MAX, DURATION_CACHE_NAME, load_duration_cache, save_duration_cache, thumbnail_cache_name  # noqa: E402
from .media import format_fps, format_size, generate_thumbnail, probe_clip_timing, probe_duration  # noqa: E402
from .clip_names import CLIP_EXTENSIONS, normalize_clip_filename  # noqa: E402

log = logging.getLogger("clippiz.gallery")

# Fixed app id gives single-instance behaviour in normal use. Tests can set
# CLIPPIZ_NON_UNIQUE=1 (or CLIPPIZ_APP_ID) so parallel runs on the
# same session bus don't forward activation to each other.
APP_ID = os.environ.get("CLIPPIZ_APP_ID") or desktop.APP_ID
NON_UNIQUE = bool(os.environ.get("CLIPPIZ_NON_UNIQUE"))
NO_AUTOSTART = bool(os.environ.get("CLIPPIZ_NO_AUTOSTART"))
START_MINIMIZED = bool(os.environ.get("CLIPPIZ_START_MINIMIZED"))
ALL_CATEGORY = "__all__"
FAVORITES_CATEGORY = "__favorites__"
RECENT_CATEGORY = "__recent__"
RECENT_DAYS = 7
CLIP_TILE_SIZES = ((224, 126), (176, 99))
# Keep decoded card thumbnails bounded in RAM; cards beyond the window can be
# reloaded from the private JPEG cache when scrolled back into view.
TEXTURE_CACHE_LIMIT = 64
GALLERY_POLL_ACTIVE_SECONDS = 1.0
GALLERY_POLL_IDLE_SECONDS = 2.0
GALLERY_TICK_SECONDS = 2.0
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
.gallery-root { background-color: transparent; }
.library-rail {
    background-color: @bg_panel;
    border-right: 1px solid @hairline;
}
.rail-body { padding: 12px 8px; }
.rail-heading {
    color: @ink_muted;
    font-size: 0.86em;
    font-weight: 650;
    margin: 4px 8px;
}
.rail-status {
    background-color: @bg_card;
    border-top: 1px solid @hairline;
    padding: 12px;
}
window.app-window button.icon-button { min-width: 24px; padding: 4px; }
window.app-window button.save-primary { padding: 4px 12px; }
.filter-bar {
    background-color: @bg_panel;
    border-bottom: 1px solid @hairline;
    padding: 8px 12px;
}
.status-dot { font-size: 10px; color: @ink_muted; }
.status-dot.running { color: @success_color; }
.status-dot.starting { color: @warning_color; }
.status-dot.error { color: @error_color; }
.status-message, .hotkey-banner-title { font-size: 0.9em; font-weight: 600; }
.hotkey-hint {
    color: @ink_muted;
    font-size: 0.85em;
}
.storage-warning, .selection-bar {
    padding: 8px 12px;
    background-color: @bg_panel;
    border: 1px solid @hairline;
    border-radius: 8px;
}
.storage-warning { color: @warning_color; }
.hotkey-banner { padding: 8px; }
.hotkey-banner-detail, .library-subtitle, .library-count, .category-section-count,
.stat-caption, .stat-detail, .empty-hint, .clip-meta, .rail-count {
    color: @ink_muted;
    font-size: 0.86em;
}
.library-heading { padding: 12px 16px; }
.library-title { font-size: 1.2em; font-weight: 700; }
.category-section-header { border-bottom: 1px solid @hairline; padding: 4px 0; }
.category-section-title, .selection-count { font-weight: 650; }
.category-section-drop { border-bottom-color: @accent_color; }
.category-section-drop .category-section-title { color: @accent_color; }
window.app-window button.category-chip {
    background-color: transparent;
    border-color: transparent;
}
window.app-window button.category-chip:hover {
    background-color: @bg_card;
}
window.app-window button.category-chip-active,
window.app-window button.category-chip-drop {
    background-color: @selected_fill;
    border-color: @selected_border;
}
window.app-window button.category-chip-drop { border-color: @accent_color; }
.selection-bar { background-color: @selected_fill; border-color: @selected_border; }
window.app-window button.selection-danger:hover { color: @destructive_color; }
.stat-value { font-size: 0.95em; font-weight: 650; }

flowboxchild.clip-flow-child { padding: 0; background: transparent; }
.clip-card {
    background-color: @bg_card;
    border: 1px solid @hairline;
    border-radius: 8px;
    transition: background-color 120ms ease-out, border-color 120ms ease-out;
}
.clip-card:hover { background-color: @hover_fill; }
.clip-card:focus-within { border-color: @accent_color; }
.clip-card.clip-card-selected {
    background-color: @selected_fill;
    border-color: @accent_color;
}
.clip-thumb-frame, window.app-window button.clip-thumb-button {
    background-color: @video_bg;
    border-radius: 7px 7px 0 0;
}
window.app-window button.clip-thumb-button {
    padding: 0;
    min-height: 0;
    border: 0;
}
.skeleton-preview { background-color: @bg_card; }
.skeleton-line {
    background-color: @hairline;
    min-height: 8px;
    border-radius: 4px;
}
.thumb-footer {
    background-image: linear-gradient(to top, @video_scrim, transparent);
    padding: 8px;
}
.clip-badge, .clip-category-badge, .clip-new-badge, .clip-select-check {
    background-color: @video_scrim;
    border: 1px solid @video_border;
    border-radius: 5px;
    color: @video_ink;
    padding: 2px 8px;
    font-size: 0.84em;
    font-weight: 600;
}
.clip-select-check { padding: 4px; }
window.app-window .clip-select-check check {
    min-width: 14px;
    min-height: 14px;
    border: 1px solid alpha(@video_ink, 0.62);
    border-radius: 4px;
}
.clip-name { font-size: 0.95em; font-weight: 650; }
.clip-quick-actions {
    opacity: 0;
    transition: opacity 120ms ease-out;
}
window.app-window .clip-quick-actions button.icon-button {
    min-height: 18px;
    min-width: 20px;
    padding: 2px;
}
window.app-window .clip-quick-actions button.clip-delete:hover { color: @destructive_color; }
.clip-date { transition: opacity 120ms ease-out; }
.clip-card:hover .clip-quick-actions,
.clip-card:focus-within .clip-quick-actions { opacity: 1; }
.clip-card:hover .clip-date,
.clip-card:focus-within .clip-date { opacity: 0; }
window.app-window button.clip-footer-action {
    min-height: 20px;
    min-width: 20px;
    padding: 4px;
    opacity: 0;
}
.clip-card:hover button.clip-footer-action,
.clip-card:focus-within button.clip-footer-action,
window.app-window button.clip-footer-action.favorite-star {
    opacity: 1;
}
window.app-window button.clip-footer-action.favorite-star { color: @warning_color; }
.clip-context-menu { padding: 4px; }
window.app-window .clip-context-menu button {
    min-height: 20px;
    padding: 4px 8px;
}
window.app-window .clip-context-menu button.clip-delete { color: @destructive_color; }
.empty-state, .loading-state {
    padding: 24px;
}
.empty-state .title, .loading-state .title { font-size: 1.15em; font-weight: 650; }
.loading-state spinner { color: @accent_color; }
"""

_CSS += "".join(
    f"""
.cat-fg-{key} {{ color: {hex_color}; }}
.cat-bg-{key} {{ color: mix({hex_color}, @video_ink, 0.65); border-color: mix({hex_color}, @video_border, 0.52); }}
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


# ------------------------------------------------------------------ card
class _ThumbPicture(Gtk.Picture):
    """Cover picture whose size request is not inflated by thumbnail texture."""

    def do_measure(self, orientation, for_size):  # noqa: N802 (GTK API)
        return (0, 0, -1, -1)


def _skeleton_line(width: int) -> Gtk.Box:
    line = Gtk.Box(halign=Gtk.Align.START, width_request=width)
    line.add_css_class("skeleton-line")
    return line


class _ClipCard:
    """Widgets for one clip card in the flow box."""

    def __init__(self, window: "GalleryWindow", clip: Clip):
        self.window = window
        self.clip = clip
        self.duration: Optional[float] = None
        self.picture: Optional[Gtk.Picture] = None
        self.category_badge: Optional[Gtk.Label] = None

        self.child = Gtk.FlowBoxChild()
        self.child.add_css_class("clip-flow-child")
        self.child.set_focusable(False)
        self.child.set_valign(Gtk.Align.START)
        self.child.set_halign(Gtk.Align.START)
        self.child.set_hexpand(False)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        card.add_css_class("clip-card")
        card.set_hexpand(False)
        card.set_halign(Gtk.Align.START)
        self.is_recent = 0 <= (time.time() - clip.mtime) <= 300
        self.card = card
        self.child.set_child(card)

        self.thumb_overlay = Gtk.Overlay()
        self.set_tile_size(window._tile_size)

        thumb_btn = Gtk.Button()
        thumb_btn.add_css_class("clip-thumb-button")
        thumb_btn.set_cursor_from_name("pointer")
        thumb_btn.set_tooltip_text(
            f"Play {clip.name} — drag to a category chip to move it"
        )
        thumb_btn.update_property([Gtk.AccessibleProperty.LABEL], [f"Play {clip.name}"])
        thumb_btn.connect("clicked", lambda *_: window._play_clip(clip))
        self.thumb_button = thumb_btn
        self.thumb_overlay.set_child(thumb_btn)
        self._set_placeholder()

        drag_source = Gtk.DragSource()
        drag_source.set_actions(Gdk.DragAction.MOVE)
        drag_source.connect(
            "prepare",
            lambda _source, _x, _y, c=clip: window._clip_drag_prepare(c),
        )
        thumb_btn.add_controller(drag_source)
        thumb_frame = Gtk.AspectFrame()
        thumb_frame.set_ratio(16.0 / 9.0)
        thumb_frame.set_obey_child(False)
        thumb_frame.add_css_class("clip-thumb-frame")
        thumb_frame.set_overflow(Gtk.Overflow.HIDDEN)
        thumb_frame.set_child(self.thumb_overlay)
        card.append(thumb_frame)

        footer = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        footer.add_css_class("thumb-footer")
        footer.set_valign(Gtk.Align.END)
        footer.set_can_target(False)
        self.thumb_overlay.add_overlay(footer)
        self.category_color_key = ""
        if clip.category:
            category_badge = Gtk.Label(label=clip.category)
            category_badge.add_css_class("clip-category-badge")
            color_key, _icon_key = categories.category_style(
                window._category_meta, clip.category
            )
            self.category_color_key = color_key
            category_badge.add_css_class(f"cat-bg-{color_key}")
            category_badge.set_single_line_mode(True)
            category_badge.set_ellipsize(Pango.EllipsizeMode.END)
            category_badge.set_can_target(False)
            self.category_badge = category_badge
            footer.append(category_badge)

        spacer = Gtk.Box(hexpand=True, can_target=False)
        footer.append(spacer)
        self.badge = Gtk.Label()
        self.badge.add_css_class("clip-badge")
        self.badge.add_css_class("mono")
        self.badge.set_can_target(False)
        self.badge.set_visible(False)
        footer.append(self.badge)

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

        body = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        body.add_css_class("clip-body")
        body.set_margin_top(4)
        body.set_margin_bottom(4)
        body.set_margin_start(8)
        body.set_margin_end(8)
        card.append(body)

        name_label = Gtk.Label(label=clip.name)
        name_label.add_css_class("clip-name")
        name_label.set_hexpand(True)
        name_label.set_xalign(0.0)
        name_label.set_single_line_mode(True)
        name_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        name_label.set_max_width_chars(1)
        name_label.set_tooltip_text(clip.name)
        body.append(name_label)

        date_label = Gtk.Label(label=format_when(clip.mtime), xalign=0.0)
        date_label.add_css_class("clip-meta")
        date_label.add_css_class("clip-date")
        date_label.add_css_class("mono")
        date_label.set_ellipsize(Pango.EllipsizeMode.END)

        is_favorite = window._is_favorite(clip)
        star_btn = Gtk.ToggleButton()
        star_btn.set_label("★" if is_favorite else "☆")
        star_btn.add_css_class("flat")
        star_btn.add_css_class("clip-footer-action")
        star_btn.set_valign(Gtk.Align.CENTER)
        if is_favorite:
            star_btn.add_css_class("favorite-star")
        star_btn.set_tooltip_text(
            "Remove from favorites" if is_favorite else "Add to favorites"
        )
        star_btn.set_active(is_favorite)
        star_btn.connect("toggled", lambda btn, c=clip: window._on_star_toggled(c, btn))
        self.star_btn = star_btn
        body.append(star_btn)

        self.menu_button = Gtk.Button.new_from_icon_name("view-more-symbolic")
        self.menu_button.add_css_class("flat")
        self.menu_button.add_css_class("clip-footer-action")
        self.menu_button.set_valign(Gtk.Align.CENTER)
        self.menu_button.set_tooltip_text("Clip actions")
        self.menu_button.update_property(
            [Gtk.AccessibleProperty.LABEL, Gtk.AccessibleProperty.HAS_POPUP],
            ["Clip actions", True],
        )
        self.menu_button.connect("clicked", self._open_actions)
        body.append(self.menu_button)

        # The date and actions share a fixed-height footer below the video.
        footer_row = Gtk.Overlay(margin_start=8, margin_end=8, margin_bottom=8)
        footer_row.set_child(date_label)
        quick_actions = Gtk.Box(spacing=4)
        quick_actions.add_css_class("clip-quick-actions")
        footer_row.add_overlay(quick_actions)
        footer_row.set_measure_overlay(quick_actions, True)
        for icon, label, handler in (
            ("media-playback-start-symbolic", "Play clip", window._play_clip),
            ("edit-cut-symbolic", "Trim clip", window._prompt_trim_clip),
            ("edit-copy-symbolic", "Copy clip path", window._copy_clip_path),
            ("user-trash-symbolic", "Delete clip", window._confirm_delete),
        ):
            button = Gtk.Button.new_from_icon_name(icon)
            button.add_css_class("flat")
            button.add_css_class("icon-button")
            if icon == "user-trash-symbolic":
                button.add_css_class("clip-delete")
            button.set_tooltip_text(label)
            button.update_property([Gtk.AccessibleProperty.LABEL], [label])
            button.connect("clicked", lambda _button, action=handler: action(self.clip))
            quick_actions.append(button)
        card.append(footer_row)

        right_click = Gtk.GestureClick()
        right_click.set_button(3)
        right_click.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        right_click.connect("pressed", self._open_actions)
        card.add_controller(right_click)

        keys = Gtk.EventControllerKey()
        keys.connect("key-pressed", self._on_key_pressed)
        card.add_controller(keys)

    def _on_key_pressed(self, _controller, keyval, _keycode, state) -> bool:
        if keyval == Gdk.KEY_Menu or (
            keyval == Gdk.KEY_F10 and state & Gdk.ModifierType.SHIFT_MASK
        ):
            self._open_actions()
            return True
        return False

    def _open_actions(self, *_args: Any) -> None:
        self.window._show_clip_context_menu(self.clip, self.menu_button)

    def set_tile_size(self, size: tuple[int, int]) -> None:
        self.thumb_overlay.set_size_request(*size)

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
        placeholder.add_css_class("skeleton-preview")
        self.thumb_button.set_child(placeholder)

    def set_meta(
        self, duration: Optional[float], thumb: Optional[Path], fps: Optional[float]
    ) -> None:
        self.duration = duration
        badges = [format_duration(duration)]
        if fps:
            badges.append(f"{format_fps(fps)} fps")
        self.badge.set_label(" · ".join(filter(None, badges)))
        self.badge.set_visible(duration is not None or bool(fps))
        if thumb is not None and self.picture is None:
            texture = self.window._texture_for(thumb)
            if texture is None:
                return
            picture = _ThumbPicture()
            picture.set_paintable(texture)
            picture.set_content_fit(Gtk.ContentFit.COVER)
            picture.set_can_shrink(True)
            picture.set_hexpand(True)
            picture.set_vexpand(True)
            picture.set_halign(Gtk.Align.FILL)
            picture.set_valign(Gtk.Align.FILL)
            self.picture = picture
            self.thumb_button.set_child(picture)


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
        self._tile_size = CLIP_TILE_SIZES[0]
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
        self._texture_cache: OrderedDict[str, Gdk.Texture] = OrderedDict()
        self._last_thumb_gc = 0.0
        self._last_position_prune = 0.0
        self._clips_monitor = None
        self._clips_monitor_source = 0
        self._clips_loaded = False
        self._last_clips_dir_sig: Any = None
        self._last_clip_marker: tuple[str, float] | None = None
        self._meta_cache: dict[
            tuple[str, int, int], tuple[Optional[float], Optional[Path], Optional[float]]
        ] = {}
        self._pending_jobs: set[tuple[str, int, int]] = set()
        self._meta_queue: queue.Queue[
            Optional[tuple[Clip, tuple[str, int, int]]]
        ] = queue.Queue()
        self._meta_worker: Optional[threading.Thread] = None
        self._ui_active = False
        self._active_event = threading.Event()
        self._services_started = False
        self._tick_id = 0
        self._poll_wake = threading.Event()
        self._settings_win = None
        self._player_win = None

        _install_css()
        self._build_ui()
        self._install_actions_and_shortcuts()
        self._update_cfg_dependent_ui()
        self._apply_status(None, None, initial=True)

        self.connect("close-request", self._on_close_request)
        self.connect("map", self._on_window_map)
        self.connect("unmap", self._on_window_unmap)
        GLib.timeout_add(200, self._bootstrap)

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

        # Fixed-width rail. Its navigation scrolls independently of the clips.
        self._rail = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, width_request=188)
        self._rail.add_css_class("library-rail")
        self._rail.set_hexpand(False)
        rail_body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        rail_body.add_css_class("rail-body")
        rail_scroller = Gtk.ScrolledWindow(vexpand=True)
        rail_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        rail_scroller.set_child(rail_body)
        self._rail.append(rail_scroller)

        rail_title = Gtk.Label(label="Library", xalign=0.0)
        rail_title.add_css_class("rail-heading")
        rail_body.append(rail_title)
        self._category_chips = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        rail_body.append(self._category_chips)

        status_bar = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        status_bar.add_css_class("rail-status")
        self._status_bar = status_bar
        self._rail.append(status_bar)

        status_heading = Gtk.Box(spacing=8)
        status_bar.append(status_heading)

        self._dot = Gtk.Label(label="●")
        self._dot.add_css_class("status-dot")
        status_heading.append(self._dot)
        status_title = Gtk.Label(label="Recorder", xalign=0.0, hexpand=True)
        status_title.add_css_class("status-message")
        status_heading.append(status_title)

        self._status_label = Gtk.Label(label="")
        self._status_label.add_css_class("status-message")
        self._status_label.set_xalign(0.0)
        self._status_label.set_hexpand(True)
        self._status_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._status_label.set_wrap(True)
        self._status_label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
        self._status_label.set_lines(3)
        self._status_label.set_max_width_chars(20)
        status_bar.append(self._status_label)

        self._spinner = Gtk.Spinner()
        self._spinner.set_visible(False)
        status_heading.append(self._spinner)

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
        self._hotkey_hint.add_css_class("mono")
        self._hotkey_hint.set_tooltip_text("Save clip hotkey")
        status_bar.append(self._hotkey_hint)

        # Keep niri setup accessible without a banner above the library.
        self._hotkey_banner = Gtk.MenuButton(label="Set up niri hotkey")
        self._hotkey_banner.add_css_class("flat")
        self._hotkey_banner.set_direction(Gtk.ArrowType.RIGHT)
        self._hotkey_banner.set_visible(False)
        hotkey_popover = Gtk.Popover(position=Gtk.PositionType.RIGHT)
        self._hotkey_banner.set_popover(hotkey_popover)
        status_bar.append(self._hotkey_banner)
        banner_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        banner_box.add_css_class("hotkey-banner")
        banner_text = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        banner_text.set_hexpand(True)
        self._hotkey_banner_label = Gtk.Label(label="")
        self._hotkey_banner_label.add_css_class("hotkey-banner-title")
        self._hotkey_banner_label.set_xalign(0.0)
        self._hotkey_banner_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._hotkey_banner_detail = Gtk.Label(label="Adds the niri include line.")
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
        def open_hotkey_settings(_button: Gtk.Button) -> None:
            hotkey_popover.popdown()
            self._open_settings()

        setup_btn.connect("clicked", open_hotkey_settings)
        banner_box.append(setup_btn)
        hotkey_popover.set_child(banner_box)

        # Dense library header: title, clip path, and inline actions.
        library_heading = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        library_heading.add_css_class("library-heading")
        title_stack = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        title_stack.set_hexpand(True)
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
        self._clip_count_label.add_css_class("mono")
        self._clip_count_label.set_valign(Gtk.Align.CENTER)
        self._clip_count_label.set_halign(Gtk.Align.END)
        library_heading.append(self._clip_count_label)

        def summary(caption: str) -> tuple[Gtk.Box, Gtk.Label, Gtk.Label]:
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            box.set_hexpand(True)
            label = Gtk.Label(label=caption)
            label.add_css_class("stat-caption")
            label.set_xalign(0.0)
            value = Gtk.Label(label="—")
            value.add_css_class("stat-value")
            value.set_xalign(0.0)
            value.set_single_line_mode(True)
            value.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            value.set_max_width_chars(18)
            detail = Gtk.Label(label="")
            detail.add_css_class("stat-detail")
            detail.set_xalign(0.0)
            detail.set_ellipsize(Pango.EllipsizeMode.END)
            detail.set_max_width_chars(18)
            box.append(label)
            box.append(value)
            box.append(detail)
            return box, value, detail

        stat_box, self._stat_buffer_val, self._stat_buffer_detail = summary(
            "Replay buffer"
        )
        self._stat_buffer_val.add_css_class("mono")
        status_bar.insert_child_after(stat_box, self._status_label)
        stat_box, self._stat_clip_val, self._stat_clip_detail = summary(
            "Latest capture"
        )
        self._stat_clip_detail.add_css_class("mono")
        self._stat_clip_box = Gtk.Button(child=stat_box)
        self._stat_clip_box.add_css_class("flat")
        self._stat_clip_box.set_tooltip_text("Play the latest saved clip")
        self._stat_clip_box.connect("clicked", lambda *_: self._play_latest_clip())
        rail_body.append(Gtk.Separator())
        rail_body.append(self._stat_clip_box)
        stat_box, self._stat_library_val, self._stat_library_detail = summary("Library totals")
        stat_box.set_margin_start(8)
        rail_body.append(stat_box)

        self._storage_warning_label = Gtk.Label(label="")
        self._storage_warning_label.add_css_class("storage-warning")
        self._storage_warning_label.set_xalign(0.0)
        self._storage_warning_label.set_wrap(True)
        self._storage_warning_label.set_margin_start(16)
        self._storage_warning_label.set_margin_end(16)
        self._storage_warning_label.set_margin_bottom(8)
        self._storage_warning_label.set_visible(False)

        # Toolbar sits above the scrollable library, beside the fixed rail.
        filter_wrap = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        filter_wrap.add_css_class("filter-bar")
        filter_wrap.set_margin_bottom(8)
        self._search_entry = Gtk.SearchEntry()
        self._search_entry.set_placeholder_text("Search clips")
        self._search_entry.set_hexpand(True)
        self._search_entry.set_text(self._search_text)
        self._search_entry.connect("search-changed", self._on_search_changed)
        filter_wrap.append(self._search_entry)
        self._game_filter = Gtk.MenuButton(always_show_arrow=True)
        self._game_filter_label = Gtk.Label(label="Games")
        self._game_filter_label.set_single_line_mode(True)
        self._game_filter_label.set_ellipsize(Pango.EllipsizeMode.END)
        self._game_filter_label.set_width_chars(12)
        self._game_filter_label.set_max_width_chars(18)
        self._game_filter.set_child(self._game_filter_label)
        self._game_filter.set_tooltip_text("Filter by game or category")
        self._game_popover = Gtk.Popover()
        game_scroller = Gtk.ScrolledWindow()
        game_scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        game_scroller.set_min_content_width(224)
        game_scroller.set_max_content_width(344)
        game_scroller.set_propagate_natural_width(True)
        game_scroller.set_propagate_natural_height(True)
        game_scroller.set_max_content_height(260)
        self._game_options = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        self._game_options.add_css_class("clip-context-menu")
        game_scroller.set_child(self._game_options)
        self._game_popover.set_child(game_scroller)
        self._game_filter.set_popover(self._game_popover)
        filter_wrap.append(self._game_filter)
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
        self._view_mode = Gtk.DropDown.new_from_strings(["Grid", "Compact"])
        self._view_mode.set_tooltip_text("Clip grid density")
        self._view_mode.connect("notify::selected", self._on_view_mode_changed)
        filter_wrap.append(self._view_mode)

        # Batch selection action bar.
        self._selection_bar = Gtk.Revealer()
        self._selection_bar.set_transition_type(Gtk.RevealerTransitionType.NONE)
        self._selection_bar.set_transition_duration(0)
        self._selection_bar.set_reveal_child(False)
        self._selection_bar.set_visible(False)
        selection_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        selection_box.add_css_class("selection-bar")
        selection_box.set_margin_start(16)
        selection_box.set_margin_end(16)
        selection_box.set_margin_bottom(8)
        self._selection_label = Gtk.Label(label="0 selected")
        self._selection_label.add_css_class("selection-count")
        self._selection_label.set_xalign(0.0)
        self._selection_label.set_hexpand(True)
        self._selection_label.set_ellipsize(Pango.EllipsizeMode.END)
        selection_box.append(self._selection_label)
        selection_actions = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            max_children_per_line=7,
            column_spacing=4,
            row_spacing=4,
            halign=Gtk.Align.START,
        )
        selection_box.append(selection_actions)

        def add_selection_action(button: Gtk.Button) -> None:
            slot = Gtk.FlowBoxChild(focusable=False, child=button)
            slot.add_css_class("clip-flow-child")
            selection_actions.append(slot)

        self._merge_sel_btn = Gtk.Button(label="Merge")
        self._merge_sel_btn.add_css_class("flat")
        self._merge_sel_btn.add_css_class("selection-action")
        self._merge_sel_btn.set_tooltip_text(
            "Combine selected clips into one MP4 in the first clip's folder"
        )
        self._merge_sel_btn.set_sensitive(False)
        self._merge_sel_btn.connect("clicked", lambda *_: self._merge_selected())
        add_selection_action(self._merge_sel_btn)
        self._fav_sel_btn = Gtk.Button(label="★ Favorite")
        self._fav_sel_btn.add_css_class("flat")
        self._fav_sel_btn.add_css_class("selection-action")
        self._fav_sel_btn.set_tooltip_text(
            "Add all selected clips to Favorites, or remove them if already starred"
        )
        self._fav_sel_btn.connect("clicked", lambda *_: self._toggle_selected_favorites())
        add_selection_action(self._fav_sel_btn)
        copy_paths_btn = Gtk.Button(label="Copy paths")
        copy_paths_btn.add_css_class("flat")
        copy_paths_btn.add_css_class("selection-action")
        copy_paths_btn.set_tooltip_text(
            "Copy the full file paths of selected clips to the clipboard"
        )
        copy_paths_btn.connect("clicked", lambda *_: self._copy_selected_paths())
        add_selection_action(copy_paths_btn)
        move_sel_btn = Gtk.Button(label="Move")
        move_sel_btn.add_css_class("flat")
        move_sel_btn.add_css_class("selection-action")
        move_sel_btn.connect("clicked", lambda *_: self._prompt_move_selected())
        add_selection_action(move_sel_btn)
        share_sel_btn = Gtk.Button(label="Share")
        share_sel_btn.add_css_class("flat")
        share_sel_btn.add_css_class("selection-action")
        share_sel_btn.set_tooltip_text(
            "Copy selected clips as MP4 files to paste into chat or email"
        )
        share_sel_btn.connect("clicked", lambda *_: self._share_selected())
        add_selection_action(share_sel_btn)
        delete_sel_btn = Gtk.Button(label="Delete")
        delete_sel_btn.add_css_class("flat")
        delete_sel_btn.add_css_class("selection-action")
        delete_sel_btn.add_css_class("selection-danger")
        delete_sel_btn.connect("clicked", lambda *_: self._confirm_delete_selected())
        add_selection_action(delete_sel_btn)
        clear_sel_btn = Gtk.Button(label="Clear")
        clear_sel_btn.add_css_class("flat")
        clear_sel_btn.add_css_class("selection-action")
        clear_sel_btn.connect("clicked", lambda *_: self._clear_selection())
        add_selection_action(clear_sel_btn)
        self._selection_bar.set_child(selection_box)

        # Main area: empty state / clip flow box.
        self._stack = Gtk.Stack()
        self._stack.set_transition_type(Gtk.StackTransitionType.NONE)
        self._stack.set_transition_duration(0)
        self._stack.set_hhomogeneous(False)
        self._stack.set_vhomogeneous(False)
        self._stack.set_vexpand(True)
        self._stack.set_hexpand(True)

        self._empty_page = Adw.StatusPage()
        self._empty_page.add_css_class("empty-state")
        self._empty_page.add_css_class("compact")
        self._empty_page.set_icon_name("folder-videos-symbolic")
        self._empty_page.set_title("No clips yet")
        self._empty_page.set_description("Save a clip to see it here.")
        self._empty_actions = Gtk.Stack()
        self._empty_actions.set_hhomogeneous(False)
        self._empty_actions.set_vhomogeneous(False)
        empty_content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        empty_content.set_halign(Gtk.Align.CENTER)
        empty_primary = Gtk.Box(spacing=8, halign=Gtk.Align.CENTER)
        empty_btn = Gtk.Button(label="Save Clip")
        empty_btn.add_css_class("suggested-action")
        empty_btn.connect("clicked", lambda *_: self._on_save())
        empty_primary.append(empty_btn)
        empty_import = Gtk.Button(label="Import clips…")
        empty_import.connect("clicked", lambda *_: self._prompt_import_clips())
        empty_primary.append(empty_import)
        empty_content.append(empty_primary)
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
        self._empty_actions.add_named(empty_content, "library")
        self._empty_clear = Gtk.Button(halign=Gtk.Align.CENTER)
        self._empty_clear.connect("clicked", lambda *_: self._clear_empty_filter())
        self._empty_actions.add_named(self._empty_clear, "filtered")
        self._empty_page.set_child(self._empty_actions)
        self._stack.add_named(self._empty_page, "empty")

        loading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        loading.add_css_class("loading-state")
        loading_heading = Gtk.Box(spacing=8)
        self._loading_spinner = Gtk.Spinner()
        self._loading_spinner.start()
        loading_heading.append(self._loading_spinner)
        loading_heading.append(Gtk.Label(label="Scanning clips…"))
        loading.append(loading_heading)
        skeletons = self._make_clip_flow()
        for _ in range(3):
            tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            tile.add_css_class("clip-card")
            preview = Gtk.Box(width_request=CLIP_TILE_SIZES[0][0],
                              height_request=CLIP_TILE_SIZES[0][1])
            preview.add_css_class("clip-thumb-frame")
            preview.add_css_class("skeleton-preview")
            tile.append(preview)
            lines = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16,
                            margin_top=16, margin_bottom=16, margin_start=8)
            lines.append(_skeleton_line(112))
            lines.append(_skeleton_line(68))
            tile.append(lines)
            slot = Gtk.FlowBoxChild(focusable=False, child=tile)
            slot.add_css_class("clip-flow-child")
            skeletons.append(slot)
        loading.append(skeletons)
        self._stack.add_named(loading, "loading")
        self._stack.set_visible_child_name("loading")

        self._sections_box = Gtk.Box(
            orientation=Gtk.Orientation.VERTICAL, spacing=12
        )
        self._sections_box.add_css_class("category-sections")
        self._sections_box.set_valign(Gtk.Align.START)
        self._sections_box.set_margin_top(8)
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

        content = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        content.add_css_class("gallery-root")
        content.append(self._rail)
        library = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, hexpand=True)
        library.append(filter_wrap)
        library.append(library_heading)
        library.append(self._storage_warning_label)
        library.append(self._selection_bar)
        library.append(self._stack)
        content.append(library)

        self._toasts = Adw.ToastOverlay()
        self._toasts.set_child(content)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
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
        if desktop.is_niri_session():
            try:
                niri.write_binds(self._cfg["hotkey"])
                if not niri.is_connected() and paths.user_niri_config_file().exists():
                    ok, msg = niri.ensure_include()
                    _log_gui(f"Hotkey auto-enable: {ok} {msg}")
            except Exception as exc:
                _log_gui(f"Could not write niri binds: {exc}")
        if self._ui_active:
            self._refresh_hotkey_banner()
        elif not START_MINIMIZED:
            self._activate_ui()
        self._status_error = None
        threading.Thread(target=self._poll_loop, daemon=True, name="bm-status").start()
        return False

    def _on_window_map(self, *_args: Any) -> None:
        if not self._closed:
            self._activate_ui()

    def _on_window_unmap(self, *_args: Any) -> None:
        if self._closed:
            return
        self._ui_active = False
        self._active_event.clear()
        self._poll_wake.set()
        if self._tick_id:
            try:
                GLib.source_remove(self._tick_id)
            except Exception:
                pass
            self._tick_id = 0

    def _activate_ui(self) -> None:
        if self._closed:
            return
        self._ui_active = True
        self._active_event.set()
        if not self._services_started:
            self._services_started = True
            theme.start_theme_monitor(self._on_theme_file_changed)
            try:
                monitor = Gio.File.new_for_path(str(paths.CLIPS_DIR)).monitor_directory(
                    Gio.FileMonitorFlags.WATCH_MOVES, None
                )
                monitor.connect("changed", self._on_clips_dir_changed)
                self._clips_monitor = monitor
            except Exception as exc:  # noqa: BLE001 - polling fallback remains
                _log_gui(f"Clips folder monitor unavailable: {exc!r}")
        self._refresh_hotkey_banner()
        self._refresh_clips(force=not self._clips_loaded)
        self._schedule_tick(GALLERY_TICK_SECONDS * 1000)
        self._poll_wake.set()

    def _schedule_tick(self, delay_ms: int) -> None:
        if self._tick_id:
            try:
                GLib.source_remove(self._tick_id)
            except Exception:
                pass
            self._tick_id = 0
        if not self._closed:
            self._tick_id = GLib.timeout_add(max(100, int(delay_ms)), self._tick)

    def _on_close_request(self, *_args) -> bool:
        if self._tick_id:
            try:
                GLib.source_remove(self._tick_id)
            except Exception:
                pass
            self._tick_id = 0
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
        self._active_event.set()
        self._poll_wake.set()
        if self._meta_worker is not None and self._meta_worker.is_alive():
            self._meta_queue.put(None)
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
        if self._closed or not self._ui_active:
            return
        if self._clips_monitor_source:
            return
        self._clips_monitor_source = GLib.timeout_add(120, self._refresh_from_monitor)

    def _refresh_from_monitor(self) -> bool:
        self._clips_monitor_source = 0
        if not self._closed and self._ui_active:
            self._refresh_clips(force=False)
        return GLib.SOURCE_REMOVE

    def _tick(self) -> bool:
        self._tick_id = 0
        if self._closed or not self._ui_active:
            return GLib.SOURCE_REMOVE
        self._refresh_clips(force=False)
        self._schedule_tick(int(GALLERY_TICK_SECONDS * 1000))
        return GLib.SOURCE_REMOVE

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
        source = status.get("capture_source") or gsr.capture_source(self._cfg)
        if source == "portal":
            return "Full Screen (Portal picker)"
        if source == "screen":
            return "Full Screen (First monitor)"
        if source.startswith("monitor:"):
            return f"Full Screen ({source.split(':', 1)[1]})"
        return "Full Screen"

    def _update_cfg_dependent_ui(self) -> None:
        cfg = self._cfg
        on_niri = desktop.is_niri_session()
        hotkey = str(cfg.get("hotkey") or "") if on_niri else "Ctrl+S"
        buffer_seconds = int(cfg.get("buffer_seconds") or 0)
        self._hotkey_hint.set_label(hotkey)
        self._hotkey_hint.set_tooltip_text(
            f"Save clip hotkey: {hotkey}" if on_niri
            else "Ctrl+S saves a clip while Clippiz is focused"
        )
        self._save_btn.set_tooltip_text(
            f"Save the last {buffer_seconds} seconds (hotkey: {hotkey})" if on_niri
            else f"Save the last {buffer_seconds} seconds (click, or press Ctrl+S in this window)"
        )
        self._empty_page.set_description(
            f"Press {hotkey} or click Save Clip during a game to save the last "
            f"{buffer_seconds} seconds. Saved clips show up here." if on_niri else
            f"Click Save Clip or press Ctrl+S in this window to save the last "
            f"{buffer_seconds} seconds. Set up a global save shortcut in "
            "Settings → Hotkey to save while a game is focused. Saved clips show up here."
        )
        if hasattr(self, "_empty_hint"):
            self._empty_hint.set_label(
                f"Hotkey {hotkey} · Ctrl+S saves a clip from this window"
                if on_niri else
                "Ctrl+S saves here · Global shortcut setup in Settings → Hotkey"
            )
        self._refresh_stats()
        self._update_storage_warning()

    def _refresh_stats(self) -> None:
        try:
            cfg = self._cfg
            hotkey = str(cfg.get("hotkey") or "") if desktop.is_niri_session() else "Ctrl+S"
            buffer_seconds = int(cfg.get("buffer_seconds") or 0)
            fps = int(cfg.get("fps") or 0)
            encoder = str(cfg.get("encoder") or "gpu").upper()
            codec = str(cfg.get("codec") or "h264").upper()
            self._stat_buffer_val.set_label(f"{buffer_seconds}s · {fps} fps")
            self._stat_buffer_detail.set_label(f"Replay buffer · {encoder} {codec}")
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
        if not desktop.is_niri_session():
            self._hotkey_banner.set_visible(False)
            return
        try:
            status = niri.status()
            connected = bool(status.get("connected"))
        except Exception as exc:
            _log_gui(f"Could not read niri status: {exc}")
            connected = True
        if connected:
            self._hotkey_banner.set_visible(False)
            return
        hotkey = str(self._cfg.get("hotkey") or "")
        self._hotkey_banner_label.set_label(f"Enable {hotkey} in niri")
        self._hotkey_banner.set_tooltip_text(niri.include_line())
        self._hotkey_banner.set_visible(True)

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
        for meta_key, (meta_duration, _thumb, _fps) in self._meta_cache.items():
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
        focused_category = None
        child = self._category_chips.get_first_child()
        while child is not None:
            next_child = child.get_next_sibling()
            if child.has_focus():
                focused_category = child._chip_category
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
            (FAVORITES_CATEGORY, "Favorites", favorite_count, "starred-symbolic", "orange"),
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
            chip_label = Gtk.Label(label=label, xalign=0.0, hexpand=True)
            chip_label.set_single_line_mode(True)
            chip_label.set_ellipsize(Pango.EllipsizeMode.END)
            chip_label.set_max_width_chars(12)
            chip_box.append(icon)
            chip_box.append(chip_label)
            chip_count = Gtk.Label(label=str(count))
            chip_count.add_css_class("mono")
            chip_count.add_css_class("rail-count")
            chip_box.append(chip_count)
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
            if value == focused_category:
                button.grab_focus()

        while (child := self._game_options.get_first_child()) is not None:
            self._game_options.remove(child)
        options = [(ALL_CATEGORY, "All games"), ("", "Uncategorized")]
        options.extend((name, name) for name in self._categories)
        for value, name in options:
            option = Gtk.Button()
            option.add_css_class("category-chip")
            label = Gtk.Label(label=name, xalign=0.0, wrap=True)
            label.set_wrap_mode(Pango.WrapMode.WORD_CHAR)
            label.set_max_width_chars(32)
            option.set_child(label)
            option.set_tooltip_text(name)
            if value == self._active_category:
                option.add_css_class("category-chip-active")
            option.connect("clicked", self._on_game_filter_selected, value)
            self._game_options.append(option)
        filtered = self._active_category in self._categories or self._active_category == ""
        game_label = (self._active_category or "Uncategorized") if filtered else "Games"
        self._game_filter_label.set_label(game_label)
        self._game_filter.set_tooltip_text(f"Filter by game · {game_label}" if filtered else "Filter by game")

        editable = self._active_category in self._categories
        self._style_category_btn.set_visible(editable)
        self._rename_category_btn.set_visible(editable)
        self._delete_category_btn.set_visible(editable)

    def _on_game_filter_selected(self, _button: Gtk.Button, value: str) -> None:
        self._game_popover.popdown()
        self._select_category(value)

    def _on_view_mode_changed(self, dropdown: Gtk.DropDown, *_args: Any) -> None:
        index = dropdown.get_selected()
        if not 0 <= index < len(CLIP_TILE_SIZES):
            return
        self._tile_size = CLIP_TILE_SIZES[index]
        for card in self._cards_by_key.values():
            card.set_tile_size(self._tile_size)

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
            card.star_btn.set_active(favorite)
            card.star_btn.set_label("★" if favorite else "☆")
            card.star_btn.set_tooltip_text(
                "Remove from favorites" if favorite else "Add to favorites"
            )
            if favorite:
                card.star_btn.add_css_class("favorite-star")
            else:
                card.star_btn.remove_css_class("favorite-star")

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
        self._selection_bar.set_visible(count > 0)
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

    def _clear_empty_filter(self) -> None:
        if self._search_text.strip():
            self._search_entry.set_text("")
            self._on_search_changed(self._search_entry)
        else:
            self._select_category(ALL_CATEGORY)

    def _make_clip_flow(self) -> Gtk.FlowBox:
        flow = Gtk.FlowBox()
        flow.set_selection_mode(Gtk.SelectionMode.NONE)
        flow.set_homogeneous(False)
        flow.set_min_children_per_line(1)
        flow.set_max_children_per_line(8)
        flow.set_valign(Gtk.Align.START)
        flow.set_halign(Gtk.Align.START)
        flow.set_row_spacing(12)
        flow.set_column_spacing(12)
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
            self._empty_actions.set_visible_child_name("filtered" if self._all_clips else "library")
            self._empty_clear.set_label("Clear search" if query else "Show all clips")
            if query and self._all_clips:
                self._empty_page.set_title("No matching clips")
                self._empty_page.set_description(
                    f"No clips match “{GLib.markup_escape_text(query)}”. "
                    "Try another search or clear it."
                )
            elif not self._all_clips:
                self._empty_page.set_title("No clips yet")
                self._empty_page.set_description("Save a replay or import a video to start your library.")
            elif self._active_category == FAVORITES_CATEGORY:
                self._empty_page.set_title("No favorites")
                self._empty_page.set_description("Star a clip to keep it here for quick access.")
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
            title.set_single_line_mode(True)
            title.set_ellipsize(Pango.EllipsizeMode.END)
            title.set_max_width_chars(48)
            title.set_tooltip_text(
                f"Drop clips here or click to filter {category or 'Uncategorized'}"
            )
            count_label = Gtk.Label(
                label=f"{len(group_clips)} clip"
                + ("" if len(group_clips) == 1 else "s")
            )
            count_label.add_css_class("category-section-count")
            count_label.add_css_class("mono")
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
                        cached = (known_duration, thumb, None)
                        self._meta_cache[key] = cached
                if cached is not None:
                    card.set_meta(*cached)
                if cached is None or None in cached:
                    self._schedule_meta_job(clip, key)
                flow.insert(card.child, -1)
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

    def _ensure_meta_worker(self) -> None:
        if self._meta_worker is not None and self._meta_worker.is_alive():
            return
        self._meta_worker = threading.Thread(
            target=self._meta_worker_loop, daemon=True, name="bm-meta"
        )
        self._meta_worker.start()

    def _schedule_meta_job(self, clip: Clip, key: tuple[str, int, int]) -> None:
        if key in self._pending_jobs:
            return
        self._pending_jobs.add(key)
        self._ensure_meta_worker()
        self._meta_queue.put((clip, key))

    def _meta_worker_loop(self) -> None:
        while True:
            job = self._meta_queue.get()
            if job is None:
                return
            clip, key = job
            try:
                while not self._ui_active and not self._closed:
                    self._active_event.wait(1.0)
                if self._closed:
                    continue
                self._process_meta_job(clip, key)
            except Exception as exc:  # noqa: BLE001
                _log_gui(f"Metadata job failed for {clip.name}: {exc!r}")
            finally:
                self._pending_jobs.discard(key)

    def _process_meta_job(self, clip: Clip, key: tuple[str, int, int]) -> None:
        known = self._meta_cache.get(key)
        duration: Optional[float] = None
        thumb: Optional[Path] = None
        fps: Optional[float] = None
        if known is not None:
            duration, thumb, fps = known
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
            # Thumbnail first so the card gets a picture immediately; probing
            # metadata can happen while the user already sees it.
            thumb = generate_thumbnail(clip.path, thumb_path, duration)
        if self._closed:
            return
        if thumb is not None:
            self._meta_cache[key] = (duration, thumb, fps)
            if duration is None or fps is None:
                self._post(self._meta_ready, key)
        if duration is None or fps is None:
            probed_duration, fps = probe_clip_timing(clip.path)
            if duration is None:
                duration = probed_duration
        if self._closed:
            return
        self._meta_cache[key] = (duration, thumb, fps)
        self._post(self._meta_ready, key)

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
        card.set_meta(*meta)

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
            self._texture_cache.move_to_end(key)
            return cached
        try:
            texture = Gdk.Texture.new_from_filename(key)
        except (GLib.Error, OSError) as exc:
            _log_gui(f"Could not load thumbnail {thumb}: {exc}")
            return None
        while len(self._texture_cache) >= TEXTURE_CACHE_LIMIT:
            try:
                self._texture_cache.popitem(last=False)
            except KeyError:
                break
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
            self._duration_cache.pop(key, None)
        if stale:
            self._schedule_duration_save()

    # ----------------------------------------------------------- categories
    def _set_dialog(self, dialog: Adw.Window) -> None:
        dialog.add_css_class("app-dialog")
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

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        box.set_margin_top(16)
        box.set_margin_bottom(16)
        box.set_margin_start(16)
        box.set_margin_end(16)
        entry_list = Gtk.ListBox()
        entry_list.add_css_class("boxed-list")
        entry_list.set_selection_mode(Gtk.SelectionMode.NONE)
        name_row, entry = theme.inline_entry_row("Category name")
        entry_list.append(name_row)
        color_combo = theme.inline_combo_row(12)
        color_combo.set_title("Color")
        color_combo.set_model(
            Gtk.StringList.new(
                [label for _key, label, _hex in categories.CATEGORY_COLORS]
            )
        )
        color_combo.set_selected(0)
        entry_list.append(color_combo)
        icon_combo = theme.inline_combo_row(12)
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
        color_combo = theme.inline_combo_row(12)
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
        icon_combo = theme.inline_combo_row(12)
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
        name_row, entry = theme.inline_entry_row("Category name")
        entry.set_text(old_name)
        entry_list.append(name_row)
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
            popover.set_position(Gtk.PositionType.RIGHT)
        except Exception as exc:  # noqa: BLE001
            _log_gui(f"Could not anchor clip context menu: {exc!r}")
            return
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        box.add_css_class("clip-context-menu")

        def add_item(label: str, callback: Callable[[], Any]) -> Gtk.Button:
            button = Gtk.Button(label=label)
            button.add_css_class("flat")
            button.get_child().set_xalign(0.0)

            def clicked(*_args: Any) -> None:
                try:
                    popover.popdown()
                except Exception:
                    pass
                callback()

            button.connect("clicked", clicked)
            box.append(button)
            return button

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
        add_item("Delete…", lambda: self._confirm_delete(clip)).add_css_class("clip-delete")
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
        start_row.set_width_chars(7)
        start_row.set_max_width_chars(7)
        start_row.set_title("Start")
        start_row.set_subtitle("Seconds from the beginning")
        end_row = Adw.SpinRow.new(end_adjustment, 0.1, 2)
        end_row.set_width_chars(7)
        end_row.set_max_width_chars(7)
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
        name_row, entry = theme.inline_entry_row("Clip filename")
        entry.set_text(clip.name)
        entry_list.append(name_row)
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
            # A minimized tray-only gallery keeps one initial status/daemon
            # check, then parks until the window is mapped again.
            if not first and not self._ui_active:
                self._poll_wake.wait()
                self._poll_wake.clear()
                continue
            status = client.daemon_status(timeout=0.6)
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
            state = str((status or {}).get("state") or "")
            delay = (
                GALLERY_POLL_ACTIVE_SECONDS
                if state in ("running", "starting")
                else GALLERY_POLL_IDLE_SECONDS
            )
            self._poll_wake.wait(delay)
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
