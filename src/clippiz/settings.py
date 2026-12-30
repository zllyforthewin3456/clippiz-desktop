"""Settings window for Clippiz (GTK4 + libadwaita).

Edits are collected, validated and saved atomically to ``config/config.json``
on Apply.  The niri binds include file is regenerated, and the running daemon
is asked to reload (which restarts gpu-screen-recorder only when a
capture-affecting setting changed).
"""

from __future__ import annotations

import logging
import subprocess
import threading
from typing import Any, Callable, Optional

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")

from gi.repository import Adw, Gdk, GLib, GObject, Gtk  # noqa: E402

from . import __version__, app_intelligence, autostart, categories, client, config, desktop, gsr, maintenance, niri, paths, player_state, sounds, theme, trash, window_capture  # noqa: E402
from .media import format_size  # noqa: E402

log = logging.getLogger("clippiz.settings")


def _log_setting_error(message: str) -> None:
    try:
        paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
        with open(paths.GUI_LOG, "a", encoding="utf-8", errors="replace") as fh:
            fh.write(f"{message}\n")
    except OSError:
        pass


class SettingsWindow(Adw.Window):
    def __init__(
        self,
        parent: Optional[Gtk.Window] = None,
        on_applied: Optional[Callable[[dict, Optional[str]], None]] = None,
    ) -> None:
        super().__init__()
        self._parent = parent
        self._on_applied = on_applied
        self._cfg = config.load_config()
        self._on_niri = desktop.is_niri_session()
        self._on_x11 = desktop.session_type() == "x11"
        self._applying = False
        self._closed = False
        self._custom_sound_file = ""
        self._kms_granting = False
        self._kms_last_error = ""
        self._hotkey_enabling = False
        self._hotkey_dialog: Optional[Adw.Window] = None
        self._upgrades_dialog: Optional[Adw.Window] = None
        self._profiles: list[dict] = []
        self._profile_widgets: list[Gtk.Widget] = []
        self._profile_dialog: Optional[Adw.Window] = None

        self._encoder_ids: list[str] = []
        self._encoder_available: dict[str, bool] = {}
        self._gsr_codecs: set[str] = set()
        self._source_items: list[tuple[str, str]] = []
        self._niri_connected = False
        self._window_choices: list[Optional[window_capture.WindowInfo]] = []
        self._windows_error = ""
        self._selected_window_id = 0
        self._saved_window_id = 0
        self._saved_window_app_id = ""
        self._saved_window_title = ""
        self._selected_window_label = ""
        self._window_missing_label = ""
        self._windows_updating = False
        self._loading_settings = False
        self._windows_timer_id = 0

        theme.install_theme()
        self.add_css_class("app-window")
        self.add_css_class("app-dialog")
        self.add_css_class("settings-window")
        self.set_title(f"{theme.active_app_name()} Settings")
        self.set_default_size(1060, 760)
        self.set_size_request(760, 520)
        if parent is not None:
            self.set_transient_for(parent)
        self.set_modal(True)

        gsr_info: dict = {}
        monitors: list[tuple[str, str]] = []
        audio_devices: list[tuple[str, str]] = []
        gsr_version = "unknown"
        try:
            if paths.GSR_BIN.exists():
                gsr_info = gsr.gsr_info()
                monitors = gsr.list_monitors()
                audio_devices = gsr.list_audio_devices()
                gsr_version = gsr.gsr_version()
        except Exception as exc:  # noqa: BLE001 - settings must still open
            _log_setting_error(f"gsr probe failed: {exc!r}")
        self._gsr_codecs = set(gsr_info.get("video_codecs") or [])
        self._gsr_version = gsr_version

        self._build_ui(monitors, audio_devices)
        self._load_into_widgets(self._cfg)
        self._update_niri_status()
        self._sync_sensitivity()
        self._windows_timer_id = GLib.timeout_add(2000, self._windows_timer)

        self.connect("close-request", self._on_close_request)

    # ------------------------------------------------------------- UI build
    def _build_ui(
        self, monitors: list[tuple[str, str]], audio_devices: list[tuple[str, str]]
    ) -> None:
        header = Adw.HeaderBar()
        header.add_css_class("app-header")
        header.set_title_widget(Gtk.Label(label="Settings"))

        self._cancel_btn = Gtk.Button(label="Cancel")
        self._cancel_btn.add_css_class("flat")
        self._cancel_btn.connect("clicked", lambda *_: self.close())
        header_start = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        header_start.set_valign(Gtk.Align.CENTER)
        self._settings_logo_slot = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL)
        self._settings_logo_slot.append(theme.make_app_logo(24))
        header_start.append(self._settings_logo_slot)
        header_start.append(self._cancel_btn)
        header.pack_start(header_start)

        self._apply_btn = Gtk.Button(label="Apply")
        self._apply_btn.add_css_class("suggested-action")
        self._apply_btn.connect("clicked", lambda *_: self._apply())
        header.pack_end(self._apply_btn)

        self._error_banner = Adw.Banner()
        self._error_banner.set_revealed(False)

        # -- Capture ------------------------------------------------------
        capture_group = Adw.PreferencesGroup()
        capture_group.set_title("Recording")
        capture_group.set_description(
            "Changing capture or encoding settings restarts the replay buffer. "
            "With Portal capture you may need to pick a screen again."
        )

        on_x11 = self._on_x11
        automatic = "First monitor" if on_x11 else "Portal picker"
        source_items: list[tuple[str, str]] = [("auto", f"Automatic ({automatic})")]
        if not on_x11:
            source_items.append(("portal", "Portal picker"))
        source_items.append(("screen", "First monitor"))
        for name, resolution in monitors:
            label = f"Monitor {name}"
            if resolution and resolution != "?":
                label += f" ({resolution})"
            source_items.append((f"monitor:{name}", label))
        current_source = self._cfg.get("capture_source", "auto")
        if current_source.startswith("monitor:") and not any(
            sid == current_source for sid, _ in source_items
        ):
            source_items.append((current_source, current_source))
        self._source_items = source_items

        self._source_row = theme.inline_combo_row()
        self._source_row.set_title("Capture source")
        direct_help = "Direct monitor capture may require CAP_SYS_ADMIN on gsr-kms-server."
        self._source_row.set_subtitle(direct_help if on_x11 else (
            "Portal asks you to pick a monitor or window; no extra permissions needed. "
            + direct_help
        ))
        self._source_row.set_model(
            Gtk.StringList.new([label for _, label in source_items])
        )

        self._mode_items = [
            ("fullscreen", "Full Screen"),
            ("window", "Specific App / Game" if self._on_niri else "Specific App / Game (niri only)"),
        ]
        self._mode_row = theme.inline_combo_row()
        self._mode_row.set_title("Recording source")
        self._mode_row.set_subtitle(
            "Record the selected monitor/source as configured below."
        )
        self._mode_row.set_visible(self._on_niri or self._cfg.get("capture_mode") == "window")
        self._mode_row.set_model(
            Gtk.StringList.new([label for _, label in self._mode_items])
        )
        self._mode_row.connect("notify::selected", self._on_mode_changed)
        capture_group.add(self._mode_row)

        self._window_row = theme.inline_combo_row()
        self._window_row.set_title("Application window")
        self._window_row.set_subtitle("Choose one running application window.")
        self._window_row.set_model(
            Gtk.StringList.new(["Select an application window…"])
        )
        self._window_row.connect("notify::selected", self._on_window_selected)
        capture_group.add(self._window_row)

        self._window_refresh_row = Adw.ActionRow()
        self._window_refresh_row.set_title("Running application windows")
        self._window_refresh_row.set_subtitle(
            "Refreshes every 2 seconds; newly opened apps appear here."
        )
        self._window_refresh_btn = Gtk.Button(label="Refresh")
        self._window_refresh_btn.set_valign(Gtk.Align.CENTER)
        self._window_refresh_btn.add_css_class("flat")
        self._window_refresh_btn.connect(
            "clicked", lambda *_: self._refresh_windows(preserve=True)
        )
        self._window_refresh_row.add_suffix(self._window_refresh_btn)
        capture_group.add(self._window_refresh_row)

        self._window_status_label = Gtk.Label(
            label=window_capture.DYNAMIC_TARGET_HELP
        )
        self._window_status_label.set_xalign(0.0)
        self._window_status_label.set_wrap(True)
        self._window_status_label.add_css_class("dim")
        self._window_status_row = Adw.PreferencesRow()
        self._window_status_row.set_activatable(False)
        self._window_status_row.set_selectable(False)
        self._window_status_row.set_child(self._window_status_label)
        capture_group.add(self._window_status_row)

        self._source_row.set_title("Full Screen capture source")
        capture_group.add(self._source_row)
        self._kms_row = Adw.ActionRow()
        self._kms_row.set_title("Direct monitor permission")
        self._kms_grant_btn = Gtk.Button(label="Grant…")
        self._kms_grant_btn.set_valign(Gtk.Align.CENTER)
        self._kms_grant_btn.add_css_class("flat")
        self._kms_grant_btn.set_tooltip_text(
            "Grant CAP_SYS_ADMIN to the bundled gsr-kms-server using a one-time "
            "admin authentication, so direct monitor capture does not prompt again"
        )
        self._kms_grant_btn.connect(
            "clicked", lambda *_: self._on_grant_kms_permission()
        )
        self._kms_row.add_suffix(self._kms_grant_btn)
        capture_group.add(self._kms_row)
        self._refresh_kms_row()

        self._buffer_row = self._make_spin_row(
            "Replay buffer length",
            "Seconds kept in memory; Save Clip saves the last N seconds.",
            int(self._cfg.get("buffer_seconds") or 60),
            2,
            3600,
            5,
            30,
        )
        capture_group.add(self._buffer_row)

        self._fps_row = self._make_spin_row(
            "Frame rate (FPS)",
            "Frames per second; 30 or 60 is typical for gameplay clips.",
            int(self._cfg.get("fps") or 60),
            15,
            240,
            1,
            15,
        )
        capture_group.add(self._fps_row)

        self._cursor_row = Adw.SwitchRow()
        self._cursor_row.set_title("Record cursor")
        self._cursor_row.set_subtitle("Draw the mouse pointer in the captured video.")
        capture_group.add(self._cursor_row)

        # -- Encoding -----------------------------------------------------
        encoding_group = Adw.PreferencesGroup()
        encoding_group.set_title("Encoding")
        encoding_group.set_description(
            "GPU hardware encoding has the lowest overhead. H.264 is the most "
            "compatible; gpu-screen-recorder notes possible black bars with "
            "HEVC/AV1 on some AMD setups."
        )

        codecs = self._gsr_codecs

        def available(encoder: str, codec: str) -> bool:
            if not codecs:
                return True
            if encoder == "cpu":
                return "h264_software" in codecs
            return codec in codecs

        encoder_labels: list[str] = []
        for choice in config.ENCODER_CHOICES:
            self._encoder_ids.append(choice["id"])
            ok = available(choice["encoder"], choice["codec"])
            self._encoder_available[choice["id"]] = ok
            label = choice["label"]
            if not ok:
                label += " — not reported by gsr --info"
            encoder_labels.append(label)

        self._encoder_row = theme.inline_combo_row()
        self._encoder_row.set_title("Video encoder")
        self._encoder_row.set_subtitle(
            "GPU H.264 is a safe default on AMD; CPU H.264 works without GPU encode."
        )
        self._encoder_row.set_model(Gtk.StringList.new(encoder_labels))
        self._encoder_row.connect("notify::selected", self._on_encoder_changed)
        encoding_group.add(self._encoder_row)

        self._quality_row = theme.inline_combo_row()
        self._quality_row.set_title("Quality (auto rate control)")
        self._quality_row.set_model(
            Gtk.StringList.new(
                [config.QUALITY_LABELS[q] for q in config.QUALITY_PRESETS]
            )
        )
        encoding_group.add(self._quality_row)

        self._rate_row = theme.inline_combo_row()
        self._rate_row.set_title("Rate control")
        self._rate_row.set_model(
            Gtk.StringList.new(["Auto — constant quality", "CBR — constant bitrate"])
        )
        self._rate_row.connect("notify::selected", self._on_rate_mode_changed)
        encoding_group.add(self._rate_row)

        self._bitrate_row = self._make_spin_row(
            "Bitrate (CBR)",
            "Kilobits per second; used when rate control is CBR (e.g. 20000).",
            int(self._cfg.get("bitrate_kbps") or 20000),
            500,
            200000,
            500,
            1000,
        )
        encoding_group.add(self._bitrate_row)

        # -- Audio --------------------------------------------------------
        audio_group = Adw.PreferencesGroup()
        audio_group.set_title("Audio")
        audio_group.set_description(
            "Uses the current default PipeWire/PulseAudio output and input devices."
        )
        self._audio_output_row = Adw.SwitchRow()
        self._audio_output_row.set_title("Record desktop audio")
        self._audio_output_row.set_subtitle("Game and system sound (default output).")
        audio_group.add(self._audio_output_row)

        self._audio_mic_row = Adw.SwitchRow()
        self._audio_mic_row.set_title("Record microphone")
        self._audio_mic_row.set_subtitle("Voice chat input.")
        audio_group.add(self._audio_mic_row)
        self._audio_output_row.connect(
            "notify::active", lambda *_: self._sync_sensitivity()
        )
        self._audio_mic_row.connect(
            "notify::active", lambda *_: self._sync_sensitivity()
        )

        self._audio_output_devices = gsr.audio_device_options(
            audio_devices,
            "output",
            str(self._cfg.get("audio_output_device") or "default_output"),
        )
        self._audio_output_device_row = theme.inline_combo_row()
        self._audio_output_device_row.set_title("Desktop audio device")
        self._audio_output_device_row.set_subtitle(
            "Default follows the system output; monitor sources are listed too."
        )
        self._audio_output_device_row.set_model(
            Gtk.StringList.new([label for _, label in self._audio_output_devices])
        )
        audio_group.add(self._audio_output_device_row)

        self._audio_input_devices = gsr.audio_device_options(
            audio_devices,
            "input",
            str(self._cfg.get("audio_input_device") or "default_input"),
        )
        self._audio_input_device_row = theme.inline_combo_row()
        self._audio_input_device_row.set_title("Microphone device")
        self._audio_input_device_row.set_subtitle(
            "Default follows the system input; or pick a specific microphone."
        )
        self._audio_input_device_row.set_model(
            Gtk.StringList.new([label for _, label in self._audio_input_devices])
        )
        audio_group.add(self._audio_input_device_row)

        # -- Sounds -------------------------------------------------------
        sound_group = Adw.PreferencesGroup()
        sound_group.set_title("Sounds")
        sound_group.set_description(
            "Play a short sound after every successful clip save. Changes "
            "apply to the next clip save (GUI, CLI or niri hotkey)."
        )
        self._sound_row = theme.inline_combo_row()
        self._sound_row.set_title("Clip saved sound")
        self._sound_row.set_subtitle("Played each time a clip is saved.")
        self._sound_row.set_model(
            Gtk.StringList.new(
                [sounds.SOUND_LABELS.get(name, name) for name in config.SAVE_SOUND_CHOICES]
            )
        )
        self._sound_row.connect("notify::selected", self._on_sound_changed)
        sound_group.add(self._sound_row)

        self._custom_sound_row = Adw.ActionRow()
        self._custom_sound_row.set_title("Custom MP3 / audio file")
        self._custom_sound_row.set_subtitle("No file selected")
        self._custom_sound_row.set_subtitle_selectable(True)
        custom_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        custom_buttons.set_valign(Gtk.Align.CENTER)
        self._choose_sound_btn = Gtk.Button(label="Choose…")
        self._choose_sound_btn.add_css_class("flat")
        self._choose_sound_btn.set_tooltip_text("Choose an MP3/audio file for the custom sound")
        self._choose_sound_btn.connect("clicked", lambda *_: self._on_choose_custom_sound())
        custom_buttons.append(self._choose_sound_btn)
        self._clear_sound_btn = Gtk.Button(label="Clear")
        self._clear_sound_btn.add_css_class("flat")
        self._clear_sound_btn.set_tooltip_text("Clear the selected custom sound file")
        self._clear_sound_btn.connect("clicked", lambda *_: self._on_clear_custom_sound())
        custom_buttons.append(self._clear_sound_btn)
        self._custom_sound_row.add_suffix(custom_buttons)
        sound_group.add(self._custom_sound_row)

        sound_test_row = Adw.ActionRow()
        sound_test_row.set_title("Test sound")
        sound_test_row.set_subtitle("Play the selected sound now.")
        self._sound_test_btn = Gtk.Button(label="Play")
        self._sound_test_btn.set_valign(Gtk.Align.CENTER)
        self._sound_test_btn.add_css_class("flat")
        self._sound_test_btn.connect("clicked", lambda *_: self._on_test_sound())
        sound_test_row.add_suffix(self._sound_test_btn)
        sound_group.add(sound_test_row)

        # -- Hotkey -------------------------------------------------------
        hotkey_group = Adw.PreferencesGroup()
        hotkey_group.set_title("Hotkeys")
        hotkey_group.set_description(
            "Click Record and press your shortcut — no niri config editing "
            "needed. Clippiz writes the binding and enables its include line "
            "automatically when you click Apply."
            if self._on_niri else
            "Create a custom keyboard shortcut in your desktop settings using the command below. "
            "Ctrl+S still saves a clip while the gallery has focus."
        )
        shortcut_row, self._hotkey_row = theme.inline_entry_row("Save clip shortcut")
        self._hotkey_row.add_css_class("hotkey-chip")
        self._hotkey_row.set_width_chars(14)
        self._hotkey_row.set_max_width_chars(18)
        self._hotkey_row.connect("notify::text", self._on_hotkey_changed)
        self._hotkey_record_btn = Gtk.Button(label="Record…")
        self._hotkey_record_btn.set_valign(Gtk.Align.CENTER)
        self._hotkey_record_btn.add_css_class("flat")
        self._hotkey_record_btn.set_tooltip_text(
            "Press the keys you want to use for saving a clip"
        )
        self._hotkey_record_btn.connect(
            "clicked", lambda *_: self._open_hotkey_recorder()
        )
        shortcut_row.add_suffix(self._hotkey_record_btn)
        shortcut_row.set_visible(self._on_niri)
        hotkey_group.add(shortcut_row)

        self._hotkey_status_label = Gtk.Label(label="")
        self._hotkey_status_label.set_xalign(0.0)
        self._hotkey_status_label.set_wrap(True)
        self._hotkey_status_label.add_css_class("dim")
        status_row = Adw.PreferencesRow()
        status_row.set_activatable(False)
        status_row.set_selectable(False)
        status_row.set_child(self._hotkey_status_label)
        status_row.set_visible(self._on_niri)
        hotkey_group.add(status_row)

        include_row = Adw.ActionRow()
        include_row.add_css_class("mono-row")
        include_row.set_title("Automatic niri setup")
        include_row.set_subtitle(niri.include_line())
        include_row.set_subtitle_selectable(True)
        include_row.set_subtitle_lines(1)
        include_row.set_tooltip_text(niri.include_line())
        include_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        include_buttons.set_valign(Gtk.Align.CENTER)
        self._enable_hotkey_btn = Gtk.Button(label="Enable automatically")
        self._enable_hotkey_btn.add_css_class("flat")
        self._enable_hotkey_btn.set_tooltip_text(
            "Safely add Clippiz's include line to ~/.config/niri/config.kdl"
        )
        self._enable_hotkey_btn.connect(
            "clicked", lambda *_: self._on_enable_niri_hotkey()
        )
        include_buttons.append(self._enable_hotkey_btn)
        copy_btn = Gtk.Button(label="Copy")
        copy_btn.set_valign(Gtk.Align.CENTER)
        copy_btn.add_css_class("flat")
        copy_btn.set_tooltip_text("Copy the include line to the clipboard")
        copy_btn.connect("clicked", lambda *_: self._on_copy_include())
        include_buttons.append(copy_btn)
        include_row.add_suffix(include_buttons)
        include_row.set_visible(self._on_niri)
        hotkey_group.add(include_row)

        binds_row = Adw.ActionRow()
        binds_row.add_css_class("mono-row")
        binds_row.set_title("Generated binds file")
        binds_row.set_subtitle(str(paths.NIRI_BINDS_FILE))
        binds_row.set_subtitle_selectable(True)
        binds_row.set_subtitle_lines(1)
        binds_row.set_tooltip_text(str(paths.NIRI_BINDS_FILE))
        binds_row.set_visible(self._on_niri)
        hotkey_group.add(binds_row)

        if not self._on_niri:
            command = desktop.save_shortcut_command()
            command_row = Adw.ActionRow()
            command_row.add_css_class("mono-row")
            command_row.set_title("Save clip command")
            command_row.set_subtitle(command)
            command_row.set_subtitle_selectable(True)
            command_button = Gtk.Button(label="Copy")
            command_button.set_valign(Gtk.Align.CENTER)
            command_button.connect("clicked", lambda *_: self._copy_hotkey_text(command))
            command_row.add_suffix(command_button)
            hotkey_group.add(command_row)

        # -- Built-in player shortcuts -----------------------------------
        player_group = Adw.PreferencesGroup()
        player_group.set_title("Player shortcuts")
        player_group.set_description(
            "Keyboard shortcuts inside the built-in clip player. Turn all of "
            "them off, or choose Disabled for individual actions; changes apply "
            "to the player immediately or on the next clip you open."
        )
        self._player_hotkeys_switch = Adw.SwitchRow()
        self._player_hotkeys_switch.set_title("Enable player keyboard shortcuts")
        self._player_hotkeys_switch.set_subtitle(
            "Play/pause, skip 10 seconds, mute, fullscreen and jump keys while "
            "the player window is focused."
        )
        self._player_hotkeys_switch.connect(
            "notify::active", self._on_player_hotkeys_toggled
        )
        player_group.add(self._player_hotkeys_switch)

        self._player_hotkey_choices = list(config.PLAYER_HOTKEY_CHOICES)
        choice_labels = [
            "Disabled" if key == "None" else key
            for key in self._player_hotkey_choices
        ]
        self._player_hotkey_rows: dict[str, Adw.ComboRow] = {}
        for action, action_label in config.PLAYER_HOTKEY_ACTIONS:
            row = theme.inline_combo_row(10)
            row.add_css_class("hotkey-choice")
            row.set_title(action_label)
            row.set_model(Gtk.StringList.new(choice_labels))
            player_group.add(row)
            self._player_hotkey_rows[action] = row

        # -- Per-app intelligence -----------------------------------------
        apps_group = Adw.PreferencesGroup()
        apps_group.set_title("Per-app intelligence")
        apps_group.set_description(
            "Uses the focused niri window when a clip is saved. If niri is "
            "unavailable, clips keep their normal location and filename."
            if self._on_niri else "Focused-app naming and categorization require niri."
        )
        apps_group.set_sensitive(self._on_niri)
        self._auto_categorize_row = Adw.SwitchRow()
        self._auto_categorize_row.set_title("Auto-categorize clips by app")
        self._auto_categorize_row.set_subtitle(
            "On by default: save clips into a category named after the focused "
            "app/game (e.g. Valorant), or the matching profile's Category override."
        )
        apps_group.add(self._auto_categorize_row)

        template_row, self._name_template_row = theme.inline_entry_row("Clip filename template")
        apps_group.add(template_row)

        template_hint_label = Gtk.Label(
            label=(
                "Placeholders: {app}, {title}, {date}, {time}, {profile}. "
                "Leave empty to keep the recorder's filename. Unsafe characters "
                "are removed automatically."
            )
        )
        template_hint_label.set_xalign(0.0)
        template_hint_label.set_wrap(True)
        template_hint_label.add_css_class("dim")
        template_hint_row = Adw.PreferencesRow()
        template_hint_row.set_activatable(False)
        template_hint_row.set_selectable(False)
        template_hint_row.set_child(template_hint_label)
        apps_group.add(template_hint_row)

        profiles_group = Adw.PreferencesGroup()
        profiles_group.set_title("App profiles")
        profiles_group.set_description(
            "Match by app ID (case-insensitive, * wildcards allowed) and/or "
            "window title text. The first matching profile wins. Matching "
            "profiles switch capture settings automatically; changing profile "
            "restarts capture and may ask for the portal screen again."
            if self._on_niri else "Automatic app profiles require niri."
        )
        profiles_group.set_sensitive(self._on_niri)
        self._profiles_group = profiles_group
        self._profiles_enabled_row = Adw.SwitchRow()
        self._profiles_enabled_row.set_title("Enable per-app profiles")
        self._profiles_enabled_row.set_subtitle(
            "Automatically apply the matching profile's FPS, buffer, bitrate, "
            "encoder, and audio overrides."
        )
        profiles_group.add(self._profiles_enabled_row)

        add_profile_row = Adw.ActionRow()
        add_profile_row.set_title("Add app profile")
        add_profile_row.set_subtitle(
            "Create settings for a specific game or application."
        )
        self._add_profile_btn = Gtk.Button(label="Add…")
        self._add_profile_btn.set_valign(Gtk.Align.CENTER)
        self._add_profile_btn.add_css_class("flat")
        self._add_profile_btn.set_tooltip_text("Add a per-app profile")
        self._add_profile_btn.connect(
            "clicked", lambda *_: self._open_profile_dialog()
        )
        add_profile_row.add_suffix(self._add_profile_btn)
        profiles_group.add(add_profile_row)

        # -- Clips / output ----------------------------------------------
        output_group = Adw.PreferencesGroup()
        output_group.set_title("Clips")
        folder_row = Adw.ActionRow()
        folder_row.add_css_class("mono-row")
        folder_row.set_title("Clips folder")
        folder_row.set_subtitle(str(paths.CLIPS_DIR))
        folder_row.set_subtitle_selectable(True)
        open_btn = Gtk.Button(label="Open")
        open_btn.set_valign(Gtk.Align.CENTER)
        open_btn.add_css_class("flat")
        open_btn.connect("clicked", lambda *_: self._open_clips_folder())
        folder_row.add_suffix(open_btn)
        output_group.add(folder_row)

        self._library_usage_row = Adw.ActionRow()
        self._library_usage_row.add_css_class("mono-row")
        self._library_usage_row.set_title("Library usage")
        self._library_usage_row.set_subtitle("—")
        usage_refresh_btn = Gtk.Button(label="Refresh")
        usage_refresh_btn.set_valign(Gtk.Align.CENTER)
        usage_refresh_btn.add_css_class("flat")
        usage_refresh_btn.connect(
            "clicked", lambda *_: self._refresh_library_usage()
        )
        self._library_usage_row.add_suffix(usage_refresh_btn)
        output_group.add(self._library_usage_row)
        self._refresh_library_usage()

        # -- Storage / retention -----------------------------------------
        storage_group = Adw.PreferencesGroup()
        storage_group.set_title("Storage")
        storage_group.set_description(
            "Automatic cleanup and low-disk warnings for the clips folder. "
            "Retention only removes regular clip files and never touches "
            "categories or other files."
        )
        self._retention_row = self._make_spin_row(
            "Delete clips older than (days)",
            "0 = keep all clips forever.",
            int(self._cfg.get("retention_days") or 0),
            0,
            3650,
            1,
            30,
        )
        storage_group.add(self._retention_row)

        self._max_clips_row = self._make_spin_row(
            "Keep at most (clips)",
            "0 = unlimited. Oldest clips beyond this count are removed.",
            int(self._cfg.get("max_clips") or 0),
            0,
            100000,
            10,
            100,
        )
        storage_group.add(self._max_clips_row)

        self._free_space_row = self._make_spin_row(
            "Low disk space warning (GB)",
            "Show a warning when free space in the clips folder drops below this; 0 = off.",
            int(self._cfg.get("min_free_space_gb") or 1),
            0,
            100000,
            1,
            10,
        )
        storage_group.add(self._free_space_row)

        self._storage_cleanup_row = Adw.ActionRow()
        self._storage_cleanup_row.set_title("Clean up storage now")
        self._storage_cleanup_row.set_subtitle(
            "Remove stale temp files, expired trash, old share conversions and orphan caches"
        )
        cleanup_btn = Gtk.Button(label="Clean up")
        cleanup_btn.set_valign(Gtk.Align.CENTER)
        cleanup_btn.add_css_class("flat")
        cleanup_btn.connect("clicked", lambda *_: self._run_storage_cleanup())
        self._storage_cleanup_row.add_suffix(cleanup_btn)
        storage_group.add(self._storage_cleanup_row)

        self._clear_positions_row = Adw.ActionRow()
        self._clear_positions_row.set_title("Clear player resume positions")
        self._clear_positions_row.set_subtitle(
            "Forget saved playback positions for all clips"
        )
        clear_pos_btn = Gtk.Button(label="Clear")
        clear_pos_btn.set_valign(Gtk.Align.CENTER)
        clear_pos_btn.add_css_class("flat")
        clear_pos_btn.connect("clicked", lambda *_: self._clear_player_positions())
        self._clear_positions_row.add_suffix(clear_pos_btn)
        storage_group.add(self._clear_positions_row)

        self._trash_row = Adw.ActionRow()
        self._trash_row.add_css_class("mono-row")
        self._trash_row.set_title("Trash")
        self._trash_row.set_subtitle("Trash is empty")
        trash_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        trash_buttons.set_valign(Gtk.Align.CENTER)
        open_trash_btn = Gtk.Button(label="Open")
        open_trash_btn.add_css_class("flat")
        open_trash_btn.connect("clicked", lambda *_: self._open_trash_folder())
        trash_buttons.append(open_trash_btn)
        restore_trash_btn = Gtk.Button(label="Restore all")
        restore_trash_btn.add_css_class("flat")
        restore_trash_btn.connect("clicked", lambda *_: self._restore_trash_all())
        trash_buttons.append(restore_trash_btn)
        self._trash_row.add_suffix(trash_buttons)
        storage_group.add(self._trash_row)
        self._refresh_trash_row()

        # -- About / reset -----------------------------------------------
        about_group = Adw.PreferencesGroup()
        about_group.set_title("About")
        about_row = Adw.ActionRow()
        about_row.set_title("Clippiz")
        about_row.set_subtitle(
            f"Version {__version__} · gpu-screen-recorder {self._gsr_version}"
        )
        about_group.add(about_row)

        self._autostart_row = Adw.SwitchRow()
        self._autostart_row.set_title("Start Clippiz in tray on login")
        self._autostart_row.set_subtitle(
            "Creates an XDG autostart entry; it opens hidden in the tray in the "
            "Capture stopped state."
        )
        about_group.add(self._autostart_row)

        self._theme_row = Adw.ActionRow()
        theme_name = str(theme.active_theme().get("name") or "Default")
        self._theme_row.set_title("App theme folder")
        self._theme_row.set_subtitle(
            f"Theme: {theme_name} — edit theme.json or add custom icon/background, then Reload"
        )
        theme_buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        theme_buttons.set_valign(Gtk.Align.CENTER)
        theme_open_btn = Gtk.Button(label="Open folder")
        theme_open_btn.add_css_class("flat")
        theme_open_btn.connect("clicked", lambda *_: self._open_theme_folder())
        theme_buttons.append(theme_open_btn)
        theme_reload_btn = Gtk.Button(label="Reload theme")
        theme_reload_btn.add_css_class("flat")
        theme_reload_btn.connect("clicked", lambda *_: self._reload_theme())
        theme_buttons.append(theme_reload_btn)
        self._theme_row.add_suffix(theme_buttons)
        about_group.add(self._theme_row)

        self._logs_row = Adw.ActionRow()
        self._logs_row.add_css_class("mono-row")
        self._logs_row.set_title("Logs folder")
        self._logs_row.set_subtitle(str(paths.LOG_DIR))
        self._logs_row.set_subtitle_selectable(True)
        logs_btn = Gtk.Button(label="Open")
        logs_btn.set_valign(Gtk.Align.CENTER)
        logs_btn.add_css_class("flat")
        logs_btn.connect("clicked", lambda *_: self._open_logs_folder())
        self._logs_row.add_suffix(logs_btn)
        about_group.add(self._logs_row)

        self._config_row = Adw.ActionRow()
        self._config_row.add_css_class("mono-row")
        self._config_row.set_title("Config folder")
        self._config_row.set_subtitle(str(paths.CONFIG_DIR))
        self._config_row.set_subtitle_selectable(True)
        config_btn = Gtk.Button(label="Open")
        config_btn.set_valign(Gtk.Align.CENTER)
        config_btn.add_css_class("flat")
        config_btn.connect("clicked", lambda *_: self._open_config_folder())
        self._config_row.add_suffix(config_btn)
        about_group.add(self._config_row)

        self._diagnostics_row = Adw.ActionRow()
        self._diagnostics_row.set_title("Diagnostics")
        self._diagnostics_row.set_subtitle("Version, recorder, paths, theme and capture status")
        diag_btn = Gtk.Button(label="Copy")
        diag_btn.set_valign(Gtk.Align.CENTER)
        diag_btn.add_css_class("flat")
        diag_btn.connect("clicked", lambda *_: self._copy_diagnostics())
        self._diagnostics_row.add_suffix(diag_btn)
        about_group.add(self._diagnostics_row)

        upgrades_row = Adw.ActionRow()
        upgrades_row.set_title("Upgrades and changelog")
        upgrades_row.set_subtitle("View what changed in recent Clippiz updates")
        upgrades_btn = Gtk.Button(label="View")
        upgrades_btn.set_valign(Gtk.Align.CENTER)
        upgrades_btn.add_css_class("flat")
        upgrades_btn.connect("clicked", lambda *_: self._open_upgrades_dialog())
        upgrades_row.add_suffix(upgrades_btn)
        about_group.add(upgrades_row)

        reset_row = Adw.ActionRow()
        reset_row.set_title("Reset settings")
        reset_row.set_subtitle("Load the default values into this window; click Apply to save.")
        reset_btn = Gtk.Button(label="Reset")
        reset_btn.set_valign(Gtk.Align.CENTER)
        reset_btn.add_css_class("flat")
        reset_btn.connect("clicked", lambda *_: self._reset_defaults())
        reset_row.add_suffix(reset_btn)
        about_group.add(reset_row)

        # One tab per settings section; each tab keeps its own scrollable page
        # so settings are easier to find than in one long scrolling list.
        self._view_stack = Adw.ViewStack()
        self._view_stack.set_vexpand(True)
        self._view_stack.set_hexpand(True)
        sections = (
            ("capture", "Capture", "media-record-symbolic", (capture_group,)),
            ("apps", "Apps", "applications-games-symbolic", (apps_group, profiles_group)),
            ("encoding", "Encoding", "video-x-generic-symbolic", (encoding_group,)),
            ("audio", "Audio", "audio-volume-high-symbolic", (audio_group,)),
            ("sounds", "Sounds", "audio-x-generic-symbolic", (sound_group,)),
            ("hotkey", "Hotkey", "input-keyboard-symbolic", (hotkey_group,)),
            ("player", "Player", "media-playback-start-symbolic", (player_group,)),
            ("storage", "Storage", "folder-symbolic", (output_group, storage_group)),
            ("about", "About", "emblem-system-symbolic", (about_group,)),
        )
        self._view_switcher = Gtk.Box(
            orientation=Gtk.Orientation.HORIZONTAL, homogeneous=True
        )
        self._view_switcher.add_css_class("clippiz-settings-tabs")
        self._view_tab_buttons: dict[str, Gtk.ToggleButton] = {}
        self._syncing_tabs = False
        for name, title, icon_name, groups in sections:
            page = Adw.PreferencesPage()
            page.set_vexpand(True)
            page.set_hexpand(True)
            for group in groups:
                page.add(group)
            self._view_stack.add_titled_with_icon(page, name, title, icon_name)
            button = Gtk.ToggleButton(label=title)
            button.add_css_class("settings-tab")
            button.set_tooltip_text(title)
            button.connect(
                "toggled",
                lambda btn, section=name: self._on_settings_tab_toggled(btn, section),
            )
            self._view_switcher.append(button)
            self._view_tab_buttons[name] = button
        self._view_stack.set_visible_child_name("capture")
        self._view_stack.connect("notify::visible-child-name", self._sync_settings_tabs)
        self._sync_settings_tabs()
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(self._error_banner)
        content.append(self._view_switcher)
        content.append(self._view_stack)

        self._toasts = Adw.ToastOverlay()
        self._toasts.set_child(content)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(self._toasts)
        self.set_content(toolbar)

    def _on_settings_tab_toggled(
        self, button: Gtk.ToggleButton, name: str
    ) -> None:
        if self._syncing_tabs:
            return
        if not button.get_active():
            # Keep one tab always selected.
            current = self._view_stack.get_visible_child_name()
            if current == name:
                self._syncing_tabs = True
                try:
                    button.set_active(True)
                finally:
                    self._syncing_tabs = False
            return
        if self._view_stack.get_visible_child_name() != name:
            self._view_stack.set_visible_child_name(name)

    def _sync_settings_tabs(self, *_args: Any) -> None:
        if not hasattr(self, "_view_tab_buttons"):
            return
        current = self._view_stack.get_visible_child_name()
        self._syncing_tabs = True
        try:
            for name, button in self._view_tab_buttons.items():
                active = name == current
                if button.get_active() != active:
                    button.set_active(active)
        finally:
            self._syncing_tabs = False

    def _open_theme_folder(self) -> None:
        try:
            theme.ensure_theme_folder()
            paths.THEME_DIR.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(
                ["xdg-open", str(paths.THEME_DIR)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            try:
                toast = Adw.Toast.new(f"Could not open theme folder: {exc}")
                self._toasts.add_toast(toast)
            except Exception:
                pass

    def _apply_theme_branding(self, palette: dict) -> None:
        name = str(palette.get("name") or "Default")
        try:
            self._theme_row.set_subtitle(
                f"Theme: {name} — edits apply live; add custom icon/background in the theme folder"
            )
            self.set_title(f"{palette.get('app_name') or 'Clippiz'} Settings")
            child = self._settings_logo_slot.get_first_child()
            if child is not None:
                self._settings_logo_slot.remove(child)
            self._settings_logo_slot.append(theme.make_app_logo(24))
        except Exception:
            pass
        parent = self.get_transient_for()
        if parent is not None and hasattr(parent, "refresh_theme_branding"):
            try:
                parent.refresh_theme_branding()
            except Exception:
                pass

    def refresh_theme_branding_from_disk(self) -> None:
        """Apply already-reloaded theme palette to open Settings widgets."""
        self._apply_theme_branding(theme.active_theme())

    def _reload_theme(self) -> None:
        palette = theme.reload_theme()
        name = str(palette.get("name") or "Default")
        self._apply_theme_branding(palette)
        try:
            toast = Adw.Toast.new(f"Theme reloaded: {name}")
            toast.set_timeout(3500)
            self._toasts.add_toast(toast)
        except Exception:
            pass

    def _upgrades_text(self) -> str:
        candidates = (
            paths.ROOT / "upgrades" / "README.md",
            paths.PACKAGE_ROOT / "upgrades" / "README.md",
        )
        for path in candidates:
            try:
                if path.is_file():
                    text = path.read_text(encoding="utf-8", errors="replace")
                    return text[:300000]
            except OSError:
                continue
        return "Upgrades listing is not available in this build."

    def _open_upgrades_dialog(self) -> None:
        if self._upgrades_dialog is not None:
            try:
                self._upgrades_dialog.present()
                return
            except Exception:
                self._upgrades_dialog = None
        dialog = Adw.Window()
        dialog.add_css_class("app-window")
        dialog.add_css_class("app-dialog")
        dialog.set_title("Clippiz Upgrades")
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        dialog.set_default_size(720, 620)
        header = Adw.HeaderBar()
        close_btn = Gtk.Button(label="Close")
        close_btn.connect("clicked", lambda *_: dialog.close())
        header.pack_start(close_btn)
        scroller = Gtk.ScrolledWindow()
        scroller.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
        scroller.set_vexpand(True)
        scroller.set_hexpand(True)
        label = Gtk.Label(label=self._upgrades_text())
        label.set_xalign(0.0)
        label.set_yalign(0.0)
        label.set_wrap(True)
        label.set_selectable(True)
        label.set_margin_top(16)
        label.set_margin_bottom(16)
        label.set_margin_start(16)
        label.set_margin_end(16)
        scroller.set_child(label)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(scroller)
        dialog.set_content(toolbar)
        self._upgrades_dialog = dialog

        def on_close(*_args: Any) -> bool:
            if self._upgrades_dialog is dialog:
                self._upgrades_dialog = None
            return False

        dialog.connect("close-request", on_close)
        dialog.present()

    def _make_spin_row(
        self,
        title: str,
        subtitle: str,
        value: int,
        lower: int,
        upper: int,
        step: int,
        page: int,
    ) -> Adw.SpinRow:
        adjustment = Gtk.Adjustment(
            value=max(lower, min(upper, value)),
            lower=lower,
            upper=upper,
            step_increment=step,
            page_increment=page,
        )
        row = Adw.SpinRow.new(adjustment, float(step), 0)
        row.set_width_chars(7)
        row.set_max_width_chars(7)
        row.set_title(title)
        row.set_subtitle(subtitle)
        return row

    # --------------------------------------------------------- data binding
    def _load_into_widgets(self, cfg: dict) -> None:
        self._loading_settings = True
        # Recording source mode and Full Screen capture source.
        source = cfg.get("capture_source") or "auto"
        selected = 0
        for index, (sid, _label) in enumerate(self._source_items):
            if sid == source:
                selected = index
                break
        self._source_row.set_selected(selected)
        self._saved_window_id = int(cfg.get("capture_window_id") or 0)
        self._saved_window_app_id = str(cfg.get("capture_window_app_id") or "")
        self._saved_window_title = str(cfg.get("capture_window_title") or "")
        self._selected_window_id = self._saved_window_id
        self._selected_window_label = self._window_saved_label()
        self._window_missing_label = ""
        capture_mode = str(cfg.get("capture_mode") or "fullscreen")
        self._mode_row.set_selected(1 if capture_mode == "window" else 0)
        if self._on_niri:
            self._refresh_windows(preserve=True, initial=True)

        self._set_spin(self._buffer_row, int(cfg.get("buffer_seconds") or 60))
        self._set_spin(self._fps_row, int(cfg.get("fps") or 60))
        self._cursor_row.set_active(bool(cfg.get("cursor")))

        choice_id = config.encoder_choice_id(cfg)
        enc_index = 0
        for index, eid in enumerate(self._encoder_ids):
            if eid == choice_id:
                enc_index = index
                break
        self._encoder_row.set_selected(enc_index)

        quality = cfg.get("quality", "very_high")
        try:
            quality_index = config.QUALITY_PRESETS.index(quality)
        except ValueError:
            quality_index = config.QUALITY_PRESETS.index("very_high")
        self._quality_row.set_selected(quality_index)

        rate_mode = cfg.get("rate_mode") or config.DEFAULTS["rate_mode"]
        self._rate_row.set_selected(1 if rate_mode == "cbr" else 0)
        self._set_spin(self._bitrate_row, int(cfg.get("bitrate_kbps") or 20000))

        self._audio_output_row.set_active(bool(cfg.get("audio_output")))
        self._audio_mic_row.set_active(bool(cfg.get("audio_mic")))
        self._audio_output_device_row.set_selected(
            self._choice_index(
                self._audio_output_devices,
                str(cfg.get("audio_output_device") or "default_output"),
            )
        )
        self._audio_input_device_row.set_selected(
            self._choice_index(
                self._audio_input_devices,
                str(cfg.get("audio_input_device") or "default_input"),
            )
        )

        sound_name = str(cfg.get("save_sound") or "chime")
        try:
            sound_index = config.SAVE_SOUND_CHOICES.index(sound_name)
        except ValueError:
            sound_index = config.SAVE_SOUND_CHOICES.index("chime")
        self._custom_sound_file = str(cfg.get("save_sound_file") or "").strip()
        self._update_custom_sound_row()
        self._sound_row.set_selected(sound_index)

        self._hotkey_row.set_text(str(cfg.get("hotkey") or ""))

        self._player_hotkeys_switch.set_active(
            bool(cfg.get("player_hotkeys_enabled", True))
        )
        for action, _label in config.PLAYER_HOTKEY_ACTIONS:
            key_name = f"player_hotkey_{action}"
            raw = cfg.get(key_name, config.PLAYER_HOTKEY_DEFAULTS[action])
            try:
                key = config.validate_player_hotkey(raw)
            except ValueError:
                key = config.PLAYER_HOTKEY_DEFAULTS[action]
            try:
                index = self._player_hotkey_choices.index(key)
            except ValueError:
                index = self._player_hotkey_choices.index("None")
            self._player_hotkey_rows[action].set_selected(index)
        self._set_spin(self._retention_row, int(cfg.get("retention_days") or 0))
        self._set_spin(self._max_clips_row, int(cfg.get("max_clips") or 0))
        self._set_spin(
            self._free_space_row, int(cfg.get("min_free_space_gb") or 0)
        )
        self._autostart_row.set_active(bool(cfg.get("autostart_tray", False)))
        self._auto_categorize_row.set_active(
            bool(cfg.get("auto_categorize", True))
        )
        self._name_template_row.set_text(
            str(cfg.get("clip_name_template") or "")
        )
        self._profiles_enabled_row.set_active(
            bool(cfg.get("app_profiles_enabled", True))
        )
        self._profiles = [
            dict(profile)
            for profile in (cfg.get("app_profiles") or [])
            if isinstance(profile, dict)
        ]
        self._rebuild_profile_rows()
        self._sync_sensitivity()
        self._loading_settings = False

    @staticmethod
    def _choice_index(choices: list[tuple[str, str]], value: str) -> int:
        for index, (choice_id, _label) in enumerate(choices):
            if choice_id == value:
                return index
        return 0

    # ---------------------------------------------------- per-app profiles
    def _rebuild_profile_rows(self) -> None:
        if not hasattr(self, "_profiles_group"):
            return
        for widget in self._profile_widgets:
            try:
                self._profiles_group.remove(widget)
            except Exception:  # noqa: BLE001 - widget already gone
                pass
        self._profile_widgets = []
        if not self._profiles:
            empty_row = Adw.ActionRow()
            empty_row.set_title("No app profiles yet")
            empty_row.set_subtitle(
                "Click Add… to create settings for a game or application."
            )
            empty_row.set_activatable(False)
            self._profiles_group.add(empty_row)
            self._profile_widgets.append(empty_row)
            return
        for index, profile in enumerate(self._profiles):
            row = Adw.ActionRow()
            row.set_title(str(profile.get("name") or "App profile"))
            row.set_subtitle(app_intelligence.profile_summary(profile))
            buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
            buttons.set_valign(Gtk.Align.CENTER)
            edit_btn = Gtk.Button(label="Edit")
            edit_btn.add_css_class("flat")
            edit_btn.set_tooltip_text("Edit this app profile")
            edit_btn.connect(
                "clicked", lambda _b, i=index: self._open_profile_dialog(i)
            )
            dup_btn = Gtk.Button(label="Duplicate")
            dup_btn.add_css_class("flat")
            dup_btn.set_tooltip_text("Create an editable copy of this app profile")
            dup_btn.connect(
                "clicked", lambda _b, i=index: self._duplicate_profile(i)
            )
            delete_btn = Gtk.Button(label="Delete")
            delete_btn.add_css_class("flat")
            delete_btn.set_tooltip_text("Remove this app profile")
            delete_btn.connect(
                "clicked", lambda _b, i=index: self._delete_profile(i)
            )
            buttons.append(edit_btn)
            buttons.append(dup_btn)
            buttons.append(delete_btn)
            row.add_suffix(buttons)
            self._profiles_group.add(row)
            self._profile_widgets.append(row)

    def _duplicate_profile(self, index: int) -> None:
        if not (0 <= index < len(self._profiles)):
            return
        if len(self._profiles) >= config.APP_PROFILE_MAX_COUNT:
            self._toast(
                f"Maximum of {config.APP_PROFILE_MAX_COUNT} app profiles reached",
                4000,
            )
            return
        copy = dict(self._profiles[index])
        base_name = str(copy.get("name") or "App profile").strip() or "App profile"
        candidate = f"{base_name} copy"
        existing = {str(p.get("name") or "") for p in self._profiles}
        number = 2
        while candidate in existing:
            candidate = f"{base_name} copy {number}"
            number += 1
        copy["name"] = candidate
        self._profiles.insert(index + 1, copy)
        self._rebuild_profile_rows()
        self._toast(
            f"Duplicated app profile as “{candidate}” — click Apply to save",
            3500,
        )

    def _delete_profile(self, index: int) -> None:
        if not (0 <= index < len(self._profiles)):
            return
        removed = self._profiles.pop(index)
        self._rebuild_profile_rows()
        self._toast(
            f"Removed app profile “{removed.get('name') or 'profile'}” — "
            "click Apply to save",
            3500,
        )

    def _open_profile_dialog(self, index: Optional[int] = None) -> None:
        editing = (
            index is not None and 0 <= index < len(self._profiles)
        )
        profile = dict(self._profiles[index]) if editing else {}

        dialog = Adw.Window()
        dialog.add_css_class("app-window")
        dialog.add_css_class("app-dialog")
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        dialog.set_title(
            "Edit app profile" if editing else "Add app profile"
        )
        dialog.set_default_size(660, 700)
        dialog.set_size_request(520, 480)
        self._profile_dialog = dialog

        header = Adw.HeaderBar()
        header.set_title_widget(
            Gtk.Label(
                label="Edit app profile" if editing else "Add app profile"
            )
        )
        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda *_: dialog.close())
        header.pack_start(cancel_btn)
        save_btn = Gtk.Button(label="Save profile")
        save_btn.add_css_class("suggested-action")
        header.pack_end(save_btn)

        banner = Adw.Banner()
        banner.set_revealed(False)

        page = Adw.PreferencesPage()
        page.set_vexpand(True)
        page.set_hexpand(True)

        match_group = Adw.PreferencesGroup()
        match_group.set_title("Match")
        match_group.set_description(
            "Case-insensitive. App ID supports * wildcards; title matches "
            "part of the window title. At least one is required."
        )
        name_row, name_entry = theme.inline_entry_row("Profile name (optional)")
        name_entry.set_text(str(profile.get("name") or ""))
        match_group.add(name_row)

        app_row, app_entry = theme.inline_entry_row("App ID match")
        app_entry.set_placeholder_text("e.g. steam* or minecraft")
        app_entry.set_text(str(profile.get("match_app_id") or ""))
        match_group.add(app_row)

        title_row, title_entry = theme.inline_entry_row("Window title contains")
        title_entry.set_text(str(profile.get("match_title") or ""))
        match_group.add(title_row)

        category_row, category_entry = theme.inline_entry_row("Category override (optional)")
        category_entry.set_text(str(profile.get("category") or ""))
        match_group.add(category_row)
        page.add(match_group)

        override_group = Adw.PreferencesGroup()
        override_group.set_title("Overrides")
        override_group.set_description(
            "Zero or Use global inherits the main setting from the other tabs."
        )
        fps_spin = self._make_spin_row(
            "FPS override",
            "0 = use global FPS.",
            int(profile.get("fps") or 0),
            0,
            240,
            1,
            15,
        )
        override_group.add(fps_spin)
        buffer_spin = self._make_spin_row(
            "Replay buffer override",
            "Seconds; 0 = use global buffer length.",
            int(profile.get("buffer_seconds") or 0),
            0,
            86400,
            5,
            30,
        )
        override_group.add(buffer_spin)
        bitrate_spin = self._make_spin_row(
            "Bitrate override",
            "Kilobits per second; 0 = use global bitrate.",
            int(profile.get("bitrate_kbps") or 0),
            0,
            200000,
            500,
            1000,
        )
        override_group.add(bitrate_spin)

        encoder_ids: list[Optional[str]] = [None] + [
            choice["id"] for choice in config.ENCODER_CHOICES
        ]
        encoder_labels = ["Use global encoder"] + [
            choice["label"] for choice in config.ENCODER_CHOICES
        ]
        encoder_row = theme.inline_combo_row()
        encoder_row.set_title("Encoder override")
        encoder_row.set_subtitle("Also selects the H.264/HEVC/AV1 codec.")
        encoder_row.set_model(Gtk.StringList.new(encoder_labels))
        selected_encoder = 0
        if profile.get("encoder"):
            try:
                current_id = config.encoder_choice_id(profile)
            except Exception:  # noqa: BLE001
                current_id = None
            if current_id in encoder_ids:
                selected_encoder = encoder_ids.index(current_id)
        encoder_row.set_selected(selected_encoder)
        override_group.add(encoder_row)

        audio_output_row = theme.inline_combo_row()
        audio_output_row.set_title("Desktop audio override")
        audio_output_row.set_model(
            Gtk.StringList.new(["Use global setting", "On", "Off"])
        )
        audio_output_value = profile.get("audio_output")
        audio_output_row.set_selected(
            0 if audio_output_value is None else (1 if audio_output_value else 2)
        )
        override_group.add(audio_output_row)

        audio_mic_row = theme.inline_combo_row()
        audio_mic_row.set_title("Microphone override")
        audio_mic_row.set_model(
            Gtk.StringList.new(["Use global setting", "On", "Off"])
        )
        audio_mic_value = profile.get("audio_mic")
        audio_mic_row.set_selected(
            0 if audio_mic_value is None else (1 if audio_mic_value else 2)
        )
        override_group.add(audio_mic_row)

        output_device_choices: list[tuple[Optional[str], str]] = [
            (None, "Use global setting")
        ] + list(self._audio_output_devices)
        current_output_device = profile.get("audio_output_device")
        if current_output_device and not any(
            cid == current_output_device
            for cid, _label in output_device_choices
        ):
            output_device_choices.append(
                (current_output_device, f"{current_output_device} (saved / custom)")
            )
        output_device_row = theme.inline_combo_row()
        output_device_row.set_title("Desktop audio device override")
        output_device_row.set_model(
            Gtk.StringList.new(
                [label for _cid, label in output_device_choices]
            )
        )
        output_device_row.set_selected(
            next(
                (
                    idx
                    for idx, (cid, _label) in enumerate(output_device_choices)
                    if cid == current_output_device
                ),
                0,
            )
        )
        override_group.add(output_device_row)

        input_device_choices: list[tuple[Optional[str], str]] = [
            (None, "Use global setting")
        ] + list(self._audio_input_devices)
        current_input_device = profile.get("audio_input_device")
        if current_input_device and not any(
            cid == current_input_device
            for cid, _label in input_device_choices
        ):
            input_device_choices.append(
                (current_input_device, f"{current_input_device} (saved / custom)")
            )
        input_device_row = theme.inline_combo_row()
        input_device_row.set_title("Microphone device override")
        input_device_row.set_model(
            Gtk.StringList.new([label for _cid, label in input_device_choices])
        )
        input_device_row.set_selected(
            next(
                (
                    idx
                    for idx, (cid, _label) in enumerate(input_device_choices)
                    if cid == current_input_device
                ),
                0,
            )
        )
        override_group.add(input_device_row)
        page.add(override_group)

        def fail(message: str) -> None:
            banner.set_title(message)
            banner.set_revealed(True)

        def tri_value(selected: int) -> Optional[bool]:
            if selected == 1:
                return True
            if selected == 2:
                return False
            return None

        def save_profile(*_args: Any) -> None:
            banner.set_revealed(False)
            category_text = category_entry.get_text().strip()
            if category_text:
                try:
                    category_text = categories.validate_category_name(
                        category_text
                    )
                except ValueError as exc:
                    fail(str(exc))
                    return
            if not app_entry.get_text().strip() and not title_entry.get_text().strip():
                fail("Enter an app ID match or window title text.")
                return
            enc_idx = int(encoder_row.get_selected())
            encoder_id = (
                encoder_ids[enc_idx] if 0 <= enc_idx < len(encoder_ids) else None
            )
            encoder_choice = next(
                (
                    choice
                    for choice in config.ENCODER_CHOICES
                    if choice["id"] == encoder_id
                ),
                None,
            )
            out_idx = int(output_device_row.get_selected())
            in_idx = int(input_device_row.get_selected())
            raw = {
                "name": name_entry.get_text(),
                "match_app_id": app_entry.get_text(),
                "match_title": title_entry.get_text(),
                "category": category_text,
                "fps": int(round(fps_spin.get_value())) or None,
                "buffer_seconds": int(round(buffer_spin.get_value())) or None,
                "bitrate_kbps": int(round(bitrate_spin.get_value())) or None,
                "encoder": encoder_choice["encoder"] if encoder_choice else None,
                "codec": encoder_choice["codec"] if encoder_choice else None,
                "audio_output": tri_value(int(audio_output_row.get_selected())),
                "audio_mic": tri_value(int(audio_mic_row.get_selected())),
                "audio_output_device": (
                    output_device_choices[out_idx][0]
                    if 0 <= out_idx < len(output_device_choices)
                    else None
                ),
                "audio_input_device": (
                    input_device_choices[in_idx][0]
                    if 0 <= in_idx < len(input_device_choices)
                    else None
                ),
            }
            normalized = config.normalize_app_profile(raw)
            if normalized is None:
                fail("Enter a valid app ID or window title match.")
                return
            if editing and index is not None and 0 <= index < len(self._profiles):
                self._profiles[index] = normalized
            else:
                if len(self._profiles) >= config.APP_PROFILE_MAX_COUNT:
                    fail(
                        f"Maximum {config.APP_PROFILE_MAX_COUNT} app profiles reached."
                    )
                    return
                self._profiles.append(normalized)
            self._rebuild_profile_rows()
            dialog.close()
            self._toast(
                f"App profile “{normalized['name']}” ready — click Apply to save",
                3500,
            )

        save_btn.connect("clicked", save_profile)

        def on_close(*_args: Any) -> bool:
            if self._profile_dialog is dialog:
                self._profile_dialog = None
            return False

        dialog.connect("close-request", on_close)
        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(banner)
        content.append(page)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(content)
        dialog.set_content(toolbar)
        dialog.present()

    # --------------------------------------------------- recording source UI
    def _window_mode(self) -> bool:
        return int(self._mode_row.get_selected()) == 1

    def _window_saved_label(self) -> str:
        if self._saved_window_app_id or self._saved_window_title:
            return window_capture.window_label(
                window_capture.WindowInfo(
                    self._saved_window_id,
                    self._saved_window_app_id,
                    self._saved_window_title,
                )
            )
        if self._saved_window_id:
            return f"window #{self._saved_window_id}"
        return ""

    @staticmethod
    def _match_window(
        windows: list[window_capture.WindowInfo],
        window_id: int,
        app_id: str,
        title: str,
    ) -> Optional[window_capture.WindowInfo]:
        if window_id:
            for window in windows:
                if window.id == window_id:
                    return window
        wanted_app = app_id.strip().casefold()
        wanted_title = title.strip().casefold()
        if not wanted_app and not wanted_title:
            return None
        matches = [
            w
            for w in windows
            if (not wanted_app or w.app_id.casefold() == wanted_app)
            and (not wanted_title or w.title.casefold() == wanted_title)
        ]
        if len(matches) == 1:
            return matches[0]
        if not matches and wanted_app and wanted_title:
            app_matches = [
                w for w in windows if w.app_id.casefold() == wanted_app
            ]
            if len(app_matches) == 1:
                return app_matches[0]
        return None

    def _refresh_windows(self, preserve: bool = True, initial: bool = False) -> None:
        old_id = self._selected_window_id
        old_label = self._selected_window_label
        try:
            windows = window_capture.list_windows()
        except window_capture.WindowCaptureError as exc:
            self._windows_error = str(exc)
            self._window_choices = [None]
            self._window_missing_label = ""
            self._windows_updating = True
            try:
                self._window_row.set_model(
                    Gtk.StringList.new(["Window capture unavailable"])
                )
                self._window_row.set_selected(0)
            finally:
                self._windows_updating = False
            self._window_refresh_row.set_subtitle("Window list unavailable")
            self._window_status_label.set_label(str(exc))
            self._sync_sensitivity()
            return

        self._windows_error = ""
        choices: list[Optional[window_capture.WindowInfo]] = [None]
        labels = ["Select an application window…"]
        for window in windows:
            choices.append(window)
            labels.append(window_capture.window_label(window))

        selected_index = 0
        missing_label = ""
        if initial or preserve:
            chosen: Optional[window_capture.WindowInfo] = None
            if initial and not old_id:
                chosen = self._match_window(
                    windows,
                    self._saved_window_id,
                    self._saved_window_app_id,
                    self._saved_window_title,
                )
            elif old_id:
                chosen = self._match_window(windows, old_id, "", "")
                if chosen is None and not initial:
                    missing_label = old_label or f"window #{old_id}"
            if initial and chosen is None and (
                self._saved_window_id
                or self._saved_window_app_id
                or self._saved_window_title
            ):
                missing_label = old_label or self._window_saved_label()
            if chosen is not None:
                for index, window in enumerate(choices):
                    if window is not None and window.id == chosen.id:
                        selected_index = index
                        break

        self._window_choices = choices
        self._window_missing_label = missing_label
        self._windows_updating = True
        try:
            self._window_row.set_model(Gtk.StringList.new(labels))
            if 0 <= selected_index < len(choices):
                self._window_row.set_selected(selected_index)
        finally:
            self._windows_updating = False
        chosen = choices[selected_index] if 0 <= selected_index < len(choices) else None
        self._selected_window_id = chosen.id if chosen is not None else 0
        self._selected_window_label = (
            window_capture.window_label(chosen) if chosen is not None else ""
        )
        self._window_refresh_row.set_subtitle(
            f"{len(windows)} running window(s) — refreshes every 2 seconds"
        )
        self._update_window_status_text()
        self._sync_sensitivity()

    def _update_window_status_text(self) -> None:
        if self._windows_error:
            text = self._windows_error
        elif not any(window is not None for window in self._window_choices):
            text = (
                "No running application windows found. Open the app/game, then "
                "click Refresh (the list also refreshes every 2 seconds).\n"
                + window_capture.DYNAMIC_TARGET_HELP
            )
        elif self._window_missing_label:
            text = (
                f"Selected window “{self._window_missing_label}” is no longer "
                "running. Choose another window or switch to Full Screen.\n"
                + window_capture.DYNAMIC_TARGET_HELP
            )
        else:
            text = window_capture.DYNAMIC_TARGET_HELP
        self._window_status_label.set_label(text)

    def _windows_timer(self) -> bool:
        if self._closed:
            return False
        if self._on_niri and self._window_mode() and not self._applying and self.get_mapped():
            self._refresh_windows(preserve=True)
        return True

    def _on_mode_changed(self, *_args: Any) -> None:
        if self._loading_settings:
            self._sync_sensitivity()
            return
        if self._on_niri and self._window_mode():
            self._refresh_windows(preserve=True)
        self._sync_sensitivity()

    def _on_window_selected(self, *_args: Any) -> None:
        if self._windows_updating:
            return
        idx = int(self._window_row.get_selected())
        chosen = (
            self._window_choices[idx]
            if 0 <= idx < len(self._window_choices)
            else None
        )
        if chosen is not None:
            self._selected_window_id = chosen.id
            self._selected_window_label = window_capture.window_label(chosen)
            self._window_missing_label = ""
        else:
            self._selected_window_id = 0
            self._selected_window_label = ""
        self._update_window_status_text()
        self._sync_sensitivity()

    @staticmethod
    def _set_spin(row: Adw.SpinRow, value: int) -> None:
        adjustment = row.get_adjustment()
        clamped = max(adjustment.get_lower(), min(adjustment.get_upper(), value))
        row.set_value(clamped)

    def _collect(self) -> dict:
        cfg = dict(self._cfg)

        src_idx = int(self._source_row.get_selected())
        if 0 <= src_idx < len(self._source_items):
            cfg["capture_source"] = self._source_items[src_idx][0]
        else:
            cfg["capture_source"] = "auto"
        mode = "window" if self._window_mode() else "fullscreen"
        cfg["capture_mode"] = mode
        if mode == "window":
            if not self._on_niri:
                raise ValueError("Specific App / Game requires niri. Select Full Screen to continue.")
            if self._windows_error:
                raise ValueError(
                    f"Specific App/Game capture unavailable: {self._windows_error}"
                )
            win_idx = int(self._window_row.get_selected())
            chosen = (
                self._window_choices[win_idx]
                if 0 <= win_idx < len(self._window_choices)
                else None
            )
            if chosen is None:
                raise ValueError(
                    "Choose a running application window for Specific App/Game "
                    "mode, or switch to Full Screen."
                )
            try:
                current_windows = window_capture.list_windows()
            except window_capture.WindowCaptureError as exc:
                raise ValueError(
                    f"Specific App/Game capture unavailable: {exc}"
                ) from exc
            fresh = next(
                (w for w in current_windows if w.id == chosen.id), None
            )
            if fresh is None:
                raise ValueError(
                    "Selected application window is no longer running "
                    f"({window_capture.window_label(chosen)}). Choose another "
                    "window or switch to Full Screen."
                )
            cfg["capture_window_id"] = fresh.id
            cfg["capture_window_app_id"] = fresh.app_id
            cfg["capture_window_title"] = fresh.title

        cfg["buffer_seconds"] = int(round(self._buffer_row.get_value()))
        cfg["fps"] = int(round(self._fps_row.get_value()))
        cfg["cursor"] = bool(self._cursor_row.get_active())

        enc_idx = int(self._encoder_row.get_selected())
        if 0 <= enc_idx < len(self._encoder_ids):
            choice_id = self._encoder_ids[enc_idx]
        else:
            choice_id = "gpu-h264"
        choice = next(
            (c for c in config.ENCODER_CHOICES if c["id"] == choice_id),
            config.ENCODER_CHOICES[0],
        )
        cfg["encoder"] = choice["encoder"]
        cfg["codec"] = choice["codec"]

        q_idx = int(self._quality_row.get_selected())
        if 0 <= q_idx < len(config.QUALITY_PRESETS):
            cfg["quality"] = config.QUALITY_PRESETS[q_idx]
        else:
            cfg["quality"] = "very_high"

        cfg["rate_mode"] = "cbr" if int(self._rate_row.get_selected()) == 1 else "auto"
        cfg["bitrate_kbps"] = int(round(self._bitrate_row.get_value()))
        cfg["audio_output"] = bool(self._audio_output_row.get_active())
        cfg["audio_mic"] = bool(self._audio_mic_row.get_active())
        out_device_idx = int(self._audio_output_device_row.get_selected())
        if 0 <= out_device_idx < len(self._audio_output_devices):
            cfg["audio_output_device"] = self._audio_output_devices[out_device_idx][0]
        else:
            cfg["audio_output_device"] = "default_output"
        in_device_idx = int(self._audio_input_device_row.get_selected())
        if 0 <= in_device_idx < len(self._audio_input_devices):
            cfg["audio_input_device"] = self._audio_input_devices[in_device_idx][0]
        else:
            cfg["audio_input_device"] = "default_input"

        sound_idx = int(self._sound_row.get_selected())
        if 0 <= sound_idx < len(config.SAVE_SOUND_CHOICES):
            cfg["save_sound"] = config.SAVE_SOUND_CHOICES[sound_idx]
        else:
            cfg["save_sound"] = "chime"
        if cfg["save_sound"] == "custom":
            try:
                cfg["save_sound_file"] = sounds.validate_custom_sound_file(
                    self._custom_sound_file
                )
            except ValueError as exc:
                raise ValueError(f"Custom clip sound: {exc}") from exc
        else:
            cfg["save_sound_file"] = self._custom_sound_file.strip()

        cfg["retention_days"] = int(round(self._retention_row.get_value()))
        cfg["max_clips"] = int(round(self._max_clips_row.get_value()))
        cfg["min_free_space_gb"] = int(round(self._free_space_row.get_value()))
        cfg["autostart_tray"] = bool(self._autostart_row.get_active())

        cfg["auto_categorize"] = bool(self._auto_categorize_row.get_active())
        try:
            cfg["clip_name_template"] = config.validate_clip_name_template(
                self._name_template_row.get_text()
            )
        except ValueError as exc:
            raise ValueError(f"Clip filename template: {exc}") from exc
        cfg["app_profiles_enabled"] = bool(
            self._profiles_enabled_row.get_active()
        )
        cfg["app_profiles"] = [dict(profile) for profile in self._profiles]

        # Raises ValueError with a useful message if invalid.
        cfg["hotkey"] = config.validate_hotkey(self._hotkey_row.get_text())

        cfg["player_hotkeys_enabled"] = bool(
            self._player_hotkeys_switch.get_active()
        )
        used_player_keys: dict[str, str] = {}
        for action, action_label in config.PLAYER_HOTKEY_ACTIONS:
            row = self._player_hotkey_rows[action]
            index = int(row.get_selected())
            if 0 <= index < len(self._player_hotkey_choices):
                key = self._player_hotkey_choices[index]
            else:
                key = "None"
            cfg[f"player_hotkey_{action}"] = key
            if key != "None":
                if key in used_player_keys:
                    raise ValueError(
                        f"Player shortcut '{key}' is assigned to both "
                        f"'{used_player_keys[key]}' and '{action_label}'. "
                        "Choose a different key or Disabled for one of them."
                    )
                used_player_keys[key] = action_label
        return config.normalize_config(cfg)

    # ------------------------------------------------------------- handlers
    def _on_encoder_changed(self, *_args: Any) -> None:
        self._sync_sensitivity()

    def _on_rate_mode_changed(self, *_args: Any) -> None:
        self._sync_sensitivity()

    def _sync_sensitivity(self) -> None:
        cbr = int(self._rate_row.get_selected()) == 1
        self._quality_row.set_sensitive(not cbr)
        self._bitrate_row.set_sensitive(cbr)
        self._audio_output_device_row.set_sensitive(
            bool(self._audio_output_row.get_active())
        )
        self._audio_input_device_row.set_sensitive(
            bool(self._audio_mic_row.get_active())
        )
        window_mode = self._window_mode()
        self._source_row.set_visible(not window_mode)
        self._source_row.set_sensitive(not window_mode)
        self._kms_row.set_visible(not window_mode)
        if window_mode:
            self._mode_row.set_subtitle(
                "Record one selected running application window via niri Dynamic Cast Target."
                if self._on_niri else "Unavailable in this session. Choose Full Screen."
            )
        else:
            self._mode_row.set_subtitle(
                "Record the selected monitor/source as configured below."
            )
        for widget in (
            self._window_row,
            self._window_refresh_row,
            self._window_status_row,
        ):
            widget.set_visible(window_mode and self._on_niri)
        has_windows = any(w is not None for w in self._window_choices)
        self._window_row.set_sensitive(
            window_mode and not self._windows_error and has_windows
        )
        self._window_refresh_btn.set_sensitive(not self._applying)
        player_enabled = bool(self._player_hotkeys_switch.get_active())
        for row in self._player_hotkey_rows.values():
            row.set_sensitive(player_enabled)
        sound_idx = int(self._sound_row.get_selected())
        sound_choice = (
            config.SAVE_SOUND_CHOICES[sound_idx]
            if 0 <= sound_idx < len(config.SAVE_SOUND_CHOICES)
            else "off"
        )
        can_test_sound = sound_choice != "off" and (
            sound_choice != "custom" or bool(self._custom_sound_file)
        )
        self._sound_test_btn.set_sensitive(can_test_sound)
        self._clear_sound_btn.set_sensitive(bool(self._custom_sound_file))
        enc_idx = int(self._encoder_row.get_selected())
        available = True
        if 0 <= enc_idx < len(self._encoder_ids):
            available = self._encoder_available.get(self._encoder_ids[enc_idx], True)
        if available:
            self._encoder_row.remove_css_class("error")
        else:
            self._encoder_row.add_css_class("error")

    def _on_hotkey_changed(self, *_args: Any) -> None:
        if not self._on_niri:
            return
        self._validate_hotkey_field()
        self._update_niri_status()

    def _on_player_hotkeys_toggled(self, *_args: Any) -> None:
        self._sync_sensitivity()

    def _on_sound_changed(self, *_args: Any) -> None:
        self._sync_sensitivity()

    def _refresh_kms_row(self) -> None:
        server = paths.GSR_KMS_SERVER
        granted = False
        if not server.is_file():
            subtitle = "gsr-kms-server not found in this install"
            show_grant = False
        else:
            granted = gsr.kms_server_has_capability(server)
            if granted:
                subtitle = (
                    "Ready — direct monitor capture can start without "
                    "asking for authentication"
                )
            elif self._kms_last_error:
                subtitle = self._kms_last_error[:260]
            else:
                lockout = gsr.faillock_lockout_status()
                if lockout:
                    subtitle = gsr.faillock_lockout_message(lockout)
                else:
                    subtitle = (
                        "Not granted — click Grant… and enter your own Linux "
                        "account password (not root) to avoid recorder authentication prompts"
                        if self._on_x11 else
                        "Not granted — click Grant… and enter your own Linux "
                        "account password (not root); Portal picker needs none"
                    )
            show_grant = not granted
        self._kms_row.set_subtitle(subtitle)
        self._kms_grant_btn.set_visible(show_grant)
        self._kms_grant_btn.set_sensitive(show_grant and not self._kms_granting)
        self._kms_grant_btn.set_label("Waiting…" if self._kms_granting else "Grant…")

    def _on_grant_kms_permission(self) -> None:
        if self._kms_granting:
            return
        self._kms_granting = True
        self._refresh_kms_row()
        self._toast(
            "Authenticate once to grant direct monitor permission…", 4000
        )

        def worker() -> None:
            try:
                ok, message = gsr.grant_kms_server_capability()
            except Exception as exc:  # noqa: BLE001
                ok, message = False, str(exc)
            self._post(self._kms_grant_done, ok, message)

        threading.Thread(
            target=worker, daemon=True, name="bm-grant-kms"
        ).start()

    def _kms_grant_done(self, ok: bool, message: str) -> None:
        self._kms_granting = False
        self._kms_last_error = "" if ok else str(message or "")
        self._refresh_kms_row()
        self._toast(message, 5000 if ok else 9000)
        if ok:
            self._error_banner.set_revealed(False)

    def _update_custom_sound_row(self) -> None:
        if self._custom_sound_file:
            self._custom_sound_row.set_subtitle(self._custom_sound_file)
            self._custom_sound_row.set_tooltip_text(self._custom_sound_file)
        else:
            self._custom_sound_row.set_subtitle(
                "No file selected — choose an MP3/audio file"
            )
            self._custom_sound_row.set_tooltip_text(None)
        if hasattr(self, "_clear_sound_btn"):
            self._clear_sound_btn.set_sensitive(bool(self._custom_sound_file))

    def _set_custom_sound_path(self, path: str) -> bool:
        try:
            cleaned = sounds.validate_custom_sound_file(path)
        except ValueError as exc:
            self._toast(str(exc), 4750)
            return False
        self._custom_sound_file = cleaned
        self._update_custom_sound_row()
        try:
            self._sound_row.set_selected(
                config.SAVE_SOUND_CHOICES.index("custom")
            )
        except ValueError:
            pass
        self._sync_sensitivity()
        return True

    def _on_choose_custom_sound(self) -> None:
        dialog = Gtk.FileDialog()
        dialog.set_title("Choose clip-saved MP3 / audio file")
        dialog.set_modal(True)
        mp3_filter = Gtk.FileFilter()
        mp3_filter.set_name("MP3 audio (*.mp3)")
        mp3_filter.add_pattern("*.mp3")
        mp3_filter.add_pattern("*.MP3")
        audio_filter = Gtk.FileFilter()
        audio_filter.set_name("Supported audio files")
        for pattern in (
            "*.mp3", "*.MP3", "*.wav", "*.WAV", "*.ogg", "*.oga",
            "*.flac", "*.m4a", "*.aac", "*.opus",
        ):
            audio_filter.add_pattern(pattern)
        filters = Gio.ListStore.new(Gtk.FileFilter)
        filters.append(mp3_filter)
        filters.append(audio_filter)
        dialog.set_filters(filters)
        dialog.set_default_filter(mp3_filter)

        def on_chosen(dlg: Gtk.FileDialog, result: Gio.AsyncResult) -> None:
            try:
                gfile = dlg.open_finish(result)
            except GLib.Error:
                return  # cancelled
            if gfile is not None and gfile.get_path():
                self._set_custom_sound_path(gfile.get_path())

        try:
            dialog.open(self, None, on_chosen)
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not open file chooser: {exc}", 4500)

    def _on_clear_custom_sound(self) -> None:
        self._custom_sound_file = ""
        self._update_custom_sound_row()
        idx = int(self._sound_row.get_selected())
        choice = (
            config.SAVE_SOUND_CHOICES[idx]
            if 0 <= idx < len(config.SAVE_SOUND_CHOICES)
            else ""
        )
        if choice == "custom":
            try:
                self._sound_row.set_selected(
                    config.SAVE_SOUND_CHOICES.index("chime")
                )
            except ValueError:
                pass
        self._sync_sensitivity()
        self._toast("Custom sound cleared", 2500)

    def _on_test_sound(self) -> None:
        idx = int(self._sound_row.get_selected())
        if not (0 <= idx < len(config.SAVE_SOUND_CHOICES)):
            return
        name = config.SAVE_SOUND_CHOICES[idx]
        if name == "off":
            self._toast("Sound is set to Off")
            return
        if name == "custom" and not self._custom_sound_file:
            self._toast("Choose an MP3/audio file first", 4000)
            return
        if not sounds.play_save_sound(name, self._custom_sound_file):
            self._toast(
                "Could not play sound (choose an audio file or check audio player)",
                4500,
            )

    def _validate_hotkey_field(self) -> bool:
        text = self._hotkey_row.get_text().strip()
        try:
            config.validate_hotkey(text)
        except ValueError as exc:
            self._hotkey_row.add_css_class("error")
            self._hotkey_status_label.remove_css_class("dim")
            self._hotkey_status_label.add_css_class("error")
            self._hotkey_status_label.set_label(str(exc))
            return False
        self._hotkey_row.remove_css_class("error")
        self._hotkey_status_label.remove_css_class("error")
        self._hotkey_status_label.add_css_class("dim")
        self._hotkey_status_label.set_label(self._hotkey_status_text())
        return True

    def _hotkey_status_text(self) -> str:
        hotkey = self._hotkey_row.get_text().strip() or "—"
        try:
            conflicts = (
                niri.find_hotkey_conflicts(hotkey)
                if self._hotkey_row.get_text().strip()
                else []
            )
        except Exception:
            conflicts = []
        if conflicts:
            where = ", ".join(str(path) for path in conflicts[:2])
            return f"Conflict: {hotkey} is already bound in {where} — choose another shortcut."
        if self._niri_connected:
            return (
                f"Active in niri — press {hotkey} to save a clip. "
                "Changing the shortcut updates it live."
            )
        return (
            "Not active in niri yet — click Enable automatically (or Apply) "
            "and Clippiz will add its include line safely. No manual config edit."
        )

    def _update_niri_status(self) -> None:
        if not self._on_niri:
            return
        try:
            self._niri_connected = bool(niri.status().get("connected"))
        except Exception as exc:
            _log_setting_error(f"niri status failed: {exc!r}")
            self._niri_connected = False
        if self._hotkey_row.has_css_class("error"):
            return
        self._hotkey_status_label.set_label(self._hotkey_status_text())
        if hasattr(self, "_enable_hotkey_btn"):
            self._enable_hotkey_btn.set_visible(not self._niri_connected)
            self._enable_hotkey_btn.set_sensitive(
                not self._hotkey_enabling and not self._applying
            )

    def _on_enable_niri_hotkey(self) -> None:
        if self._hotkey_enabling:
            return
        text = self._hotkey_row.get_text().strip()
        try:
            hotkey = config.validate_hotkey(text)
        except ValueError as exc:
            self._toast(str(exc), 4500)
            return
        self._hotkey_enabling = True
        self._update_niri_status()
        self._toast("Enabling hotkey in niri…", 2500)

        def worker() -> None:
            try:
                niri.write_binds(hotkey)
                ok, message = niri.ensure_include()
            except Exception as exc:  # noqa: BLE001
                ok, message = False, str(exc)
            self._post(self._enable_hotkey_done, ok, message)

        threading.Thread(
            target=worker, daemon=True, name="bm-enable-hotkey"
        ).start()

    def _enable_hotkey_done(self, ok: bool, message: str) -> None:
        self._hotkey_enabling = False
        self._update_niri_status()
        self._toast(message, 4500 if ok else 7000)

    def _open_hotkey_recorder(self) -> None:
        if self._hotkey_dialog is not None:
            try:
                self._hotkey_dialog.present()
                return
            except Exception:
                self._hotkey_dialog = None
        dialog = Adw.Window()
        dialog.add_css_class("app-window")
        dialog.add_css_class("app-dialog")
        dialog.set_title("Record save shortcut")
        dialog.set_transient_for(self)
        dialog.set_modal(True)
        dialog.set_default_size(440, 250)
        dialog.set_resizable(False)
        header = Adw.HeaderBar()
        cancel_btn = Gtk.Button(label="Cancel")
        cancel_btn.connect("clicked", lambda *_: dialog.close())
        header.pack_start(cancel_btn)
        body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=12)
        body.set_valign(Gtk.Align.CENTER)
        body.set_hexpand(True)
        body.set_vexpand(True)
        body.set_margin_top(16)
        body.set_margin_bottom(16)
        body.set_margin_start(16)
        body.set_margin_end(16)
        key_icon = Gtk.Image.new_from_icon_name("input-keyboard-symbolic")
        key_icon.set_pixel_size(20)
        prompt = Gtk.Box(spacing=8)
        prompt.append(key_icon)
        title = Gtk.Label(label="Press your shortcut now", xalign=0.0)
        title.add_css_class("title-3")
        prompt.append(title)
        body.append(prompt)
        hint = Gtk.Label(
            label=(
                "Include at least one modifier (Mod, Ctrl, Alt or Shift) plus a key. "
                "F1–F12 and Print also work alone. Press Esc to cancel."
            )
        )
        hint.set_wrap(True)
        hint.set_xalign(0.0)
        hint.add_css_class("dim")
        body.append(hint)
        preview = Gtk.Label(label="Waiting for keys", halign=Gtk.Align.START, xalign=0.0)
        preview.add_css_class("hotkey-chip")
        preview.set_wrap(True)
        body.append(preview)
        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.set_content(body)
        dialog.set_content(toolbar)

        modifier_keys = {
            "Shift_L", "Shift_R", "Control_L", "Control_R", "Alt_L", "Alt_R",
            "Meta_L", "Meta_R", "Super_L", "Super_R", "Hyper_L", "Hyper_R",
            "Caps_Lock", "Num_Lock", "ISO_Level3_Shift", "ISO_Level5_Shift",
        }
        gdk = Gdk
        mod_type = gdk.ModifierType

        def on_key(_controller: Any, keyval: int, _keycode: int, state: Any) -> bool:
            key_name = gdk.keyval_name(keyval) or ""
            if key_name == "Escape":
                dialog.close()
                return True
            if not key_name or key_name in modifier_keys:
                return True
            ctrl = bool(state & mod_type.CONTROL_MASK)
            alt = bool(state & mod_type.ALT_MASK)
            shift = bool(state & mod_type.SHIFT_MASK)
            super_key = bool(
                state & (mod_type.SUPER_MASK | mod_type.META_MASK)
            )
            try:
                candidate = config.hotkey_from_key_event(
                    key_name,
                    ctrl=ctrl,
                    alt=alt,
                    shift=shift,
                    super_key=super_key,
                )
            except ValueError as exc:
                preview.set_label(str(exc))
                return True
            preview.set_label(candidate)
            self._hotkey_row.set_text(candidate)
            self._validate_hotkey_field()
            dialog.close()
            self._toast(
                f"Shortcut set to {candidate} — click Apply to save it", 4500
            )
            return True

        controller = Gtk.EventControllerKey()
        controller.set_propagation_phase(Gtk.PropagationPhase.CAPTURE)
        controller.connect("key-pressed", on_key)
        dialog.add_controller(controller)
        self._hotkey_dialog = dialog

        def on_close(*_args: Any) -> bool:
            if self._hotkey_dialog is dialog:
                self._hotkey_dialog = None
            return False

        dialog.connect("close-request", on_close)
        dialog.present()
        try:
            dialog.grab_focus()
        except Exception:
            pass

    def _on_copy_include(self) -> None:
        self._copy_hotkey_text(niri.include_line())

    def _copy_hotkey_text(self, text: str) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            return
        try:
            display.get_clipboard().set(GObject.Value(str, text))
            self._toast("Copied to clipboard")
        except Exception as exc:
            self._toast(f"Could not copy: {exc}")

    def _refresh_trash_row(self) -> None:
        try:
            entries = trash.list_trash()
            if not entries:
                self._trash_row.set_subtitle("Trash is empty")
                return
            total = sum(int(item.get("size") or 0) for item in entries)
            noun = "clip" if len(entries) == 1 else "clips"
            self._trash_row.set_subtitle(
                f"{len(entries)} {noun} · {format_size(total)} · restorable"
            )
        except Exception as exc:  # noqa: BLE001
            self._trash_row.set_subtitle(f"Unavailable: {exc}")

    def _open_trash_folder(self) -> None:
        try:
            folder = trash.trash_dir()
            folder.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(
                ["xdg-open", str(folder)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            self._toast(f"Could not open Trash folder: {exc}", 4500)

    def _restore_trash_all(self) -> None:
        entries = trash.list_trash()
        if not entries:
            self._toast("Trash is empty", 2500)
            return
        restored = len(trash.restore_all())
        self._refresh_trash_row()
        self._refresh_library_usage()
        self._toast(
            f"Restored {restored} clip{'s' if restored != 1 else ''} from Trash",
            3500,
        )

    def _clear_player_positions(self) -> None:
        cleared = player_state.clear_all_positions()
        self._toast(
            f"Cleared {cleared} saved playback position{'s' if cleared != 1 else ''}",
            3000,
        )

    def _run_storage_cleanup(self) -> None:
        self._storage_cleanup_row.set_subtitle("Cleaning up…")

        def worker() -> None:
            payload: Optional[dict] = None
            error: Optional[str] = None
            try:
                payload = maintenance.safe_cleanup()
            except Exception as exc:  # noqa: BLE001
                error = str(exc)
            self._post(self._storage_cleanup_done, payload, error)

        threading.Thread(
            target=worker, daemon=True, name="bm-storage-cleanup"
        ).start()

    def _storage_cleanup_done(
        self, payload: Optional[dict], error: Optional[str]
    ) -> None:
        if error or payload is None:
            self._storage_cleanup_row.set_subtitle(f"Cleanup failed: {error or 'unknown error'}")
            self._toast(f"Storage cleanup failed: {error or 'unknown error'}", 5000)
            return
        total = sum(
            len(payload.get(key) or [])
            if isinstance(payload.get(key), list)
            else int(payload.get(key) or 0)
            for key in (
                "temp_files",
                "share_cache",
                "category_styles",
                "empty_categories",
                "player_positions",
                "favorites",
            )
        )
        total += int(payload.get("trash_expired") or 0)
        total += int(payload.get("thumbnails") or 0)
        total += int(payload.get("duration_entries") or 0)
        self._storage_cleanup_row.set_subtitle(
            "Remove stale temp files, expired trash, old share conversions and orphan caches"
        )
        self._refresh_library_usage()
        self._refresh_trash_row()
        self._toast(f"Storage cleanup finished — removed {total} stale item(s)", 4000)

    def _refresh_library_usage(self) -> None:
        try:
            usage = maintenance.library_usage()
            count = int(usage.get("clips") or 0)
            size = format_size(int(usage.get("total_size") or 0))
            free_raw = int(usage.get("free_bytes") or -1)
            free = format_size(free_raw) if free_raw >= 0 else "unknown"
            noun = "clip" if count == 1 else "clips"
            self._library_usage_row.set_subtitle(
                f"{count} {noun} · {size} used · {free} free on disk"
            )
        except Exception as exc:  # noqa: BLE001 - usage is informational
            self._library_usage_row.set_subtitle(f"Unavailable: {exc}")

    def _open_logs_folder(self) -> None:
        try:
            paths.LOG_DIR.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(
                ["xdg-open", str(paths.LOG_DIR)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            self._toast(f"Could not open logs folder: {exc}", 4500)

    def _diagnostics_text(self) -> str:
        status = None
        try:
            status = client.daemon_status(timeout=0.5)
        except Exception:
            status = None
        state = str(status.get("state") or "offline") if isinstance(status, dict) else "offline"
        hotkey = self._cfg.get("hotkey", "") if self._on_niri else "managed by desktop"
        lines = [
            f"{theme.active_app_name()} {__version__}",
            f"gpu-screen-recorder {self._gsr_version}",
            f"root={paths.ROOT}",
            f"clips={paths.CLIPS_DIR}",
            f"config={paths.CONFIG_FILE}",
            f"theme={theme.active_theme().get('name') or 'Default'}",
            f"capture_state={state}",
            f"session={desktop.session_type() or 'unknown'}",
            f"capture_source={gsr.capture_source(self._cfg)}",
            f"hotkey={hotkey}",
        ]
        return "\n".join(lines)

    def _copy_diagnostics(self) -> None:
        display = Gdk.Display.get_default()
        if display is None:
            self._toast("No display available to copy diagnostics", 3000)
            return
        try:
            display.get_clipboard().set(GObject.Value(str, self._diagnostics_text()))
            self._toast("Diagnostics copied to clipboard", 2500)
        except Exception as exc:  # noqa: BLE001
            self._toast(f"Could not copy diagnostics: {exc}", 4500)

    def _open_config_folder(self) -> None:
        try:
            paths.CONFIG_DIR.mkdir(parents=True, exist_ok=True)
            subprocess.Popen(
                ["xdg-open", str(paths.CONFIG_DIR)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            self._toast(f"Could not open config folder: {exc}", 4500)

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
            self._toast(f"Could not open folder: {exc}")

    def _reset_defaults(self) -> None:
        defaults = dict(config.DEFAULTS)
        defaults["encoder"] = "gpu"
        defaults["codec"] = "h264"
        self._load_into_widgets(defaults)
        self._sync_sensitivity()
        if self._on_niri:
            self._validate_hotkey_field()
        self._toast("Defaults loaded — click Apply to save")

    def _toast(self, text: str, timeout: int = 3000) -> None:
        try:
            toast = Adw.Toast.new(text)
            toast.set_timeout(timeout)
            self._toasts.add_toast(toast)
        except Exception:
            pass

    # ---------------------------------------------------------------- apply
    def _show_error(self, message: str) -> None:
        self._error_banner.set_title(message)
        self._error_banner.set_revealed(True)

    def _post(self, callback: Callable[..., Any], *args: Any) -> None:
        def run() -> bool:
            if self._closed:
                return False
            try:
                callback(*args)
            except Exception as exc:  # noqa: BLE001
                _log_setting_error(f"Settings UI callback error: {exc!r}")
            return False

        GLib.idle_add(run)

    def _apply(self) -> None:
        if self._applying:
            return
        try:
            new_cfg = self._collect()
        except ValueError as exc:
            self._show_error(str(exc))
            if "hotkey" in str(exc).lower():
                self._hotkey_row.grab_focus()
            return
        self._error_banner.set_revealed(False)
        self._applying = True
        self._apply_btn.set_sensitive(False)
        self._apply_btn.set_label("Applying…")
        self._cancel_btn.set_sensitive(False)

        def worker() -> None:
            saved: Optional[dict] = None
            info_msg: Optional[str] = None
            warn_msg: Optional[str] = None
            err_msg: Optional[str] = None
            if self._on_niri:
                try:
                    hotkey_error = niri.validate_hotkey_with_niri(new_cfg["hotkey"])
                except Exception as exc:  # noqa: BLE001
                    hotkey_error = f"Could not validate hotkey: {exc}"
                if hotkey_error:
                    self._post(self._apply_done, None, None, hotkey_error)
                    return
            try:
                ok_autostart, autostart_msg = autostart.apply_autostart(
                    bool(new_cfg.get("autostart_tray")), paths.ENTRYPOINT
                )
            except Exception as exc:  # noqa: BLE001
                ok_autostart, autostart_msg = False, str(exc)
            if not ok_autostart:
                self._post(
                    self._apply_done,
                    None,
                    None,
                    f"Could not update login autostart: {autostart_msg}",
                )
                return
            try:
                saved = config.save_config(new_cfg)
            except Exception as exc:  # noqa: BLE001
                err_msg = f"Could not save settings: {exc}"
                self._post(self._apply_done, None, None, err_msg)
                return
            if self._on_niri:
                try:
                    niri.write_binds(saved["hotkey"])
                    if not niri.is_connected() and paths.user_niri_config_file().exists():
                        inc_ok, inc_msg = niri.ensure_include()
                        if not inc_ok:
                            warn_msg = (
                                "niri hotkey include could not be added automatically: "
                                f"{inc_msg}"
                            )
                except Exception as exc:  # noqa: BLE001
                    err_msg = f"Settings saved, but the niri binds file could not be written: {exc}"

            try:
                online = client.daemon_status(timeout=0.6) is not None
            except Exception:
                online = False
            if online:
                try:
                    result = client.request("reload", timeout=25.0)
                    if result.get("restarted"):
                        info_msg = (
                            "Settings saved — capture restarted "
                            "(pick a screen if prompted)."
                        )
                    elif result.get("stopped") and result.get("changed"):
                        info_msg = (
                            "Settings saved — capture is stopped; start capture "
                            "to apply the capture changes."
                        )
                    elif result.get("hotkey_file_updated"):
                        info_msg = "Settings saved — hotkey updated."
                    else:
                        info_msg = "Settings saved."
                except Exception as exc:  # noqa: BLE001
                    msg = f"Settings saved, but capture did not reload: {exc}"
                    err_msg = f"{err_msg} {msg}" if err_msg else msg
            else:
                info_msg = (
                    "Settings saved. Capture service is not running; "
                    "start capture to apply."
                )
            if warn_msg:
                info_msg = f"{info_msg} {warn_msg}" if info_msg else warn_msg
            self._post(self._apply_done, saved, info_msg, err_msg)

        threading.Thread(target=worker, daemon=True, name="bm-settings-apply").start()

    def _apply_done(
        self,
        saved: Optional[dict],
        info_msg: Optional[str],
        err_msg: Optional[str],
    ) -> None:
        self._applying = False
        if not self._closed:
            self._apply_btn.set_sensitive(True)
            self._apply_btn.set_label("Apply")
            self._cancel_btn.set_sensitive(True)
            self._refresh_library_usage()

        if saved is not None and self._on_applied is not None:
            try:
                self._on_applied(saved, info_msg)
            except Exception as exc:  # noqa: BLE001
                _log_setting_error(f"on_applied callback error: {exc!r}")

        if err_msg:
            if not self._closed:
                self._show_error(err_msg)
            else:
                _log_setting_error(err_msg)
            return
        if not self._closed:
            self.close()

    def _on_close_request(self, *_args: Any) -> bool:
        self._closed = True
        if self._windows_timer_id:
            try:
                GLib.source_remove(self._windows_timer_id)
            except Exception:  # noqa: BLE001
                pass
            self._windows_timer_id = 0
        return False

