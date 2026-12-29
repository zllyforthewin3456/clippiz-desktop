"""In-app clip player for Clippiz (GTK4 + libadwaita).

The host's GStreamer installation has no video decoder / sink plugins and no
embedded GTK media widget, so the player uses the FFmpeg binaries that
Clippiz already requires:

* ``ffmpeg`` decodes the clip to scaled raw RGBA frames (up to 960x540) which
  are wrapped in ``Gdk.MemoryTexture`` and painted by ``Gtk.Picture``.
* ``ffplay -nodisp`` plays the audio stream only, started/stopped in step with
  the video process.

The window provides a YouTube-style control bar: play/pause, 10-second skip
buttons, frame stepping, playback speed, loop, a clickable/draggable progress
bar, time display, volume slider, mute, fullscreen, media info, and keyboard
shortcuts (Space/K, Left/J, Right/L, Home, End, M, F/F11). Volume/mute, window
size/fullscreen and per-clip resume positions are remembered between launches.
"""

from __future__ import annotations

import json
import logging
import math
import os
import shutil
import signal
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable, Optional

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, GLib, GObject, Gtk, Pango  # noqa: E402

from . import config, desktop, frame, paths, player_state, theme  # noqa: E402
from .media import format_fps, format_size, parse_frame_rate  # noqa: E402

log = logging.getLogger("clippiz.player")

AUDIO_ENABLED = os.environ.get("CLIPPIZ_PLAYER_AUDIO", "1") != "0"
MAX_VIDEO_WIDTH = 960
MAX_VIDEO_HEIGHT = 540
SKIP_SECONDS = 10.0
LONG_SKIP_SECONDS = 60.0
FALLBACK_FPS = 30.0
PLAYBACK_SPEEDS = config.PLAYER_SPEED_CHOICES
DEFAULT_PLAYBACK_SPEED = config.PLAYER_DEFAULT_SPEED
POSITION_SAVE_INTERVAL = 1.0
PLAYER_TICK_MS = 250
# Cap per-player ffmpeg workers so playback does not fan out across every CPU
# core while a game/replay capture is using the machine.
DECODE_THREADS = max(1, min(2, os.cpu_count() or 2))

_CODEC_LABELS = {
    "h264": "H.264",
    "hevc": "H.265",
    "av1": "AV1",
    "vp8": "VP8",
    "vp9": "VP9",
    "mpeg2video": "MPEG-2",
    "mpeg4": "MPEG-4",
    "theora": "Theora",
    "aac": "AAC",
    "opus": "Opus",
    "vorbis": "Vorbis",
    "mp3": "MP3",
    "flac": "FLAC",
    "ac3": "AC-3",
    "eac3": "E-AC-3",
    "alac": "ALAC",
    "pcm_s16le": "PCM",
    "pcm_s24le": "PCM",
}

_PLAYER_CSS = b"""
.player-title { font-size: 0.95em; font-weight: 650; }
.player-stage, .player-picture {
    background-color: @video_bg;
    border-radius: 8px;
}
.player-stage { border: 1px solid @hairline; }
.player-controls {
    background-color: @bg_panel;
    border: 1px solid @hairline;
    border-radius: 8px;
    padding: 4px 8px 8px;
}
window.app-window button.player-control-button {
    min-width: 24px;
    min-height: 24px;
    padding: 4px;
}
window.app-window button.player-center-button {
    background-color: @video_scrim;
    border-color: @video_border;
    color: @video_ink;
    border-radius: 6px;
    padding: 8px;
}
window.app-window button.player-center-button:hover {
    background-color: @accent_bg_color;
    border-color: @accent_color;
}
window.app-window button.player-speed-button { min-width: 44px; }
.player-time { font-size: 0.9em; color: @ink; }
.player-skip-label, .player-frame-counter, .player-loading-detail, .clip-details-caption {
    font-size: 0.85em;
    color: @ink_muted;
}
.player-inspector {
    background-color: @bg_panel;
    border-left: 1px solid @hairline;
    padding: 16px 12px;
}
.inspector-field {
    padding: 12px 0;
}
.inspector-field + .inspector-field {
    border-top: 1px solid @hairline;
}
.player-timeline-labels {
    padding: 4px 8px 0;
}
.player-volume-scale trough { min-height: 4px; background-color: @hairline; }
.player-volume-scale highlight { background-color: @accent_color; }
.player-volume-scale slider { border-radius: 4px; box-shadow: none; }
.player-loading-label { font-weight: 650; }
.player-error {
    color: @error_color;
    background-color: @video_scrim;
    border: 1px solid @video_border;
    border-radius: 8px;
    padding: 8px 12px;
}
"""

_css_installed = False


def _install_player_css() -> None:
    global _css_installed
    theme.install_theme()
    if _css_installed:
        return
    display = Gdk.Display.get_default()
    if display is None:
        return
    provider = Gtk.CssProvider()
    try:
        if hasattr(provider, "load_from_string"):
            provider.load_from_string(_PLAYER_CSS.decode("utf-8"))
        else:
            provider.load_from_data(_PLAYER_CSS, -1)
        Gtk.StyleContext.add_provider_for_display(
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 3
        )
        _css_installed = True
    except (GLib.Error, TypeError) as exc:
        log.warning("Could not load player CSS: %s", exc)


