"""In-app clip player for Clippiz (GTK4 + libadwaita).

The host's GStreamer installation has no video decoder / sink plugins and no
embedded GTK media widget, so the player uses the FFmpeg binaries that
Clippiz already requires:

* ``ffmpeg`` decodes the clip to scaled raw RGBA frames (up to 960x540) which
  are wrapped in ``Gdk.MemoryTexture`` and painted by ``Gtk.Picture``.
* ``ffplay -nodisp`` plays the audio stream only, started/stopped in step with
  the video process.

The window provides a YouTube-style control bar: play/pause, 10-second skip
buttons, a clickable/draggable progress bar, time display, mute, fullscreen,
and keyboard shortcuts (Space/K, Left/J, Right/L, Home, End, M, F/F11).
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

from gi.repository import Adw, Gdk, GLib, Gtk, Pango  # noqa: E402

from . import config, paths, theme  # noqa: E402

log = logging.getLogger("clippiz.player")

AUDIO_ENABLED = os.environ.get("CLIPPIZ_PLAYER_AUDIO", "1") != "0"
MAX_VIDEO_WIDTH = 960
MAX_VIDEO_HEIGHT = 540
SKIP_SECONDS = 10.0

_PLAYER_CSS = b"""
.player-root {
    background-color: #070a0f;
}
.player-stage {
    background-color: #000000;
    border-radius: 14px;
}
.player-picture {
    background-color: #000000;
}
.player-center-button {
    background-color: alpha(#102b4b, 0.88);
    color: white;
    border-radius: 999px;
    padding: 18px;
    box-shadow: 0 6px 24px alpha(black, 0.45);
    transition: background-color 140ms ease;
}
.player-center-button:hover {
    background-color: alpha(#173d69, 0.96);
}
.player-controls {
    background-color: #0b1119;
    border: 1px solid #182536;
    border-radius: 14px;
    padding: 6px 12px 8px 12px;
}
.player-control-button {
    background-color: transparent;
    color: #e7eef8;
    border-radius: 999px;
    min-width: 36px;
    min-height: 36px;
    padding: 6px;
    transition: background-color 140ms ease;
}
.player-control-button:hover {
    background-color: alpha(#1f4b80, 0.50);
}
.player-play-button {
    background-color: #1f4b80;
    color: #ffffff;
    border-radius: 999px;
    min-width: 44px;
    min-height: 44px;
    padding: 8px;
}
.player-play-button:hover {
    background-color: #285a96;
}
.player-skip-label {
    color: #dbe8f8;
    font-size: 0.72em;
    font-weight: 700;
}
.player-time {
    color: alpha(#dbe8f8, 0.82);
    font-size: 0.92em;
}
.player-loading-label {
    color: alpha(#dbe8f8, 0.78);
}
.player-error {
    color: #ffb4ab;
    background-color: alpha(black, 0.72);
    padding: 10px 14px;
    border-radius: 10px;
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
            display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION + 1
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


def probe_media(path: Path) -> dict[str, Any]:
    """Probe a clip with ffprobe for duration, audio, and scaled frame size."""
    ffprobe = shutil.which("ffprobe")
    if not ffprobe:
        raise RuntimeError("ffprobe is not installed")
    cmd = [
        ffprobe,
        "-v",
        "error",
        "-show_entries",
        "stream=codec_type,width,height,duration:format=duration",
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
            try:
                stream_duration = max(
                    stream_duration, float(stream.get("duration") or 0.0)
                )
            except (TypeError, ValueError):
                pass
        elif kind == "audio":
            has_audio = True
    if width <= 0 or height <= 0:
        raise RuntimeError("The clip has no video stream")
    duration = 0.0
    try:
        raw_format_duration = float((data.get("format") or {}).get("duration") or 0.0)
        if math.isfinite(raw_format_duration) and raw_format_duration > 0:
            duration = raw_format_duration
    except (TypeError, ValueError):
        pass
    if duration <= 0 and math.isfinite(stream_duration) and stream_duration > 0:
        duration = stream_duration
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
    }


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
        line_width = 5.0
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_width(line_width)
        cr.set_source_rgba(1.0, 1.0, 1.0, 0.20)
        cr.move_to(x0, cy)
        cr.line_to(x1, cy)
        cr.stroke()
        if self._fraction > 0:
            cr.set_source_rgba(0.169, 0.373, 0.612, 1.0)
            cr.move_to(x0, cy)
            cr.line_to(x, cy)
            cr.stroke()
        radius = 7.0 if (self._hover or self._pressed) else 6.0
        cr.set_source_rgba(1.0, 1.0, 1.0, 1.0)
        cr.arc(x, cy, radius, 0.0, 2.0 * math.pi)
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
        self._fullscreen = False
        self._media_error: Optional[str] = None
        self._hotkeys_enabled = True
        self._hotkeys: dict[str, str] = {}
        self._hotkey_labels: dict[str, str] = {}
        self._load_hotkey_config()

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

        self.set_title(f"Clippiz — {self.clip_name}")
        self.add_css_class("app-window")
        self.set_default_size(1000, 680)
        self.set_size_request(620, 420)
        if parent is not None:
            self.set_transient_for(parent)
        self.set_modal(False)

        self._build_ui()

        key_controller = Gtk.EventControllerKey()
        key_controller.connect("key-pressed", self._on_key_pressed)
        self.add_controller(key_controller)
        self.connect("close-request", self._on_close_request)

        self._tick_id = GLib.timeout_add(100, self._tick)
        if self._media_error:
            self._show_error(self._media_error)
        else:
            self._play_from(0.0, playing=True)

    # ------------------------------------------------------------------ UI
    def _build_ui(self) -> None:
        header = Adw.HeaderBar()
        header.add_css_class("app-header")
        header.pack_start(theme.make_app_logo(24))
        title_label = Gtk.Label(label=self.clip_name)
        title_label.set_ellipsize(Pango.EllipsizeMode.MIDDLE)
        title_label.set_max_width_chars(48)
        title_label.set_tooltip_text(self.clip_name)
        header.set_title_widget(title_label)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)

        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        root.add_css_class("player-root")
        root.set_margin_top(10)
        root.set_margin_bottom(14)
        root.set_margin_start(14)
        root.set_margin_end(14)
        root.set_hexpand(True)
        root.set_vexpand(True)

        stage = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        stage.add_css_class("player-stage")
        stage.set_hexpand(True)
        stage.set_vexpand(True)
        stage.set_size_request(560, 300)

        self._overlay = Gtk.Overlay()
        self._overlay.set_hexpand(True)
        self._overlay.set_vexpand(True)

        self._picture = Gtk.Picture()
        self._picture.add_css_class("player-picture")
        self._picture.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._picture.set_can_shrink(True)
        self._picture.set_hexpand(True)
        self._picture.set_vexpand(True)
        self._picture.set_size_request(560, 300)
        picture_click = Gtk.GestureClick()
        picture_click.set_button(1)
        picture_click.connect("released", self._on_picture_clicked)
        self._picture.add_controller(picture_click)
        self._overlay.set_child(self._picture)

        self._loading = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self._loading.set_halign(Gtk.Align.CENTER)
        self._loading.set_valign(Gtk.Align.CENTER)
        self._loading.set_can_target(False)
        self._spinner = Gtk.Spinner()
        self._spinner.set_size_request(42, 42)
        loading_label = Gtk.Label(label="Loading clip…")
        loading_label.add_css_class("player-loading-label")
        self._loading.append(self._spinner)
        self._loading.append(loading_label)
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
        self._center_icon.set_pixel_size(46)
        self._center_btn.set_child(self._center_icon)
        self._center_btn.connect("clicked", lambda *_: self._toggle_play())
        self._overlay.add_overlay(self._center_btn)

        stage.append(self._overlay)
        root.append(stage)

        controls = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        controls.add_css_class("player-controls")
        controls.set_hexpand(True)

        self._progress = _ProgressBar(
            on_preview=self._on_progress_preview,
            on_seek=self._on_progress_seek,
        )
        controls.append(self._progress)

        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        row.set_valign(Gtk.Align.CENTER)

        self._back_btn = self._make_skip_button(
            "media-skip-backward-symbolic", "Back 10 seconds (Left / J)", -SKIP_SECONDS
        )
        row.append(self._back_btn)

        self._play_btn = Gtk.Button()
        self._play_btn.add_css_class("player-control-button")
        self._play_btn.add_css_class("player-play-button")
        self._play_btn.set_tooltip_text("Pause (Space)")
        self._play_icon = Gtk.Image.new_from_icon_name("media-playback-pause-symbolic")
        self._play_icon.set_pixel_size(20)
        self._play_btn.set_child(self._play_icon)
        self._play_btn.connect("clicked", lambda *_: self._toggle_play())
        row.append(self._play_btn)

        self._forward_btn = self._make_skip_button(
            "media-skip-forward-symbolic", "Forward 10 seconds (Right / L)", SKIP_SECONDS
        )
        row.append(self._forward_btn)

        self._time_label = Gtk.Label(label="0:00 / 0:00")
        self._time_label.add_css_class("player-time")
        self._time_label.set_xalign(0.0)
        self._time_label.set_margin_start(6)
        row.append(self._time_label)

        spacer = Gtk.Box()
        spacer.set_hexpand(True)
        row.append(spacer)

        self._mute_btn = Gtk.Button()
        self._mute_btn.add_css_class("player-control-button")
        self._mute_btn.set_tooltip_text("Mute (M)")
        self._mute_icon = Gtk.Image.new_from_icon_name("audio-volume-high-symbolic")
        self._mute_icon.set_pixel_size(20)
        self._mute_btn.set_child(self._mute_icon)
        self._mute_btn.connect("clicked", lambda *_: self._toggle_mute())
        self._mute_btn.set_visible(self._has_audio and AUDIO_ENABLED)
        row.append(self._mute_btn)

        self._fullscreen_btn = Gtk.Button()
        self._fullscreen_btn.add_css_class("player-control-button")
        self._fullscreen_btn.set_tooltip_text("Fullscreen (F / F11)")
        self._fullscreen_icon = Gtk.Image.new_from_icon_name("view-fullscreen-symbolic")
        self._fullscreen_icon.set_pixel_size(20)
        self._fullscreen_btn.set_child(self._fullscreen_icon)
        self._fullscreen_btn.connect("clicked", lambda *_: self._toggle_fullscreen())
        row.append(self._fullscreen_btn)

        controls.append(row)
        root.append(controls)
        toolbar.set_content(root)
        self.set_content(toolbar)
        self._update_shortcut_tooltips()

        if self._media_error is not None:
            for widget in (
                self._back_btn,
                self._play_btn,
                self._forward_btn,
                self._mute_btn,
                self._fullscreen_btn,
                self._progress,
            ):
                widget.set_sensitive(False)
            self._center_btn.set_visible(False)

    def _make_skip_button(self, icon_name: str, tooltip: str, delta: float) -> Gtk.Button:
        button = Gtk.Button()
        button.add_css_class("player-control-button")
        button.set_tooltip_text(tooltip)
        box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=2)
        box.set_halign(Gtk.Align.CENTER)
        box.set_valign(Gtk.Align.CENTER)
        icon = Gtk.Image.new_from_icon_name(icon_name)
        icon.set_pixel_size(18)
        label = Gtk.Label(label=str(int(abs(delta))))
        label.add_css_class("player-skip-label")
        box.append(icon)
        box.append(label)
        button.set_child(box)
        button.connect("clicked", lambda *_: self._skip(delta))
        return button

    # ------------------------------------------------------------- helpers
    def _load_hotkey_config(self, cfg: Optional[dict] = None) -> None:
        if cfg is None:
            try:
                cfg = config.load_config()
            except Exception:  # noqa: BLE001 - player still works with defaults
                cfg = config.DEFAULTS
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
        self._fullscreen_btn.set_tooltip_text(
            "Fullscreen" + self._shortcut_hint("fullscreen")
        )
        self._update_play_controls()

    def _clamp(self, position: float) -> float:
        pos = float(position or 0.0)
        if not math.isfinite(pos):
            pos = 0.0
        if self._duration > 0:
            return min(self._duration, max(0.0, pos))
        return max(0.0, pos)

    def current_pos(self) -> float:
        if self._start_clock is not None:
            pos = self._pos_at_start + (time.monotonic() - self._start_clock)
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
            self._mute_btn,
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
            self._start_video(self._pos_at_start)
            self._start_audio(self._pos_at_start)
        else:
            self._show_preview_frame(self._pos_at_start)
        self._update_play_controls()
        self._update_time_label()

    def _pause(self) -> None:
        if not self._playing:
            return
        self._pos_at_start = self.current_pos()
        self._start_clock = None
        self._playing = False
        self._pause_streams()
        self._update_play_controls()
        self._update_time_label()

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
            self._start_video(target)
            self._start_audio(target)
        else:
            self._show_preview_frame(target)
        self._update_play_controls()
        self._update_time_label()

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
            "-ss",
            f"{position:.3f}",
            "-re",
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
        self._mute_icon.set_from_icon_name(
            "audio-volume-muted-symbolic" if self._muted else "audio-volume-high-symbolic"
        )
        self._mute_btn.set_tooltip_text(
            ("Unmute" if self._muted else "Mute") + self._shortcut_hint("mute")
        )
        if self._muted:
            self._stop_audio()
        elif self._playing and not self._processes_paused:
            self._start_audio(self.current_pos())

    def _toggle_fullscreen(self) -> None:
        self._fullscreen = not self._fullscreen
        if self._fullscreen:
            self.fullscreen()
        else:
            self.unfullscreen()
        self._fullscreen_icon.set_from_icon_name(
            "view-restore-symbolic" if self._fullscreen else "view-fullscreen-symbolic"
        )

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
        if action == "mute":
            self._toggle_mute()
            return True
        if action == "fullscreen":
            self._toggle_fullscreen()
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
        if self._media_error is None and not self._progress.pressed:
            if self._duration > 0:
                self._progress.set_fraction(self.current_pos() / self._duration)
            self._update_time_label()
        return True

    def _on_close_request(self, *_args: Any) -> bool:
        self._shutdown()
        return False

    def _shutdown(self) -> None:
        if self._closing:
            return
        self._closing = True
        if self._tick_id is not None:
            try:
                GLib.source_remove(self._tick_id)
            except Exception:  # noqa: BLE001
                pass
            self._tick_id = None
        self._cancel_preview()
        self._stop_streams()