def format_clock(seconds: Any) -> str:
    """Format a time value as M:SS or H:MM:SS for the player controls."""
    try:
        total = max(0, int(float(seconds or 0)))
    except (TypeError, ValueError):
        total = 0
    hours, rem = divmod(total, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{secs:02d}"
    return f"{minutes}:{secs:02d}"


def format_codec_name(name: Any) -> str:
    """Turn an ffprobe codec name into a compact display label."""
    if not isinstance(name, str):
        return ""
    cleaned = name.strip()
    if not cleaned:
        return ""
    return _CODEC_LABELS.get(cleaned.lower(), cleaned.upper() if len(cleaned) <= 4 else cleaned)


def format_media_info(info: dict[str, Any]) -> str:
    """Build the compact info line shown under the player controls."""
    parts: list[str] = []
    try:
        width = int(info.get("width") or 0)
        height = int(info.get("height") or 0)
    except (TypeError, ValueError):
        width = height = 0
    if width > 0 and height > 0:
        parts.append(f"{width}×{height}")
    fps = parse_frame_rate(info.get("fps"))
    if fps > 0:
        parts.append(f"{format_fps(fps)} fps")
    for key in ("video_codec", "audio_codec"):
        label = format_codec_name(info.get(key))
        if label:
            parts.append(label)
    return " · ".join(parts)


def probe_media(path: Path) -> dict[str, Any]:
    """Probe playback properties and file details with ffprobe."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe is not installed")
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,codec_name,width,height,duration,avg_frame_rate,"
        "r_frame_rate:format=duration,bit_rate",
        "-of",
        "json",
        str(path),
    ]
    result = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        timeout=10,
        check=False,
    )
    if result.returncode != 0:
        message = (result.stderr or result.stdout or "ffprobe failed").strip()
        raise RuntimeError(message.splitlines()[-1][:240])
    try:
        data = json.loads(result.stdout or "{}")
    except json.JSONDecodeError as exc:
        raise RuntimeError("ffprobe returned invalid data") from exc
    width = 0
    height = 0
    has_audio = False
    fps = 0.0
    video_codec = ""
    audio_codec = ""
    stream_duration = 0.0
    for stream in data.get("streams") or []:
        if not isinstance(stream, dict):
            continue
        kind = stream.get("codec_type")
        if kind == "video" and width <= 0:
            try:
                width = int(stream.get("width") or 0)
                height = int(stream.get("height") or 0)
            except (TypeError, ValueError):
                width = height = 0
            if not video_codec:
                raw_codec = stream.get("codec_name")
                if isinstance(raw_codec, str):
                    video_codec = raw_codec.strip()
            if fps <= 0:
                fps = parse_frame_rate(stream.get("avg_frame_rate"))
                if fps <= 0:
                    fps = parse_frame_rate(stream.get("r_frame_rate"))
            try:
                stream_duration = max(
                    stream_duration, float(stream.get("duration") or 0.0)
                )
            except (TypeError, ValueError):
                pass
        elif kind == "audio":
            has_audio = True
            if not audio_codec:
                raw_codec = stream.get("codec_name")
                if isinstance(raw_codec, str):
                    audio_codec = raw_codec.strip()
    if width <= 0 or height <= 0:
        raise RuntimeError("The clip has no video stream")
    file_info = data.get("format") or {}
    duration = 0.0
    try:
        raw_format_duration = float(file_info.get("duration") or 0.0)
        if math.isfinite(raw_format_duration) and raw_format_duration > 0:
            duration = raw_format_duration
    except (TypeError, ValueError):
        pass
    if duration <= 0 and math.isfinite(stream_duration) and stream_duration > 0:
        duration = stream_duration
    try:
        bit_rate = max(0, int(file_info.get("bit_rate") or 0))
    except (TypeError, ValueError, OverflowError):
        bit_rate = 0
    scale = min(1.0, MAX_VIDEO_WIDTH / width, MAX_VIDEO_HEIGHT / height)
    out_w = max(2, int(width * scale) & ~1)
    out_h = max(2, int(height * scale) & ~1)
    return {
        "width": width,
        "height": height,
        "out_w": out_w,
        "out_h": out_h,
        "duration": max(0.0, duration),
        "has_audio": has_audio,
        "fps": fps,
        "video_codec": video_codec,
        "audio_codec": audio_codec,
        "bit_rate": bit_rate,
    }


def format_playback_speed(speed: float) -> str:
    """Compact label for the speed button (e.g. ``1×``, ``0.25×``)."""
    return f"{float(speed):g}×"


def next_playback_speed(speed: float) -> float:
    """Return the next speed in the cycle, wrapping around."""
    try:
        index = PLAYBACK_SPEEDS.index(float(speed))
    except ValueError:
        index = min(
            range(len(PLAYBACK_SPEEDS)),
            key=lambda idx: abs(PLAYBACK_SPEEDS[idx] - float(speed)),
        )
    return PLAYBACK_SPEEDS[(index + 1) % len(PLAYBACK_SPEEDS)]


def atempo_filter(speed: float) -> str:
    """Build an ffmpeg ``atempo`` chain supporting rates below 0.5x/above 2x."""
    try:
        rate = float(speed)
    except (TypeError, ValueError, OverflowError):
        rate = 1.0
    if not math.isfinite(rate) or rate <= 0:
        rate = 1.0
    filters: list[str] = []
    remaining = rate
    while remaining < 0.5 - 1e-9:
        filters.append("atempo=0.5")
        remaining /= 0.5
    while remaining > 2.0 + 1e-9:
        filters.append("atempo=2")
        remaining /= 2.0
    if abs(remaining - 1.0) > 1e-6 or not filters:
        filters.append(f"atempo={remaining:g}")
    return ",".join(filters)


def _terminate_proc(proc: Optional[subprocess.Popen]) -> None:
    """Stop a player child process, resuming it first if it was SIGSTOPped."""
    if proc is None:
        return
    try:
        if proc.poll() is None:
            try:
                os.kill(proc.pid, signal.SIGCONT)
            except OSError:
                pass
            proc.terminate()
            try:
                proc.wait(timeout=0.3)
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except OSError:
                    pass
                try:
                    proc.wait(timeout=0.3)
                except subprocess.TimeoutExpired:
                    pass
    except OSError:
        pass


class _ProgressBar(Gtk.DrawingArea):
    """Custom seek bar: click anywhere or drag to scrub, like a video site."""

    PAD = 9.0

    def __init__(
        self,
        on_preview: Callable[[float], None],
        on_seek: Callable[[float], None],
    ) -> None:
        super().__init__()
        self.set_hexpand(True)
        self.set_content_height(26)
        self.set_size_request(-1, 26)
        self.set_draw_func(self._draw)
        self._on_preview = on_preview
        self._on_seek = on_seek
        self._fraction = 0.0
        self._hover = False
        self._pressed = False
        try:
            self.set_cursor(Gdk.Cursor.new_from_name("pointer", None))
        except Exception:  # noqa: BLE001 - cursor is cosmetic
            pass

        click = Gtk.GestureClick()
        click.set_button(1)
        click.connect("pressed", self._on_pressed)
        click.connect("released", self._on_released)
        click.connect("cancel", self._on_cancel)
        self.add_controller(click)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("enter", self._on_enter)
        motion.connect("leave", self._on_leave)
        self.add_controller(motion)

    @property
    def pressed(self) -> bool:
        return self._pressed

    def get_fraction(self) -> float:
        return self._fraction

    def set_fraction(self, fraction: float) -> None:
        if self._pressed:
            return
        fraction = min(1.0, max(0.0, float(fraction or 0.0)))
        if abs(fraction - self._fraction) > 0.0001:
            self._fraction = fraction
            self.queue_draw()

    def _fraction_from_x(self, x: float) -> float:
        usable = max(1.0, self.get_width() - 2 * self.PAD)
        return min(1.0, max(0.0, (x - self.PAD) / usable))

    def _set_from_x(self, x: float) -> None:
        self._fraction = self._fraction_from_x(x)
        self.queue_draw()
        self._on_preview(self._fraction)

    def _on_pressed(self, _gesture: Any, _n_press: int, x: float, _y: float) -> None:
        self._pressed = True
        self._set_from_x(x)

    def _on_motion(self, _controller: Any, x: float, _y: float) -> None:
        if self._pressed:
            self._set_from_x(x)

    def _on_released(self, _gesture: Any, _n_press: int, _x: float, _y: float) -> None:
        if self._pressed:
            self._pressed = False
            self._on_seek(self._fraction)

    def _on_cancel(self, _gesture: Any, _sequence: Any) -> None:
        self._pressed = False
        self.queue_draw()

    def _on_enter(self, _controller: Any, _x: float, _y: float) -> None:
        self._hover = True
        self.queue_draw()

    def _on_leave(self, _controller: Any) -> None:
        self._hover = False
        if not self._pressed:
            self.queue_draw()

    def _draw(self, _area: Any, cr: Any, width: int, height: int) -> None:
        cy = height / 2.0
        x0 = self.PAD
        x1 = max(x0 + 1.0, width - self.PAD)
        x = x0 + (x1 - x0) * self._fraction
        active = self._hover or self._pressed
        style = self.get_style_context()
        _, ink = style.lookup_color("ink")
        _, accent = style.lookup_color("accent_color")
        cr.set_line_cap(cairo.LINE_CAP_BUTT)
        cr.set_line_width(3.0 if active else 2.0)
        cr.set_source_rgba(ink.red, ink.green, ink.blue, 0.20)
        cr.move_to(x0, cy)
        cr.line_to(x1, cy)
        cr.stroke()
        if self._fraction > 0:
            cr.set_source_rgba(accent.red, accent.green, accent.blue, 1.0)
            cr.move_to(x0, cy)
            cr.line_to(x, cy)
            cr.stroke()
        half = 5.0 if active else 4.0
        cr.set_source_rgba(ink.red, ink.green, ink.blue, 1.0)
        cr.rectangle(x - half, cy - half, half * 2, half * 2)
        cr.fill()


class PlayerWindow(Adw.Window):
    """A GTK window that plays one clip with in-window seek controls."""

    def __init__(
        self,
        path: Path,
        title: Optional[str] = None,
        parent: Optional[Gtk.Window] = None,
        duration: Optional[float] = None,
    ) -> None:
        super().__init__()
        _install_player_css()
        self.path = Path(path)
        self.clip_name = title or self.path.name
        self._closing = False
        self._playing = False
        self._muted = False
        self._volume = 100
        self._speed = DEFAULT_PLAYBACK_SPEED
        self._loop = False
        self._fullscreen = False
        self._fullscreen_restored = False
        self._media_error: Optional[str] = None
        self._hotkeys_enabled = True
        self._hotkeys: dict[str, str] = {}
        self._hotkey_labels: dict[str, str] = {}
        self._fps = FALLBACK_FPS
        self._source_fps = 0.0
        self._video_codec = ""
        self._audio_codec = ""
        self._info_text = ""
        self._bit_rate = 0
        self._window_width = config.PLAYER_DEFAULT_WIDTH
        self._window_height = config.PLAYER_DEFAULT_HEIGHT
        self._windowed_size = (self._window_width, self._window_height)
        cfg = self._read_config()
        self._load_hotkey_config(cfg)
        self._apply_player_preferences(cfg)

        self._duration = max(0.0, float(duration or 0.0))
        self._has_audio = False
        self._out_w = 640
        self._out_h = 360
        self._src_w = 0
        self._src_h = 0
        try:
            info = probe_media(self.path)
            self._duration = float(info.get("duration") or self._duration)
            self._has_audio = bool(info.get("has_audio"))
            self._out_w = int(info["out_w"])
            self._out_h = int(info["out_h"])
            self._src_w = int(info["width"])
            self._src_h = int(info["height"])
            self._source_fps = parse_frame_rate(info.get("fps"))
            if self._source_fps > 0:
                self._fps = self._source_fps
            self._video_codec = str(info.get("video_codec") or "")
            self._audio_codec = str(info.get("audio_codec") or "")
            self._bit_rate = info.get("bit_rate", 0)
            self._info_text = format_media_info(info)
        except Exception as exc:  # noqa: BLE001 - shown to the user
            self._media_error = str(exc) or exc.__class__.__name__
        if not shutil.which("ffmpeg"):
            self._media_error = "ffmpeg is not installed"

        self._pos_at_start = 0.0
        self._start_clock: Optional[float] = None
        self._video_proc: Optional[subprocess.Popen] = None
        self._video_gen = 0
        self._audio_proc: Optional[subprocess.Popen] = None
        self._audio_gen = 0
        self._processes_paused = False
        self._preview_proc: Optional[subprocess.Popen] = None
        self._preview_gen = 0
        self._pending_frame: Optional[bytes] = None
        self._frame_scheduled = False
        self._frame_lock = threading.Lock()
        self._frame_count = 0
        self._tick_id: Optional[int] = None
        self._saving_frame = False
        self._pending_volume_save_id = 0
        self._pending_volume_value: Optional[int] = None
        self._last_volume_config_save = 0.0
        self._pending_volume_apply_id = 0
        self._last_position_save = time.monotonic()
        self._resume_start_pos = 0.0
        if self._media_error is None and self._duration > 0:
            self._resume_start_pos = player_state.resume_position_for(
                self.path, self._duration
            )

        self.set_title(f"{theme.active_app_name()} — {self.clip_name}")
        self.add_css_class("app-window")
        self.set_default_size(self._window_width, self._window_height)
        self.set_size_request(config.PLAYER_MIN_WIDTH, config.PLAYER_MIN_HEIGHT)
        if parent is not None:
            self.set_transient_for(parent)
        self.set_modal(False)

        self._build_ui()

        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_controller)
        self.connect("close-request", self._on_close_request)

        self._tick_id = GLib.timeout_add(PLAYER_TICK_MS, self._tick)
        if self._media_error:
            self._show_error(self._media_error)
        else:
            self._play_from(self._resume_start_pos, playing=True)
        if self._fullscreen:
            GLib.timeout_add(50, self._apply_startup_fullscreen)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        header = Adw.HeaderBar()
        header.add_css_class("app-header")
        header.pack_start(theme.make_app_logo(24))
        title_label = Gtk.Label(label=self.clip_name)
        title_label.add_css_class("player-title")
        title_label.set_single_line_mode(True)
        title_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        title_label.set_max_width_chars(48)
        title_label.set_tooltip_text(self.clip_name)
        header.set_title_widget(title_label)
        self._copy_path_btn = Gtk.Button.new_from_icon_name("edit-copy-symbolic")
        self._copy_path_btn.add_css_class("flat")
        self._copy_path_btn.set_tooltip_text("Copy clip path")
        self._copy_path_btn.connect("clicked", lambda *_: self._copy_clip_path())
        header.pack_end(self._copy_path_btn)
        self._reveal_btn = Gtk.Button.new_from_icon_name("folder-open-symbolic")
        self._reveal_btn.add_css_class("flat")
        self._reveal_btn.set_tooltip_text("Show clip in file manager")
        self._reveal_btn.connect("clicked", lambda *_: self._reveal_clip())
        header.pack_end(self._reveal_btn)
        self._details_btn = Gtk.ToggleButton()
        self._details_btn.set_icon_name("document-properties-symbolic")
        self._details_btn.add_css_class("flat")
        self._details_btn.set_tooltip_text("Clip details")
        header.pack_end(self._details_btn)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.set_margin_top(12)
        root.set_margin_bottom(12)
        root.set_margin_start(12)
        root.set_margin_end(12)
        root.set_hexpand(True)
        root.set_vexpand(True)

        stage = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        stage.add_css_class("player-stage")
        stage.set_overflow(Gtk.Overflow.HIDDEN)
        stage.set_hexpand(True)
        stage.set_vexpand(True)

        self._overlay = Gtk.Overlay()
        self._overlay.set_hexpand(True)
        self._overlay.set_vexpand(True)

        self._picture = Gtk.Picture()
        self._picture.add_css_class("player-picture")
        self._picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._picture.set_can_shrink(True)
        self._picture.set_hexpand(True)
        self._picture.set_vexpand(True)
        picture_click = Gtk.GestureClick()
        picture_click.set_button(1)
        picture_click.connect("released", self._on_picture_clicked)
        self._picture.add_controller(picture_click)
        try:
            scroll = Gtk.EventControllerScroll.new(Gtk.EventControllerScrollFlags.VERTICAL)
            scroll.connect("scroll", self._on_scroll)
            self._overlay.add_controller(scroll)
        except Exception:
            pass
        self._overlay.set_child(self._picture)

        self._loading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        self._loading.set_halign(Gtk.Align.CENTER)
        self._loading.set_valign(Gtk.Align.CENTER)
        self._loading.set_can_target(False)
        self._spinner = Gtk.Spinner()
        self._spinner.set_size_request(32, 32)
        loading_label = Gtk.Label(label="Loading clip…")
        loading_label.add_css_class("player-loading-label")
        loading_detail = Gtk.Label(label=self.clip_name)
        loading_detail.add_css_class("player-loading-detail")
        loading_detail.add_css_class("mono")
        loading_detail.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        loading_detail.set_max_width_chars(48)
        loading_detail.set_single_line_mode(True)
        self._loading.append(self._spinner)
        self._loading.append(loading_label)
        self._loading.append(loading_detail)
        self._loading.set_visible(bool(self._media_error is None))
        if self._media_error is None:
            self._spinner.start()
        self._overlay.add_overlay(self._loading)

        self._error_label = Gtk.Label()
        self._error_label.add_css_class("player-error")
        self._error_label.set_wrap(True)
        self._error_label.set_max_width_chars(60)
        self._error_label.set_halign(Gtk.Align.CENTER)
        self._error_label.set_valign(Gtk.Align.CENTER)
        self._error_label.set_can_target(False)
        self._error_label.set_visible(False)
        self._overlay.add_overlay(self._error_label)

        self._center_btn = Gtk.Button()
        self._center_btn.add_css_class("player-center-button")
        self._center_btn.set_halign(Gtk.Align.CENTER)
        self._center_btn.set_valign(Gtk.Align.CENTER)
        self._center_btn.set_tooltip_text("Play (Space)")
        self._center_icon = Gtk.Image.new_from_icon_name("media-playback-start-symbolic")
        self._center_icon.set_pixel_size(24)
        self._center_btn.set_child(self._center_icon)
        self._center_btn.connect("clicked", lambda *_: self._toggle_play())
        self._overlay.add_overlay(self._center_btn)

        stage.append(self._overlay)
        workspace = Gtk.Box(spacing=0, vexpand=True)
        workspace.append(stage)
        self._inspector = Gtk.Revealer(
            transition_type=Gtk.RevealerTransitionType.SLIDE_LEFT, transition_duration=120
        )
        inspector_panel = self._build_clip_details()
        inspector_panel.set_margin_start(12)
        self._inspector.set_child(inspector_panel)
        workspace.append(self._inspector)
        self._details_btn.bind_property(
            "active", self._inspector, "reveal-child", GObject.BindingFlags.SYNC_CREATE
        )
        root.append(workspace)

        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        controls.add_css_class("player-controls")
        controls.set_hexpand(True)

        timeline_labels = Gtk.Box(spacing=8)
        timeline_labels.add_css_class("player-timeline-labels")
        self._time_label = Gtk.Label(label="0:00 / 0:00", xalign=0.0, hexpand=True)
        self._time_label.add_css_class("player-time")
        self._time_label.add_css_class("mono")
        timeline_labels.append(self._time_label)
        self._frame_label = Gtk.Label(xalign=1.0)
        self._frame_label.add_css_class("player-frame-counter")
        self._frame_label.add_css_class("mono")
        self._frame_label.set_visible(self._source_fps > 0)
        self._frame_label.set_tooltip_text("Approximate frame at the clip’s reported frame rate")
        timeline_labels.append(self._frame_label)
        controls.append(timeline_labels)

        self._progress = _ProgressBar(
            on_preview=self._on_progress_preview,
            on_seek=self._on_progress_seek,
        )
        controls.append(self._progress)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        row.set_valign(Gtk.Align.CENTER)

        self._back_btn = self._make_skip_button(
            "media-skip-backward-symbolic", "Back 10 seconds (Left / J)", -SKIP_SECONDS
        )
        row.append(self._back_btn)

        self._play_btn = Gtk.Button()
        self._play_btn.add_css_class("player-control-button")
        self._play_btn.add_css_class("suggested-action")
        self._play_btn.set_tooltip_text("Pause (Space)")
        self._play_icon = Gtk.Image.new_from_icon_name("media-playback-pause-symbolic")
        self._play_icon.set_pixel_size(18)
        self._play_btn.set_child(self._play_icon)
        self._play_btn.connect("clicked", lambda *_: self._toggle_play())
        row.append(self._play_btn)

        self._forward_btn = self._make_skip_button(
            "media-skip-forward-symbolic", "Forward 10 seconds (Right / L)", SKIP_SECONDS
        )
        row.append(self._forward_btn)

        self._frame_back_btn = self._make_frame_button(
            "go-previous-symbolic", "Previous frame", -1
        )
        row.append(self._frame_back_btn)

        self._frame_forward_btn = self._make_frame_button(
            "go-next-symbolic", "Next frame", 1
        )
        row.append(self._frame_forward_btn)

        self._speed_btn = Gtk.Button(label=format_playback_speed(self._speed))
        self._speed_btn.add_css_class("player-control-button")
        self._speed_btn.add_css_class("player-speed-button")
        self._speed_btn.add_css_class("mono")
        self._speed_btn.connect("clicked", lambda *_: self._cycle_speed())
        row.append(self._speed_btn)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        row.append(spacer)

        audio_available = self._has_audio and AUDIO_ENABLED
        self._volume_scale = Gtk.Scale.new_with_range(
            Gtk.Orientation.HORIZONTAL, 0, 100, 1
        )
        self._volume_scale.add_css_class("player-volume-scale")
        self._volume_scale.set_draw_value(False)
        self._volume_scale.set_hexpand(False)
        self._volume_scale.set_size_request(84, -1)
        self._volume_scale.set_round_digits(0)
        self._volume_scale.set_value(self._volume)
        self._volume_scale.set_tooltip_text(f"Volume: {self._volume}%")
        self._volume_scale.connect("value-changed", self._on_volume_changed)
        self._volume_scale.set_visible(audio_available)
        row.append(self._volume_scale)

        self._mute_btn = Gtk.Button()
        self._mute_btn.add_css_class("player-control-button")
        self._mute_btn.add_css_class("flat")
        self._mute_btn.set_tooltip_text("Mute (M)")
        self._mute_icon = Gtk.Image.new_from_icon_name(
            "audio-volume-muted-symbolic" if self._muted else "audio-volume-high-symbolic"
        )
        self._mute_icon.set_pixel_size(18)
        self._mute_btn.set_child(self._mute_icon)
        self._mute_btn.connect("clicked", lambda *_: self._toggle_mute())
        self._mute_btn.set_visible(audio_available)
        row.append(self._mute_btn)

        self._frame_save_btn = Gtk.Button()
        self._frame_save_btn.add_css_class("player-control-button")
        self._frame_save_btn.add_css_class("flat")
        self._frame_save_btn.set_tooltip_text("Save current frame as JPEG")
        self._frame_save_icon = Gtk.Image.new_from_icon_name(
            "camera-photo-symbolic"
        )
        self._frame_save_icon.set_pixel_size(18)
        self._frame_save_btn.set_child(self._frame_save_icon)
        self._frame_save_btn.connect("clicked", lambda *_: self._save_frame())
        row.append(self._frame_save_btn)

        self._loop_btn = Gtk.ToggleButton()
        self._loop_btn.add_css_class("player-control-button")
        self._loop_btn.add_css_class("flat")
        self._loop_icon = Gtk.Image.new_from_icon_name("media-playlist-repeat-symbolic")
        self._loop_icon.set_pixel_size(18)
        self._loop_btn.set_child(self._loop_icon)
        self._loop_btn.set_active(self._loop)
        self._loop_btn.connect("toggled", self._on_loop_toggled)
        self._on_loop_toggled(self._loop_btn)
        row.append(self._loop_btn)

        self._fullscreen_btn = Gtk.Button()
        self._fullscreen_btn.add_css_class("player-control-button")
        self._fullscreen_btn.add_css_class("flat")
        self._fullscreen_btn.set_tooltip_text("Fullscreen (F / F11)")
        self._fullscreen_icon = Gtk.Image.new_from_icon_name("view-fullscreen-symbolic")
        self._fullscreen_icon.set_pixel_size(18)
        self._fullscreen_btn.set_child(self._fullscreen_icon)
        self._fullscreen_btn.connect("clicked", lambda *_: self._toggle_fullscreen())
        row.append(self._fullscreen_btn)

        controls.append(row)

        root.append(controls)
        self._toasts = Adw.ToastOverlay()
        self._toasts.set_child(root)
        toolbar.set_content(self._toasts)
        self.set_content(toolbar)
        self._update_shortcut_tooltips()
        self._update_speed_ui()
        self._update_mute_ui()
        self._update_fullscreen_ui()

        if self._media_error is not None:
            for widget in (
                self._back_btn,
                self._play_btn,
                self._forward_btn,
                self._frame_back_btn,
                self._frame_forward_btn,
                self._speed_btn,
                self._volume_scale,
                self._mute_btn,
                self._frame_save_btn,
                self._loop_btn,
                self._fullscreen_btn,
                self._progress,
            ):
                widget.set_sensitive(False)
            self._center_btn.set_visible(False)

    def _build_clip_details(self) -> Gtk.ScrolledWindow:
        scroller = Gtk.ScrolledWindow(width_request=204)
        scroller.add_css_class("player-inspector")
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        fields = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        scroller.set_child(fields)
        heading = Gtk.Label(label="Clip details", xalign=0.0)
        heading.add_css_class("preference-heading")
        heading.set_margin_bottom(8)
        fields.append(heading)
        fields.append(Gtk.Separator())

        try:
            size = format_size(self.path.stat().st_size)
        except OSError:
            size = "Unavailable"
        bitrate = f"{self._bit_rate / 1000:,.0f} kb/s" if self._bit_rate else "Unavailable"
        resolution = format_media_info(
            {"width": self._src_w, "height": self._src_h, "fps": self._source_fps}
        )
        codecs = " / ".join(filter(None, (
            format_codec_name(self._video_codec), format_codec_name(self._audio_codec),
        )))
        for key, value in (
            ("Resolution / rate", resolution or "Unavailable"),
            ("Codecs", codecs or "Unavailable"),
            ("Average bitrate", bitrate),
            ("File size", size),
            ("File path", str(self.path.absolute())),
        ):
            field = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            field.add_css_class("inspector-field")
            caption = Gtk.Label(label=key, xalign=0.0)
            caption.add_css_class("clip-details-caption")
            field.append(caption)
            text = Gtk.Label(label=value, xalign=0.0, selectable=True)
            text.add_css_class("mono")
            text.set_single_line_mode(True)
            text.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
            text.set_max_width_chars(20)
            text.set_tooltip_text(value)
            field.append(text)
            fields.append(field)
        return scroller

    def _make_skip_button(self, icon_name: str, tooltip: str, delta: float) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("player-control-button")
        button.add_css_class("flat")
        button.set_tooltip_text(tooltip)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name(icon_name)
        icon.set_pixel_size(18)
        label = Gtk.Label(label=str(int(abs(delta))))
        label.add_css_class("player-skip-label")
        label.add_css_class("mono")
        box.append(icon)
        box.append(label)
        button.set_child(box)
        button.connect("clicked", lambda *_: self._skip(delta))
        return button

    def _make_frame_button(
        self, icon_name: str, tooltip: str, direction: int
    ) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("player-control-button")
        button.add_css_class("flat")
        button.set_tooltip_text(tooltip)
        icon = Gtk.Image.new_from_icon_name(icon_name)
        icon.set_pixel_size(16)
        button.set_child(icon)
        button.connect("clicked", lambda *_: self._step_frame(direction))
        return button

    # ------------------------------------------------------------- helpers
    def _read_config(self) -> dict:
        try:
            cfg = config.load_config()
            if isinstance(cfg, dict):
                return cfg
        except Exception:  # noqa: BLE001 - player still works with defaults
            pass
        return config.normalize_config({})

    def _update_config(self, **updates: Any) -> None:
        try:
            config.update_config(**updates)
        except Exception as exc:  # noqa: BLE001 - persistence must not break playback
            log.warning("Could not save player preferences: %s", exc)

    def _save_volume_preference(self, value: int) -> None:
        now = time.monotonic()
        if (
            not self._pending_volume_save_id
            and now - self._last_volume_config_save >= 0.25
        ):
            self._last_volume_config_save = now
            self._update_config(player_volume=int(value))
            return
        self._pending_volume_value = int(value)
        if self._pending_volume_save_id:
            try:
                GLib.source_remove(self._pending_volume_save_id)
            except Exception:  # noqa: BLE001
                pass
        self._pending_volume_save_id = GLib.timeout_add(
            250, self._flush_volume_preference
        )

    def _flush_volume_preference(self) -> bool:
        self._pending_volume_save_id = 0
        value = self._pending_volume_value
        self._pending_volume_value = None
        if value is not None:
            self._last_volume_config_save = time.monotonic()
            self._update_config(player_volume=int(value))
        return GLib.SOURCE_REMOVE

    def _schedule_volume_apply(self) -> None:
        if self._pending_volume_apply_id:
            try:
                GLib.source_remove(self._pending_volume_apply_id)
            except Exception:  # noqa: BLE001
                pass
        self._pending_volume_apply_id = GLib.timeout_add(
            80, self._flush_volume_apply
        )

    def _flush_volume_apply(self) -> bool:
        self._pending_volume_apply_id = 0
        self._apply_volume_live()
        return GLib.SOURCE_REMOVE

    def _apply_player_preferences(self, cfg: dict) -> None:
        try:
            volume = int(cfg.get("player_volume", 100))
        except (TypeError, ValueError, OverflowError):
            volume = 100
        self._volume = max(0, min(100, volume))
        self._muted = bool(cfg.get("player_muted", False))
        try:
            self._speed = config.validate_player_speed(
                cfg.get("player_speed", config.PLAYER_DEFAULT_SPEED)
            )
        except ValueError:
            self._speed = config.PLAYER_DEFAULT_SPEED
        self._loop = bool(cfg.get("player_loop", False))
        try:
            width = int(cfg.get("player_width", config.PLAYER_DEFAULT_WIDTH))
        except (TypeError, ValueError, OverflowError):
            width = config.PLAYER_DEFAULT_WIDTH
        try:
            height = int(cfg.get("player_height", config.PLAYER_DEFAULT_HEIGHT))
        except (TypeError, ValueError, OverflowError):
            height = config.PLAYER_DEFAULT_HEIGHT
        self._window_width = max(
            config.PLAYER_MIN_WIDTH, min(config.PLAYER_MAX_WIDTH, width)
        )
        self._window_height = max(
            config.PLAYER_MIN_HEIGHT, min(config.PLAYER_MAX_HEIGHT, height)
        )
        self._windowed_size = (self._window_width, self._window_height)
        self._fullscreen = bool(cfg.get("player_fullscreen", False))

    def _load_hotkey_config(self, cfg: Optional[dict] = None) -> None:
        if cfg is None:
            cfg = self._read_config()
        self._hotkeys_enabled = bool(cfg.get("player_hotkeys_enabled", True))
        self._hotkeys = {}
        self._hotkey_labels = {}
        for action, _label in config.PLAYER_HOTKEY_ACTIONS:
            key_name = f"player_hotkey_{action}"
            raw = cfg.get(key_name, config.PLAYER_HOTKEY_DEFAULTS[action])
            try:
                key = config.validate_player_hotkey(raw)
            except ValueError:
                key = config.PLAYER_HOTKEY_DEFAULTS[action]
            self._hotkey_labels[action] = "" if key == "None" else key
            if key != "None" and key not in self._hotkeys:
                self._hotkeys[key] = action

    def reload_hotkeys(self, cfg: Optional[dict] = None) -> None:
        """Reload configurable player shortcuts (e.g. after Settings Apply)."""
        self._load_hotkey_config(cfg)
        self._update_shortcut_tooltips()

    def _shortcut_hint(self, action: str) -> str:
        key = self._hotkey_labels.get(action, "")
        if self._hotkeys_enabled and key:
            return f" ({key})"
        return ""

    def _update_shortcut_tooltips(self) -> None:
        self._back_btn.set_tooltip_text(
            "Back 10 seconds" + self._shortcut_hint("skip_back")
        )
        self._forward_btn.set_tooltip_text(
            "Forward 10 seconds" + self._shortcut_hint("skip_forward")
        )
        self._update_fullscreen_ui()
        self._update_mute_ui()
        self._frame_back_btn.set_tooltip_text(
            "Previous frame" + self._shortcut_hint("frame_back")
        )
        self._frame_forward_btn.set_tooltip_text(
            "Next frame" + self._shortcut_hint("frame_forward")
        )
        self._update_frame_save_ui()
        self._update_loop_ui()
        self._update_speed_ui()
        self._update_volume_ui()
        self._update_play_controls()

    def _update_volume_ui(self) -> None:
        hint_down = self._shortcut_hint("volume_down").strip(" ()")
        hint_up = self._shortcut_hint("volume_up").strip(" ()")
        if hint_down or hint_up:
            label = f"{self._volume}% ({hint_down}/{hint_up})".strip("/")
            self._volume_scale.set_tooltip_text(f"Volume: {label}")
        else:
            self._volume_scale.set_tooltip_text(f"Volume: {self._volume}%")

    def _update_frame_save_ui(self) -> None:
        self._frame_save_btn.set_tooltip_text(
            "Save current frame as JPEG" + self._shortcut_hint("save_frame")
        )

    def _update_speed_ui(self) -> None:
        label = format_playback_speed(self._speed)
        self._speed_btn.set_label(label)
        self._speed_btn.set_tooltip_text(
            f"Playback speed: {label}{self._shortcut_hint('speed_next')} (click to cycle)"
        )

    def _update_loop_ui(self) -> None:
        self._loop_btn.set_tooltip_text(
            ("Loop playback: on" if self._loop else "Loop playback: off")
            + self._shortcut_hint("loop_toggle")
        )

    def _update_mute_ui(self) -> None:
        self._mute_icon.set_from_icon_name(
            "audio-volume-muted-symbolic" if self._muted else "audio-volume-high-symbolic"
        )
        self._mute_btn.set_tooltip_text(
            ("Unmute" if self._muted else "Mute") + self._shortcut_hint("mute")
        )

    def _update_fullscreen_ui(self) -> None:
        self._fullscreen_icon.set_from_icon_name(
            "view-restore-symbolic" if self._fullscreen else "view-fullscreen-symbolic"
        )
        self._fullscreen_btn.set_tooltip_text(
            ("Exit fullscreen" if self._fullscreen else "Fullscreen")
            + self._shortcut_hint("fullscreen")
        )

    def _on_loop_toggled(self, button: Any) -> None:
        new_loop = bool(button.get_active())
        changed = new_loop != self._loop
        self._loop = new_loop
        self._update_loop_ui()
        if changed:
            self._update_config(player_loop=self._loop)

    def _cycle_speed(self) -> None:
        self._set_speed(next_playback_speed(self._speed))

    def _set_speed(self, speed: float) -> None:
        try:
            new_speed = float(speed)
        except (TypeError, ValueError, OverflowError):
            return
        if new_speed not in PLAYBACK_SPEEDS:
            return
        if self._media_error is not None:
            self._speed = new_speed
            self._update_speed_ui()
            self._update_config(player_speed=new_speed)
            return
        if abs(new_speed - self._speed) < 1e-9:
            self._update_speed_ui()
            return
        was_playing = self._playing
        position = self.current_pos() if was_playing else self._pos_at_start
        self._speed = new_speed
        self._update_speed_ui()
        self._update_config(player_speed=new_speed)
        if was_playing:
            self._play_from(position, playing=True)
        else:
            self._seek_to(position, keep_playing=False)

    def _step_frame(self, direction: int) -> None:
        if self._media_error is not None:
            return
        step = 1 if direction >= 0 else -1
        if self._playing:
            self._pause()
        frame_duration = 1.0 / self._fps if self._fps > 0 else 1.0 / FALLBACK_FPS
        target = self._clamp(self.current_pos() + step * frame_duration)
        self._seek_to(target, keep_playing=False)

    def _on_volume_changed(self, scale: Any) -> None:
        try:
            value = int(round(float(scale.get_value())))
        except (TypeError, ValueError, OverflowError):
            return
        value = max(0, min(100, value))
        if value == self._volume:
            self._update_volume_ui()
            return
        self._volume = value
        self._update_volume_ui()
        self._save_volume_preference(value)
        self._schedule_volume_apply()

    def _on_scroll(self, _controller: Any, _dx: float, dy: float) -> bool:
        if self._media_error is not None or not dy:
            return False
        self._change_volume(5 if dy < 0 else -5)
        return True

    def _change_volume(self, delta: int) -> None:
        target = max(0, min(100, int(self._volume) + int(delta)))
        if target == self._volume:
            return
        self._volume_scale.set_value(float(target))

    def _apply_volume_live(self) -> None:
        if self._media_error is not None:
            return
        if self._muted:
            return
        has_audio = (
            self._playing
            and not self._processes_paused
            and self._has_audio
            and AUDIO_ENABLED
        )
        self._stop_audio()
        if has_audio:
            self._start_audio(self.current_pos())

    def _capture_windowed_size(self) -> None:
        width = self.get_width()
        height = self.get_height()
        if width >= 100 and height >= 100:
            self._windowed_size = (width, height)

    def _save_geometry(self, capture_size: bool = True) -> None:
        if capture_size and not self._fullscreen:
            self._capture_windowed_size()
        width, height = self._windowed_size
        self._update_config(
            player_width=width,
            player_height=height,
            player_fullscreen=bool(self._fullscreen),
        )

    def _remember_position(self) -> None:
        if self._media_error is not None or self._duration <= 0:
            return
        position = self.current_pos()
        if (
            position <= player_state.RESUME_START_THRESHOLD
            or position >= self._duration - player_state.RESUME_END_THRESHOLD
        ):
            player_state.clear_position(self.path)
        else:
            player_state.save_position(self.path, round(position, 3))

    def _apply_startup_fullscreen(self) -> bool:
        if self._closing or not self._fullscreen:
            return False
        if not self.get_mapped():
            return True
        self.fullscreen()
        self._fullscreen_restored = True
        return False

    def _clamp(self, position: float) -> float:
        pos = float(position or 0.0)
        if not math.isfinite(pos):
            pos = 0.0
        if self._duration > 0:
            return min(self._duration, max(0.0, pos))
        return max(0.0, pos)

    def current_pos(self) -> float:
        if self._start_clock is not None:
            speed = self._speed if math.isfinite(self._speed) and self._speed > 0 else 1.0
            elapsed = (time.monotonic() - self._start_clock) * speed
            pos = self._pos_at_start + elapsed
        else:
            pos = self._pos_at_start
        return self._clamp(pos)

    def _log(self, message: str) -> None:
        try:
            paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            with open(paths.GUI_LOG, "a", encoding="utf-8", errors="replace") as fh:
                fh.write(f"{stamp} {message}\n")
        except OSError:
            pass

    def _toast(self, text: str, timeout: int = 3000) -> None:
        try:
            toast = Adw.Toast.new(text)
            toast.set_timeout(timeout)
            self._toasts.add_toast(toast)
        except Exception as exc:  # noqa: BLE001 - feedback is best-effort
            self._log(f"Player toast failed: {exc!r}")

    def _reveal_clip(self) -> None:
        if not self.path.is_file():
            self._toast("Clip file no longer exists", 3500)
            return
        if desktop.reveal_file_in_file_manager(self.path):
            return
        try:
            subprocess.Popen(
                ["xdg-open", str(self.path.parent)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            self._toast(f"Could not open folder: {exc}", 4500)

    def _copy_clip_path(self) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            self._toast("No display available to copy path", 3000)
            return
        try:
            display.get_clipboard().set(GObject.Value(str, str(self.path)))
            self._toast("Clip path copied", 1800)
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not copy clip path: {exc}", 4500)

    def _save_frame(self) -> None:
        if self._saving_frame or self._media_error is not None:
            return
        self._saving_frame = True
        try:
            self._frame_save_btn.set_sensitive(False)
        except Exception:
            pass
        position = self.current_pos()
        if self._duration > 0:
            # At the exact end (or after playback finishes) ffmpeg has no frame;
            # clamp just inside the final frame so Save frame still works.
            tail = max(0.05, 1.0 / max(self._fps, 1.0))
            position = min(position, max(0.0, self._duration - tail))

        def worker() -> None:
            result: Optional[Path] = None
            error = ""
            try:
                result = frame.extract_frame(self.path, position)
            except Exception as exc:  # noqa: BLE001 - report to the user
                error = str(exc) or exc.__class__.__name__
            GLib.idle_add(self._frame_saved, result, error)

        try:
            threading.Thread(
                target=worker, daemon=True, name="clippiz-frame"
            ).start()
        except Exception as exc:  # noqa: BLE001
            self._saving_frame = False
            try:
                self._frame_save_btn.set_sensitive(True)
            except Exception:
                pass
            self._toast(f"Could not start frame export: {exc}", 5000)

    def _frame_saved(self, result: Optional[Path], error: str) -> bool:
        if self._closing:
            return False
        self._saving_frame = False
        try:
            self._frame_save_btn.set_sensitive(True)
        except Exception:
            pass
        if error or result is None:
            self._toast(
                f"Could not save frame: {error or 'unknown error'}", 6000
            )
        else:
            self._toast(f"Frame saved: {result.name}", 4000)
        return False

    def _show_error(self, message: str) -> None:
        self._media_error = message
        self._playing = False
        self._start_clock = None
        self._error_label.set_label(message)
        self._error_label.set_visible(True)
        self._loading.set_visible(False)
        self._spinner.stop()
        self._center_btn.set_visible(False)
        for widget in (
            self._back_btn,
            self._play_btn,
            self._forward_btn,
            self._frame_back_btn,
            self._frame_forward_btn,
            self._speed_btn,
            self._volume_scale,
            self._mute_btn,
            self._frame_save_btn,
            self._loop_btn,
            self._fullscreen_btn,
            self._progress,
        ):
            widget.set_sensitive(False)
        self._log(f"Player error for {self.path}: {message}")

    def _update_time_label(self, position: Optional[float] = None) -> None:
        pos = self.current_pos() if position is None else position
        self._time_label.set_label(
            f"{format_clock(pos)} / {format_clock(self._duration)}"
        )
        if self._source_fps > 0:
            index = int(pos * self._source_fps)
            if self._duration > 0:
                index = min(index, math.ceil(self._duration * self._source_fps) - 1)
            self._frame_label.set_label(f"Frame ≈ {index + 1:,}")

    def _update_progress(self, position: Optional[float] = None) -> None:
        if self._duration <= 0:
            self._progress.set_fraction(0.0)
            return
        pos = self.current_pos() if position is None else position
        self._progress.set_fraction(min(1.0, max(0.0, pos / self._duration)))

    def _update_play_controls(self) -> None:
        playing = self._playing
        icon = "media-playback-pause-symbolic" if playing else "media-playback-start-symbolic"
        self._play_icon.set_from_icon_name(icon)
        self._center_icon.set_from_icon_name(icon)
        self._center_btn.set_visible(
            not playing and self._media_error is None and self._frame_count > 0
        )
        label = "Pause" if playing else "Play"
        hint = self._shortcut_hint("play_pause")
        self._play_btn.set_tooltip_text(label + hint)
        self._center_btn.set_tooltip_text(label + hint)

    # --------------------------------------------------------- playback API
    def _play_from(self, position: float, playing: bool = True) -> None:
        if self._media_error is not None:
            return
        self._stop_streams()
        self._cancel_preview()
        self._pos_at_start = self._clamp(position)
        self._start_clock = None
        self._playing = False
        if playing:
            self._playing = True
            self._start_clock = time.monotonic()
            self._last_position_save = time.monotonic()
            self._start_video(self._pos_at_start)
            self._start_audio(self._pos_at_start)
        else:
            self._show_preview_frame(self._pos_at_start)
        self._update_play_controls()
        self._update_time_label()
        self._update_progress()

    def _pause(self) -> None:
        if not self._playing:
            return
        self._pos_at_start = self.current_pos()
        self._start_clock = None
        self._playing = False
        # Stop decoder/audio children while paused instead of leaving them
        # resident; resume restarts cleanly from the saved position.
        self._stop_streams()
        self._update_play_controls()
        self._update_time_label()
        self._update_progress()
        self._remember_position()

    def _resume(self) -> None:
        if self._playing or self._media_error is not None:
            return
        if self._duration > 0 and self._pos_at_start >= self._duration - 0.05:
            self._play_from(0.0, playing=True)
            return
        has_paused_video = (
            self._processes_paused
            and self._video_proc is not None
            and self._video_proc.poll() is None
        )
        if has_paused_video:
            self._playing = True
            self._start_clock = time.monotonic()
            self._resume_streams()
            if (
                self._audio_proc is None
                and not self._muted
                and AUDIO_ENABLED
                and self._has_audio
            ):
                self._start_audio(self._pos_at_start)
            self._update_play_controls()
            self._update_time_label()
        else:
            self._play_from(self._pos_at_start, playing=True)

    def _toggle_play(self) -> None:
        if self._media_error is not None:
            return
        if self._playing:
            self._pause()
        else:
            self._resume()

    def _seek_to(self, position: float, keep_playing: Optional[bool] = None) -> None:
        if self._media_error is not None:
            return
        was_playing = self._playing if keep_playing is None else keep_playing
        target = self._clamp(position)
        self._stop_streams()
        self._cancel_preview()
        self._pos_at_start = target
        self._start_clock = None
        self._playing = False
        if was_playing:
            self._playing = True
            self._start_clock = time.monotonic()
            self._last_position_save = time.monotonic()
            self._start_video(target)
            self._start_audio(target)
        else:
            self._show_preview_frame(target)
        self._update_play_controls()
        self._update_time_label()
        self._update_progress()
        self._remember_position()

    def _skip(self, delta: float) -> None:
        if self._media_error is not None:
            return
        self._seek_to(self.current_pos() + delta)

    def _on_progress_preview(self, fraction: float) -> None:
        self._update_time_label(fraction * self._duration)

    def _on_progress_seek(self, fraction: float) -> None:
        self._seek_to(fraction * self._duration)

    def _on_picture_clicked(self, _gesture: Any, _n_press: int, _x: float, _y: float) -> None:
        self._toggle_play()

    # ------------------------------------------------------------- streams
    def _start_video(self, position: float) -> None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            self._show_error("ffmpeg is not installed")
            return
        self._video_gen += 1
        gen = self._video_gen
        frame_size = self._out_w * self._out_h * 4
        cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            str(DECODE_THREADS),
            "-filter_threads",
            "1",
            "-ss",
            f"{position:.3f}",
            "-readrate",
            f"{self._speed:g}",
            "-i",
            str(self.path),
            "-an",
            "-sn",
            "-vf",
            f"scale={self._out_w}:{self._out_h}",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-",
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                close_fds=True,
            )
        except OSError as exc:
            self._show_error(f"Could not start video playback: {exc}")
            return
        self._video_proc = proc
        self._processes_paused = False
        with self._frame_lock:
            self._pending_frame = None
            self._frame_scheduled = False
        threading.Thread(
            target=self._read_video,
            args=(proc, gen, frame_size),
            daemon=True,
            name="bm-player-video",
        ).start()

    def _read_video(
        self,
        proc: subprocess.Popen,
        gen: int,
        frame_size: int,
    ) -> None:
        stdout = proc.stdout
        try:
            while not self._closing and gen == self._video_gen:
                data = stdout.read(frame_size) if stdout is not None else b""
                if not data or len(data) < frame_size:
                    break
                schedule = False
                with self._frame_lock:
                    self._pending_frame = data
                    if not self._frame_scheduled:
                        self._frame_scheduled = True
                        schedule = True
                if schedule:
                    GLib.idle_add(self._deliver_pending_frame, gen)
        except (OSError, ValueError):
            pass
        finally:
            try:
                if stdout is not None:
                    stdout.close()
            except OSError:
                pass
        err = ""
        try:
            if proc.stderr is not None:
                err = proc.stderr.read().decode("utf-8", "replace")
        except (OSError, ValueError):
            pass
        finally:
            try:
                if proc.stderr is not None:
                    proc.stderr.close()
            except OSError:
                pass
        try:
            rc = proc.wait(timeout=2.0)
        except subprocess.TimeoutExpired:
            rc = -1
        if not self._closing:
            GLib.idle_add(self._on_video_finished, gen, rc, err)

    def _deliver_pending_frame(self, gen: int) -> bool:
        if self._closing or gen != self._video_gen:
            return False
        with self._frame_lock:
            data = self._pending_frame
            self._pending_frame = None
            self._frame_scheduled = False
        if not data:
            return False
        self._apply_frame(data)
        return False

    def _apply_frame(self, data: bytes) -> None:
        try:
            texture = Gdk.MemoryTexture.new(
                self._out_w,
                self._out_h,
                Gdk.MemoryFormat.R8G8B8A8,
                GLib.Bytes.new(data),
                self._out_w * 4,
            )
            self._picture.set_paintable(texture)
            self._texture = texture
            self._frame_count += 1
            if self._loading.get_visible():
                self._loading.set_visible(False)
                self._spinner.stop()
            self._update_play_controls()
        except Exception as exc:  # noqa: BLE001 - keep player alive
            self._log(f"Could not display frame: {exc!r}")

    def _on_video_finished(self, gen: int, rc: int, err: str) -> bool:
        if self._closing or gen != self._video_gen:
            return False
        self._video_proc = None
        self._stop_audio()
        self._processes_paused = False
        self._playing = False
        self._start_clock = None
        if rc not in (0, None) and err.strip():
            message = err.strip().splitlines()[-1]
            self._show_error(f"Playback error: {message[:220]}")
            return False
        natural_end = rc in (0, None)
        if natural_end:
            player_state.clear_position(self.path)
            if self._loop and self._duration > 0:
                self._play_from(0.0, playing=True)
                return False
        self._pos_at_start = self._duration if self._duration > 0 else self.current_pos()
        self._update_play_controls()
        self._update_time_label()
        self._progress.set_fraction(1.0 if self._duration > 0 else 0.0)
        return False

    def _show_preview_frame(self, position: float) -> None:
        ffmpeg = shutil.which("ffmpeg")
        if not ffmpeg:
            return
        self._preview_gen += 1
        gen = self._preview_gen
        frame_size = self._out_w * self._out_h * 4
        cmd = [
            ffmpeg,
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "1",
            "-filter_threads",
            "1",
            "-ss",
            f"{position:.3f}",
            "-i",
            str(self.path),
            "-frames:v",
            "1",
            "-an",
            "-sn",
            "-vf",
            f"scale={self._out_w}:{self._out_h}",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgba",
            "-",
        ]
        try:
            proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                close_fds=True,
            )
        except OSError:
            return
        self._preview_proc = proc
        threading.Thread(
            target=self._read_preview,
            args=(proc, gen, frame_size),
            daemon=True,
            name="bm-player-preview",
        ).start()

    def _read_preview(self, proc: subprocess.Popen, gen: int, frame_size: int) -> None:
        data = b""
        stdout = proc.stdout
        try:
            if stdout is not None:
                data = stdout.read(frame_size)
        except (OSError, ValueError):
            data = b""
        finally:
            try:
                if stdout is not None:
                    stdout.close()
            except OSError:
                pass
        try:
            proc.wait(timeout=1.0)
        except subprocess.TimeoutExpired:
            _terminate_proc(proc)
        if not self._closing and gen == self._preview_gen and len(data) == frame_size:
            GLib.idle_add(self._apply_preview_frame, gen, data)

    def _apply_preview_frame(self, gen: int, data: bytes) -> bool:
        if self._closing or gen != self._preview_gen:
            return False
        self._preview_proc = None
        self._apply_frame(data)
        return False

    def _cancel_preview(self) -> None:
        self._preview_gen += 1
        proc = self._preview_proc
        self._preview_proc = None
        _terminate_proc(proc)

    def _start_audio(self, position: float) -> None:
        if (
            not AUDIO_ENABLED
            or not self._has_audio
            or self._muted
            or self._closing
        ):
            return
        ffplay = shutil.which("ffplay")
        if not ffplay:
            return
        self._audio_gen += 1
        gen = self._audio_gen
        cmd = [
            ffplay,
            "-hide_banner",
            "-loglevel",
            "error",
            "-nodisp",
            "-autoexit",
            "-vn",
            "-volume",
            str(int(max(0, min(100, self._volume)))),
            "-af",
            atempo_filter(self._speed),
            "-ss",
            f"{position:.3f}",
            "-i",
            str(self.path),
        ]
        log_fh = None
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
                close_fds=True,
            )
        except OSError:
            if log_fh is not None:
                try:
                    log_fh.close()
                except OSError:
                    pass
            return
        self._audio_proc = proc
        threading.Thread(
            target=self._watch_audio,
            args=(proc, gen, log_fh),
            daemon=True,
            name="bm-player-audio",
        ).start()

    def _watch_audio(
        self,
        proc: subprocess.Popen,
        gen: int,
        log_fh: Any,
    ) -> None:
        try:
            proc.wait()
        except OSError:
            pass
        finally:
            if log_fh is not None:
                try:
                    log_fh.close()
                except OSError:
                    pass
        if not self._closing:
            GLib.idle_add(self._on_audio_finished, gen)

    def _on_audio_finished(self, gen: int) -> bool:
        if self._closing or gen != self._audio_gen:
            return False
        self._audio_proc = None
        return False

    def _stop_audio(self) -> None:
        self._audio_gen += 1
        proc = self._audio_proc
        self._audio_proc = None
        _terminate_proc(proc)

    def _pause_streams(self) -> None:
        if self._processes_paused:
            return
        for proc in (self._video_proc, self._audio_proc):
            if proc is not None and proc.poll() is None:
                try:
                    os.kill(proc.pid, signal.SIGSTOP)
                except OSError:
                    pass
        self._processes_paused = True

    def _resume_streams(self) -> None:
        if not self._processes_paused:
            return
        for proc in (self._video_proc, self._audio_proc):
            if proc is not None and proc.poll() is None:
                try:
                    os.kill(proc.pid, signal.SIGCONT)
                except OSError:
                    pass
        self._processes_paused = False

    def _stop_streams(self) -> None:
        was_paused = self._processes_paused
        self._processes_paused = False
        self._video_gen += 1
        video = self._video_proc
        self._video_proc = None
        self._audio_gen += 1
        audio = self._audio_proc
        self._audio_proc = None
        with self._frame_lock:
            self._pending_frame = None
            self._frame_scheduled = False
        for proc in (video, audio):
            if proc is not None:
                if was_paused and proc.poll() is None:
                    try:
                        os.kill(proc.pid, signal.SIGCONT)
                    except OSError:
                        pass
                _terminate_proc(proc)

    # ---------------------------------------------------------- extra input
    def _toggle_mute(self) -> None:
        if not (self._has_audio and AUDIO_ENABLED):
            return
        self._muted = not self._muted
        self._update_mute_ui()
        self._update_config(player_muted=self._muted)
        if self._muted:
            self._stop_audio()
        elif self._playing and not self._processes_paused:
            self._start_audio(self.current_pos())

    def _toggle_fullscreen(self) -> None:
        if not self._fullscreen:
            self._capture_windowed_size()
            self._fullscreen = True
            self.fullscreen()
        else:
            self._fullscreen = False
            self.unfullscreen()
        self._update_fullscreen_ui()
        self._save_geometry(capture_size=False)

    def _on_key_pressed(
        self,
        _controller: Any,
        keyval: int,
        _keycode: int,
        state: Any,
    ) -> bool:
        if self._closing or not self._hotkeys_enabled:
            return False
        if keyval == Gdk.KEY_Escape and self._fullscreen:
            self._toggle_fullscreen()
            return True
        if state & (Gdk.ModifierType.CONTROL_MASK | Gdk.ModifierType.ALT_MASK):
            return False
        key_name = Gdk.keyval_name(keyval)
        if not key_name:
            return False
        try:
            canonical = config.validate_player_hotkey(key_name)
        except ValueError:
            return False
        action = self._hotkeys.get(canonical)
        if action == "play_pause":
            self._toggle_play()
            return True
        if action == "skip_back":
            self._skip(-SKIP_SECONDS)
            return True
        if action == "skip_forward":
            self._skip(SKIP_SECONDS)
            return True
        if action == "skip_back_long":
            self._skip(-LONG_SKIP_SECONDS)
            return True
        if action == "skip_forward_long":
            self._skip(LONG_SKIP_SECONDS)
            return True
        if action == "frame_back":
            self._step_frame(-1)
            return True
        if action == "frame_forward":
            self._step_frame(1)
            return True
        if action == "mute":
            self._toggle_mute()
            return True
        if action == "volume_up":
            self._change_volume(5)
            return True
        if action == "volume_down":
            self._change_volume(-5)
            return True
        if action == "fullscreen":
            self._toggle_fullscreen()
            return True
        if action == "save_frame":
            self._save_frame()
            return True
        if action == "speed_next":
            self._cycle_speed()
            return True
        if action == "speed_reset":
            self._set_speed(1.0)
            return True
        if action == "loop_toggle":
            self._loop_btn.set_active(not self._loop_btn.get_active())
            return True
        if action == "jump_start":
            self._seek_to(0.0)
            return True
        if action == "jump_end":
            self._seek_to(self._duration)
            return True
        return False

    # ------------------------------------------------------------- lifecycle
    def _tick(self) -> bool:
        if self._closing:
            return False
        if self._media_error is None:
            if self._playing or self._progress.pressed:
                if not self._progress.pressed:
                    if self._duration > 0:
                        self._progress.set_fraction(self.current_pos() / self._duration)
                    self._update_time_label()
            if (
                self._playing
                and time.monotonic() - self._last_position_save
                >= POSITION_SAVE_INTERVAL
            ):
                self._last_position_save = time.monotonic()
                self._remember_position()
        return True

    def _on_close_request(self, *_args: Any) -> bool:
        self._shutdown()
        return False

    def _shutdown(self) -> None:
        if self._closing:
            return
        self._remember_position()
        self._save_geometry()
        self._closing = True
        if self._pending_volume_save_id:
            try:
                GLib.source_remove(self._pending_volume_save_id)
            except Exception:  # noqa: BLE001
                pass
            self._pending_volume_save_id = 0
            self._flush_volume_preference()
        if self._pending_volume_apply_id:
            try:
                GLib.source_remove(self._pending_volume_apply_id)
            except Exception:  # noqa: BLE001
                pass
            self._pending_volume_apply_id = 0
        if self._tick_id is not None:
            try:
                GLib.source_remove(self._tick_id)
            except Exception:  # noqa: BLE001
                pass
            self._tick_id = None
        self._cancel_preview()
        self._stop_streams()
