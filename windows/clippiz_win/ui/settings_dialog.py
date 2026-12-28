"""Tabbed settings dialog for the Windows Clippiz app."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, config, library, paths, profiles, winutil
from ..hotkey import normalize_hotkey
from . import theme
from .profile_dialog import ProfileDialog

SOUND_LABELS = [
    ("Chime", "chime"),
    ("Pop", "pop"),
    ("Success", "success"),
    ("Custom audio file", "custom"),
    ("Off", "off"),
]

ENGINE_LABELS = [
    ("Built-in capture (FFmpeg - no OBS needed)", "builtin"),
    ("OBS Studio (legacy)", "obs"),
]


class SettingsDialog(QDialog):
    def __init__(self, cfg: dict, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"{theme.active_app_name()} Settings")
        self.setMinimumSize(680, 560)
        self.resize(760, 660)
        self._base_cfg = deepcopy(cfg)
        self._result = deepcopy(cfg)
        self._app_profiles = config.normalize_app_profiles(
            cfg.get("app_profiles")
        )

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(11)
        eyebrow = QLabel("PREFERENCES", self)
        eyebrow.setObjectName("eyebrow")
        layout.addWidget(eyebrow)
        self._heading = QLabel(f"{theme.active_app_name()} Settings", self)
        self._heading.setObjectName("libraryTitle")
        layout.addWidget(self._heading)
        intro = QLabel(
            "Built-in capture records your desktop with FFmpeg and keeps a "
            "rolling replay buffer - no OBS required. Choose the legacy OBS "
            "backend only if you want OBS scenes, sources, or filters.",
            self,
        )
        intro.setObjectName("dialogIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        self._tabs = QTabWidget(self)
        self._tabs.setDocumentMode(True)
        layout.addWidget(self._tabs, 1)

        # ------------------------------------------------------- Capture
        capture_tab = QWidget(self)
        capture_form = QFormLayout(capture_tab)
        capture_form.setContentsMargins(16, 14, 16, 14)
        capture_form.setHorizontalSpacing(16)
        capture_form.setVerticalSpacing(9)
        capture_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        capture_form.addRow(self._section_label("Capture engine & source", capture_tab))

        self._engine = QComboBox(capture_tab)
        for label, value in ENGINE_LABELS:
            self._engine.addItem(label, value)
        current_engine = str(cfg.get("capture_engine") or "builtin")
        engine_index = self._engine.findData(current_engine)
        self._engine.setCurrentIndex(engine_index if engine_index >= 0 else 0)
        capture_form.addRow("Capture engine:", self._engine)

        self._capture_mode = QComboBox(capture_tab)
        self._capture_mode.addItem("Full desktop", "fullscreen")
        self._capture_mode.addItem("Specific window", "window")
        current_mode = str(cfg.get("capture_mode") or "fullscreen")
        mode_index = self._capture_mode.findData(current_mode)
        self._capture_mode.setCurrentIndex(mode_index if mode_index >= 0 else 0)
        self._capture_mode.currentIndexChanged.connect(
            self._sync_capture_source_controls
        )
        capture_form.addRow("Capture source:", self._capture_mode)

        self._saved_window_id = int(cfg.get("capture_window_id") or 0)
        self._saved_window_title = str(cfg.get("capture_window_title") or "")
        self._window_choices: list = [None]
        self._missing_window_titles: set[str] = set()
        self._window_combo = QComboBox(capture_tab)
        self._window_combo.setMinimumWidth(340)
        capture_form.addRow("Window:", self._window_combo)
        self._refresh_windows_btn = QPushButton(
            "Refresh windows", capture_tab
        )
        self._refresh_windows_btn.clicked.connect(self._refresh_windows)
        capture_form.addRow("", self._refresh_windows_btn)
        self._window_status_label = QLabel("", capture_tab)
        self._window_status_label.setWordWrap(True)
        capture_form.addRow("", self._window_status_label)
        self._refresh_windows()

        capture_form.addRow(self._section_label("Replay buffer & quality", capture_tab))
        self._buffer_seconds = QSpinBox(capture_tab)
        self._buffer_seconds.setRange(5, 600)
        self._buffer_seconds.setSuffix(" s")
        self._buffer_seconds.setValue(int(cfg.get("buffer_seconds") or 60))
        self._buffer_seconds.setToolTip(
            "How many seconds of gameplay Save Clip keeps in the replay buffer."
        )
        capture_form.addRow("Replay buffer length:", self._buffer_seconds)

        self._capture_fps = QSpinBox(capture_tab)
        self._capture_fps.setRange(15, 120)
        self._capture_fps.setSuffix(" fps")
        self._capture_fps.setValue(int(cfg.get("capture_fps") or 60))
        capture_form.addRow("Capture frame rate:", self._capture_fps)

        self._capture_bitrate = QSpinBox(capture_tab)
        self._capture_bitrate.setRange(1000, 100000)
        self._capture_bitrate.setSingleStep(500)
        self._capture_bitrate.setSuffix(" kbps")
        self._capture_bitrate.setValue(
            int(cfg.get("capture_bitrate_kbps") or 12000)
        )
        capture_form.addRow("Video bitrate:", self._capture_bitrate)

        self._audio_device = QComboBox(capture_tab)
        self._audio_device.setEditable(True)
        self._audio_device.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._audio_device.setEditText(
            str(cfg.get("capture_audio_device") or "")
        )
        self._audio_device.lineEdit().setPlaceholderText(
            "Optional: Speakers / Stereo Mix"
        )
        self._audio_device.setToolTip(
            "DirectShow audio device name for desktop/game audio. Use "
            "Detect audio devices below or type a name manually."
        )
        capture_form.addRow("Desktop audio device:", self._audio_device)

        self._mic_device = QComboBox(capture_tab)
        self._mic_device.setEditable(True)
        self._mic_device.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._mic_device.setEditText(str(cfg.get("capture_mic_device") or ""))
        self._mic_device.lineEdit().setPlaceholderText("Optional: Microphone")
        self._mic_device.setToolTip(
            "DirectShow microphone device name. Leave both audio fields empty "
            "for a video-only clip."
        )
        capture_form.addRow("Microphone device:", self._mic_device)

        capture_form.addRow(self._section_label("Audio", capture_tab))
        self._detect_audio_btn = QPushButton(
            "Detect audio devices", capture_tab
        )
        self._detect_audio_btn.clicked.connect(self._detect_audio_devices)
        capture_form.addRow("", self._detect_audio_btn)
        self._capture_source_note = QLabel(
            "Built-in capture records either the full desktop or one visible "
            "window by its exact title. Keep the selected window open while "
            "capturing; closing it stops capture with a clear error.",
            capture_tab,
        )
        self._capture_source_note.setObjectName("dialogHint")
        self._capture_source_note.setWordWrap(True)
        capture_form.addRow("", self._capture_source_note)
        self._tabs.addTab(self._scroll_tab(capture_tab), "Capture")

        # ---------------------------------------------------------- Apps
        apps_tab = QWidget(self)
        apps_layout = QVBoxLayout(apps_tab)
        apps_layout.setContentsMargins(16, 14, 16, 14)
        apps_layout.setSpacing(10)
        apps_layout.addWidget(self._section_label("Automatic categories & naming", apps_tab))
        self._auto_categorize = QCheckBox(
            "Automatically create categories for games/apps when clips are saved",
            apps_tab,
        )
        self._auto_categorize.setChecked(
            bool(cfg.get("auto_categorize", True))
        )
        apps_layout.addWidget(self._auto_categorize)

        template_row = QFormLayout()
        template_row.setHorizontalSpacing(16)
        template_row.setVerticalSpacing(8)
        self._clip_name_template = QLineEdit(
            str(cfg.get("clip_name_template") or ""), apps_tab
        )
        self._clip_name_template.setMaxLength(400)
        self._clip_name_template.setPlaceholderText(
            "e.g. {app} {date} {time} or {profile} - {title}"
        )
        self._clip_name_template.textChanged.connect(
            self._validate_template_field
        )
        template_row.addRow("Clip filename template:", self._clip_name_template)
        apps_layout.addLayout(template_row)
        self._template_status_label = QLabel(
            "Placeholders: {app}, {title}, {date}, {time}, {profile}. "
            "Leave empty to keep the default saved filename.",
            apps_tab,
        )
        self._template_status_label.setObjectName("dialogHint")
        self._template_status_label.setWordWrap(True)
        apps_layout.addWidget(self._template_status_label)

        apps_layout.addWidget(self._section_label("Per-app profiles", apps_tab))
        self._app_profiles_enabled = QCheckBox(
            "Enable per-app profiles", apps_tab
        )
        self._app_profiles_enabled.setChecked(
            bool(cfg.get("app_profiles_enabled", True))
        )
        self._app_profiles_enabled.toggled.connect(
            self._sync_profile_controls
        )
        apps_layout.addWidget(self._app_profiles_enabled)

        self._profile_list = QListWidget(apps_tab)
        self._profile_list.setMinimumHeight(110)
        self._profile_list.itemSelectionChanged.connect(
            self._sync_profile_controls
        )
        apps_layout.addWidget(self._profile_list)
        profile_buttons = QHBoxLayout()
        self._add_profile_btn = QPushButton("Add…", apps_tab)
        self._add_profile_btn.clicked.connect(self._add_profile)
        profile_buttons.addWidget(self._add_profile_btn)
        self._edit_profile_btn = QPushButton("Edit…", apps_tab)
        self._edit_profile_btn.clicked.connect(self._edit_profile)
        profile_buttons.addWidget(self._edit_profile_btn)
        self._delete_profile_btn = QPushButton("Delete", apps_tab)
        self._delete_profile_btn.clicked.connect(self._delete_profile)
        profile_buttons.addWidget(self._delete_profile_btn)
        profile_buttons.addStretch(1)
        apps_layout.addLayout(profile_buttons)

        apps_note = QLabel(
            "When enabled, saved clips are sorted into folders named for the "
            "foreground game/app and can be styled from the gallery. Matching "
            "profiles can override category/filename context and built-in "
            "capture settings (buffer/FPS/bitrate/audio); profiles that only "
            "set name/category never restart capture. Legacy OBS capture "
            "settings are not auto-restarted.",
            apps_tab,
        )
        apps_note.setObjectName("dialogHint")
        apps_note.setWordWrap(True)
        apps_layout.addWidget(apps_note)
        apps_layout.addStretch(1)
        self._tabs.addTab(self._scroll_tab(apps_tab), "Apps")

        # -------------------------------------------------------- Sounds
        sounds_tab = QWidget(self)
        sounds_form = QFormLayout(sounds_tab)
        sounds_form.setContentsMargins(16, 14, 16, 14)
        sounds_form.setHorizontalSpacing(16)
        sounds_form.setVerticalSpacing(9)
        sounds_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._sound = QComboBox(sounds_tab)
        for label, value in SOUND_LABELS:
            self._sound.addItem(label, value)
        current_sound = str(cfg.get("save_sound") or "chime")
        index = self._sound.findData(current_sound)
        self._sound.setCurrentIndex(index if index >= 0 else 0)
        self._sound.currentIndexChanged.connect(self._sync_sound_controls)
        sounds_form.addRow("Clip saved sound:", self._sound)

        self._sound_file = QLineEdit(str(cfg.get("save_sound_file") or ""), sounds_tab)
        sounds_form.addRow(
            "Custom sound file:",
            self._path_row(self._sound_file, self._browse_sound),
        )
        self._tabs.addTab(self._scroll_tab(sounds_tab), "Sounds")

        # -------------------------------------------------------- Player
        player_tab = QWidget(self)
        player_layout = QVBoxLayout(player_tab)
        player_layout.setContentsMargins(16, 14, 16, 14)
        player_layout.setSpacing(10)
        self._player_hotkeys_enabled = QCheckBox(
            "Enable player keyboard shortcuts", player_tab
        )
        self._player_hotkeys_enabled.setChecked(
            bool(cfg.get("player_hotkeys_enabled", True))
        )
        player_layout.addWidget(self._player_hotkeys_enabled)
        player_form = QFormLayout()
        player_form.setHorizontalSpacing(16)
        player_form.setVerticalSpacing(8)
        player_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self._player_hotkey_combos: dict[str, QComboBox] = {}
        for action, action_label in config.PLAYER_HOTKEY_ACTIONS:
            combo = QComboBox(player_tab)
            for key_name in config.PLAYER_HOTKEY_CHOICES:
                combo.addItem(
                    "Disabled" if key_name == "None" else key_name, key_name
                )
            raw = cfg.get(
                f"player_hotkey_{action}",
                config.PLAYER_HOTKEY_DEFAULTS[action],
            )
            try:
                current_key = config.validate_player_hotkey(raw)
            except ValueError:
                current_key = config.PLAYER_HOTKEY_DEFAULTS[action]
            combo_index = combo.findData(current_key)
            combo.setCurrentIndex(combo_index if combo_index >= 0 else 0)
            player_form.addRow(f"{action_label}:", combo)
            self._player_hotkey_combos[action] = combo
        player_layout.addLayout(player_form)
        player_note = QLabel(
            "Keys apply while the built-in player window is focused. "
            "Duplicates are rejected when saving settings; choose Disabled to "
            "turn an action off.",
            player_tab,
        )
        player_note.setObjectName("dialogHint")
        player_note.setWordWrap(True)
        player_layout.addWidget(player_note)
        player_layout.addStretch(1)
        self._player_hotkeys_enabled.toggled.connect(
            self._sync_player_controls
        )
        self._tabs.addTab(self._scroll_tab(player_tab), "Player")

        # ------------------------------------------------------- Storage
        storage_tab = QWidget(self)
        storage_form = QFormLayout(storage_tab)
        storage_form.setContentsMargins(16, 14, 16, 14)
        storage_form.setHorizontalSpacing(16)
        storage_form.setVerticalSpacing(9)
        storage_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        storage_form.addRow(self._section_label("Storage location & retention", storage_tab))
        self._clips_dir = QLineEdit(str(cfg.get("clips_dir") or ""), storage_tab)
        self._clips_dir.setPlaceholderText("Default: Videos\\Clippiz")
        storage_form.addRow(
            "Clips folder:",
            self._path_row(self._clips_dir, self._browse_clips),
        )

        self._retention_days = QSpinBox(storage_tab)
        self._retention_days.setRange(0, 3650)
        self._retention_days.setSuffix(" days")
        self._retention_days.setSpecialValueText("Forever")
        self._retention_days.setValue(int(cfg.get("retention_days") or 0))
        self._retention_days.setToolTip(
            "Delete saved clips older than this many days (0 = keep forever)."
        )
        storage_form.addRow("Keep clips for:", self._retention_days)

        self._max_clips = QSpinBox(storage_tab)
        self._max_clips.setRange(0, 100000)
        self._max_clips.setSpecialValueText("Unlimited")
        self._max_clips.setValue(int(cfg.get("max_clips") or 0))
        self._max_clips.setToolTip(
            "Keep at most this many clips, deleting the oldest first "
            "(0 = unlimited)."
        )
        storage_form.addRow("Maximum clips:", self._max_clips)

        self._min_free_space = QSpinBox(storage_tab)
        self._min_free_space.setRange(0, 100000)
        self._min_free_space.setSuffix(" GB")
        self._min_free_space.setSpecialValueText("Off")
        self._min_free_space.setValue(int(cfg.get("min_free_space_gb") or 0))
        self._min_free_space.setToolTip(
            "Show a low-disk warning in the gallery below this free space "
            "(0 = no warning)."
        )
        storage_form.addRow("Low-disk warning below:", self._min_free_space)
        self._tabs.addTab(self._scroll_tab(storage_tab), "Storage")

        # ------------------------------------------------ Hotkey / About
        hotkey_tab = QWidget(self)
        hotkey_form = QFormLayout(hotkey_tab)
        hotkey_form.setContentsMargins(16, 14, 16, 14)
        hotkey_form.setHorizontalSpacing(16)
        hotkey_form.setVerticalSpacing(9)
        hotkey_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        hotkey_form.addRow(self._section_label("Global hotkey & startup", hotkey_tab))
        self._hotkey = QLineEdit(
            str(cfg.get("hotkey") or "Ctrl+Shift+S"), hotkey_tab
        )
        self._hotkey.setPlaceholderText("Ctrl+Shift+S")
        hotkey_form.addRow("Save Clip hotkey:", self._hotkey)
        self._start_with_windows = QCheckBox(
            "Start Clippiz minimized when Windows starts", hotkey_tab
        )
        self._start_with_windows.setChecked(
            bool(cfg.get("start_with_windows", False))
        )
        hotkey_form.addRow("", self._start_with_windows)
        self._about_label = QLabel(
            f"{theme.active_app_name()} {__version__} — built-in FFmpeg capture, "
            "no OBS required. OBS Studio is available as an optional legacy "
            "backend.",
            hotkey_tab,
        )
        self._about_label.setWordWrap(True)
        hotkey_form.addRow("About:", self._about_label)

        theme_row = QWidget(hotkey_tab)
        theme_row_layout = QHBoxLayout(theme_row)
        theme_row_layout.setContentsMargins(0, 0, 0, 0)
        theme_row_layout.setSpacing(8)
        self._theme_status_label = QLabel(
            f"Theme: {theme.active_theme().get('name') or 'Default'}",
            theme_row,
        )
        self._theme_status_label.setObjectName("dialogHint")
        self._theme_status_label.setToolTip(str(paths.theme_dir()))
        theme_row_layout.addWidget(self._theme_status_label, 1)
        self._open_theme_btn = QPushButton("Open folder", theme_row)
        self._open_theme_btn.setObjectName("compactButton")
        self._open_theme_btn.setToolTip(str(paths.theme_dir()))
        self._open_theme_btn.clicked.connect(self._open_theme_folder)
        theme_row_layout.addWidget(self._open_theme_btn)
        self._reload_theme_btn = QPushButton("Reload theme", theme_row)
        self._reload_theme_btn.setObjectName("compactButton")
        self._reload_theme_btn.setToolTip(
            "Re-read theme.json and apply colors/icon/app name live"
        )
        self._reload_theme_btn.clicked.connect(self._reload_theme)
        theme_row_layout.addWidget(self._reload_theme_btn)
        hotkey_form.addRow("App theme folder:", theme_row)
        self._theme_feedback_label = QLabel("", hotkey_tab)
        self._theme_feedback_label.setObjectName("dialogHint")
        self._theme_feedback_label.setWordWrap(True)
        self._theme_feedback_label.setVisible(False)
        hotkey_form.addRow("", self._theme_feedback_label)
        self._tabs.addTab(self._scroll_tab(hotkey_tab), "Hotkey & Startup")

        # ----------------------------------------------------------- OBS
        obs_tab = QWidget(self)
        obs_form = QFormLayout(obs_tab)
        obs_form.setContentsMargins(16, 14, 16, 14)
        obs_form.setHorizontalSpacing(16)
        obs_form.setVerticalSpacing(9)
        obs_form.setLabelAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        obs_form.addRow(self._section_label("Legacy OBS WebSocket", obs_tab))
        self._host = QLineEdit(
            str(cfg.get("obs_host") or "127.0.0.1"), obs_tab
        )
        obs_form.addRow("OBS host:", self._host)

        self._port = QSpinBox(obs_tab)
        self._port.setRange(1, 65535)
        self._port.setValue(int(cfg.get("obs_port") or 4455))
        obs_form.addRow("OBS WebSocket port:", self._port)

        self._password = QLineEdit(str(cfg.get("obs_password") or ""), obs_tab)
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        obs_form.addRow("OBS WebSocket password:", self._password)

        self._auto_launch = QCheckBox(
            "Start OBS automatically when needed", obs_tab
        )
        self._auto_launch.setChecked(bool(cfg.get("auto_launch_obs", True)))
        obs_form.addRow("", self._auto_launch)

        self._obs_path = QLineEdit(str(cfg.get("obs_path") or ""), obs_tab)
        self._obs_path_row = self._path_row(
            self._obs_path, self._browse_obs, parent=obs_tab
        )
        obs_form.addRow("OBS executable (optional):", self._obs_path_row)
        obs_note = QLabel(
            "Legacy backend only: enable OBS WebSocket + Replay Buffer in OBS, "
            "then choose OBS Studio (legacy) on the Capture tab.",
            obs_tab,
        )
        obs_note.setObjectName("dialogHint")
        obs_note.setWordWrap(True)
        obs_form.addRow("", obs_note)
        self._tabs.addTab(self._scroll_tab(obs_tab), "OBS (Legacy)")

        self._native_widgets = [
            self._capture_mode,
            self._window_combo,
            self._refresh_windows_btn,
            self._buffer_seconds,
            self._capture_fps,
            self._capture_bitrate,
            self._audio_device,
            self._mic_device,
            self._detect_audio_btn,
        ]
        self._obs_widgets = [
            self._host,
            self._port,
            self._password,
            self._auto_launch,
            self._obs_path_row,
        ]
        self._engine.currentIndexChanged.connect(self._sync_engine_controls)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText("Save settings")
            ok_button.setObjectName("primary")
            theme.repolish(ok_button)
        cancel_button = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if cancel_button is not None:
            cancel_button.setText("Cancel")
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._refresh_profile_list()
        self._validate_template_field()
        self._sync_sound_controls()
        self._sync_engine_controls()
        self._sync_player_controls()
        self._sync_profile_controls()

    def _scroll_tab(self, page: QWidget) -> QScrollArea:
        scroll = QScrollArea(self)
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setWidget(page)
        scroll.viewport().setStyleSheet("background: transparent;")
        return scroll

    @staticmethod
    def _section_label(text: str, parent: QWidget) -> QLabel:
        label = QLabel(text.upper(), parent)
        label.setObjectName("sectionTitle")
        return label

    def _path_row(
        self, line_edit: QLineEdit, browse, *, parent=None
    ) -> QWidget:
        container = QWidget(parent if parent is not None else self)
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(line_edit, 1)
        button = QPushButton("Browse…", container)
        button.clicked.connect(browse)
        row.addWidget(button)
        return container

    def _browse_obs(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "Select OBS executable",
            "",
            "OBS executable (obs64.exe);;Executables (*.exe);;All files (*)",
        )
        if path:
            self._obs_path.setText(path)

    def _detect_audio_devices(self) -> None:
        ffmpeg = winutil.find_ffmpeg_executable()
        if ffmpeg is None:
            QMessageBox.warning(
                self,
                "Clippiz",
                "FFmpeg was not found. Use the standalone Clippiz.exe or "
                "install FFmpeg, then try again.",
            )
            return
        devices = winutil.list_dshow_audio_devices(ffmpeg)
        if not devices:
            QMessageBox.information(
                self,
                "Clippiz",
                "No DirectShow audio devices were found. You can still type "
                "a device name manually.",
            )
            return
        for combo in (self._audio_device, self._mic_device):
            current = combo.currentText()
            existing = {combo.itemText(index) for index in range(combo.count())}
            for name in devices:
                if name not in existing:
                    combo.addItem(name)
            combo.setEditText(current)
        QMessageBox.information(
            self,
            "Clippiz",
            "Found audio devices:\n"
            + "\n".join(devices)
            + "\n\nPick one for desktop audio and/or microphone.",
        )

    def _browse_clips(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Select clips folder", self._clips_dir.text()
        )
        if path:
            self._clips_dir.setText(path)

    def _browse_sound(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "Select a sound file",
            "",
            "Audio files (*.wav *.mp3 *.ogg *.flac *.m4a *.aac *.opus);;All files (*)",
        )
        if path:
            self._sound_file.setText(path)

    def _sync_sound_controls(self) -> None:
        self._sound_file.setEnabled(self._sound.currentData() == "custom")

    def _sync_player_controls(self) -> None:
        enabled = self._player_hotkeys_enabled.isChecked()
        for combo in self._player_hotkey_combos.values():
            combo.setEnabled(enabled)

    def _sync_profile_controls(self) -> None:
        enabled = self._app_profiles_enabled.isChecked()
        self._profile_list.setEnabled(enabled)
        self._add_profile_btn.setEnabled(enabled)
        has_selection = (
            enabled and self._profile_list.currentRow() >= 0
        )
        self._edit_profile_btn.setEnabled(has_selection)
        self._delete_profile_btn.setEnabled(has_selection)

    def _refresh_profile_list(self, select_row: int = -1) -> None:
        self._profile_list.blockSignals(True)
        self._profile_list.clear()
        for profile in self._app_profiles:
            name = str(profile.get("name") or "Profile")
            summary = profiles.profile_summary(profile)
            self._profile_list.addItem(f"{name} — {summary}")
        self._profile_list.blockSignals(False)
        if 0 <= select_row < self._profile_list.count():
            self._profile_list.setCurrentRow(select_row)
        self._sync_profile_controls()

    def _validate_template_field(self, *_args) -> bool:
        try:
            config.validate_clip_name_template(
                self._clip_name_template.text()
            )
        except ValueError as exc:
            self._template_status_label.setStyleSheet("color: #fb7185; font-weight: 600;")
            self._template_status_label.setText(str(exc))
            return False
        self._template_status_label.setStyleSheet("color: #8da3bf;")
        self._template_status_label.setText(
            "Placeholders: {app}, {title}, {date}, {time}, {profile}. "
            "Leave empty to keep the default saved filename."
        )
        return True

    def _add_profile(self) -> None:
        if len(self._app_profiles) >= config.APP_PROFILE_MAX_COUNT:
            QMessageBox.warning(
                self,
                "Clippiz",
                f"Maximum {config.APP_PROFILE_MAX_COUNT} profiles.",
            )
            return
        categories = library.list_categories(
            config.resolved_clips_dir(self._current_config())
        )
        dialog = ProfileDialog(None, categories, self)
        if dialog.exec() != ProfileDialog.DialogCode.Accepted:
            return
        result = dialog.result_profile()
        if result is None:
            return
        self._app_profiles.append(result)
        self._refresh_profile_list(select_row=len(self._app_profiles) - 1)

    def _edit_profile(self) -> None:
        row = self._profile_list.currentRow()
        if row < 0 or row >= len(self._app_profiles):
            return
        categories = library.list_categories(
            config.resolved_clips_dir(self._current_config())
        )
        dialog = ProfileDialog(self._app_profiles[row], categories, self)
        if dialog.exec() != ProfileDialog.DialogCode.Accepted:
            return
        result = dialog.result_profile()
        if result is None:
            return
        self._app_profiles[row] = result
        self._refresh_profile_list(select_row=row)

    def _delete_profile(self) -> None:
        row = self._profile_list.currentRow()
        if row < 0 or row >= len(self._app_profiles):
            return
        self._app_profiles.pop(row)
        new_row = min(row, len(self._app_profiles) - 1)
        self._refresh_profile_list(select_row=new_row)

    def _current_config(self) -> dict:
        raw = dict(self._base_cfg)
        raw["clips_dir"] = self._clips_dir.text()
        return config.normalize_config(raw)

    def _sync_engine_controls(self) -> None:
        native = self._engine.currentData() == "builtin"
        for widget in self._native_widgets:
            widget.setEnabled(native)
        for widget in self._obs_widgets:
            widget.setEnabled(not native)
        self._sync_capture_source_controls()

    def _sync_capture_source_controls(self, *_args) -> None:
        native = self._engine.currentData() == "builtin"
        if not native:
            self._capture_source_note.setText(
                "Capture source selection is only used by the built-in FFmpeg "
                "backend. Legacy OBS captures its own configured scene and "
                "sources."
            )
        else:
            self._capture_source_note.setText(
                "Built-in capture records either the full desktop or one "
                "visible window by its exact title. Keep the selected window "
                "open while capturing; closing it stops capture with a clear "
                "error."
            )
        if hasattr(self, "_window_status_label"):
            self._update_window_status()

    def _selected_window_info(self):
        if not hasattr(self, "_window_combo") or self._window_combo.count() <= 0:
            return None
        data = self._window_combo.currentData()
        if not isinstance(data, int) or data < 0 or data >= len(
            self._window_choices
        ):
            return None
        return self._window_choices[data]

    def _update_window_status(self) -> None:
        if not hasattr(self, "_window_status_label"):
            return
        if self._engine.currentData() != "builtin":
            self._window_status_label.setText(
                "Specific-window selection is disabled for legacy OBS capture."
            )
            return
        selected = self._selected_window_info()
        if not self._window_choices or len(self._window_choices) <= 1:
            self._window_status_label.setText(
                "No visible windows found. Open the app/game, then click "
                "Refresh windows."
            )
            return
        if selected is not None and selected.title in self._missing_window_titles:
            self._window_status_label.setText(
                f"Selected window “{selected.title}” is not currently open. "
                "Open it again, click Refresh windows, or choose another "
                "window."
            )
            return
        count = len(self._window_choices) - 1
        self._window_status_label.setText(
            f"{count} visible window(s). Keep the selected window open while "
            "capturing; closing it stops capture with a clear error."
        )

    def _refresh_windows(self) -> None:
        current = self._selected_window_info()
        if current is not None:
            wanted_id = int(current.hwnd)
            wanted_title = str(current.title)
        else:
            wanted_id = int(self._saved_window_id or 0)
            wanted_title = str(self._saved_window_title or "")
        try:
            windows = winutil.list_windows()
        except Exception:
            windows = []
        choices: list = [None]
        missing: set[str] = set()
        missing_id = 0
        missing_title = ""
        if wanted_title:
            found = any(
                window.title == wanted_title for window in windows
            )
            if not found:
                fallback = winutil.WindowInfo(
                    wanted_id, wanted_title, "", 0
                )
                choices.append(fallback)
                missing.add(wanted_title)
                missing_id = wanted_id
                missing_title = wanted_title
        for window in windows:
            choices.append(window)
        self._window_choices = choices
        self._missing_window_titles = missing
        self._window_combo.blockSignals(True)
        self._window_combo.clear()
        self._window_combo.addItem("Select a window…", 0)
        for index, window in enumerate(choices):
            if window is None:
                continue
            suffix = " — not currently open" if window.title in missing else ""
            process = f" — {window.process_name}" if window.process_name else ""
            self._window_combo.addItem(
                f"{window.title}{process}{suffix}", index
            )
        selected_index = 0
        if wanted_title:
            for index, window in enumerate(choices):
                if window is None:
                    continue
                if window.title == wanted_title and wanted_id and int(
                    window.hwnd
                ) == wanted_id:
                    selected_index = index
                    break
            if selected_index == 0:
                for index, window in enumerate(choices):
                    if (
                        window is not None
                        and window.title == wanted_title
                    ):
                        selected_index = index
                        break
        self._window_combo.setCurrentIndex(
            max(0, self._window_combo.findData(selected_index))
        )
        self._window_combo.blockSignals(False)
        self._update_window_status()
        if missing and missing_title:
            # Keep the missing saved choice selected so _on_accept can report it.
            missing_index = next(
                (
                    i
                    for i, window in enumerate(choices)
                    if window is not None and window.title == missing_title
                ),
                0,
            )
            position = self._window_combo.findData(missing_index)
            if position >= 0:
                self._window_combo.setCurrentIndex(position)

    def _open_theme_folder(self) -> None:
        try:
            theme.ensure_theme_folder()
            target = paths.theme_dir()
            target.mkdir(parents=True, exist_ok=True)
            winutil.open_path(target)
            self._theme_feedback_label.setText(f"Theme folder: {target}")
            self._theme_feedback_label.setVisible(True)
        except OSError as exc:
            QMessageBox.warning(
                self,
                theme.active_app_name(),
                f"Could not open the theme folder: {exc}",
            )

    def _reload_theme(self) -> None:
        palette = theme.reload_theme()
        app_name = str(palette.get("app_name") or "Clippiz")
        theme_name = str(palette.get("name") or "Default")
        self.setWindowTitle(f"{app_name} Settings")
        if hasattr(self, "_heading"):
            self._heading.setText(f"{app_name} Settings")
        if hasattr(self, "_about_label"):
            self._about_label.setText(
                f"{app_name} {__version__} — built-in FFmpeg capture, no OBS "
                "required. OBS Studio is available as an optional legacy backend."
            )
        self.setWindowIcon(theme.app_icon())
        if hasattr(self, "_theme_status_label"):
            self._theme_status_label.setText(f"Theme: {theme_name}")
            self._theme_status_label.setToolTip(str(paths.theme_dir()))
        if hasattr(self, "_theme_feedback_label"):
            self._theme_feedback_label.setText(f"Theme reloaded: {theme_name}")
            self._theme_feedback_label.setVisible(True)
        parent = self.parent()
        if parent is not None and hasattr(parent, "refresh_theme_branding"):
            try:
                parent.refresh_theme_branding()
            except Exception:
                pass
        if parent is not None and hasattr(parent, "statusBar"):
            try:
                parent.statusBar().showMessage(
                    f"Theme reloaded: {theme_name}", 4000
                )
            except Exception:
                pass
        theme.repolish(self)
        self.update()

    def _on_accept(self) -> None:
        sound = str(self._sound.currentData() or "chime")
        if sound == "custom" and not self._sound_file.text().strip():
            QMessageBox.warning(
                self,
                "Clippiz",
                "Choose a custom sound file or select another sound.",
            )
            return
        try:
            hotkey = normalize_hotkey(self._hotkey.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Clippiz", f"Invalid hotkey: {exc}")
            return
        try:
            clip_name_template = config.validate_clip_name_template(
                self._clip_name_template.text()
            )
        except ValueError as exc:
            QMessageBox.warning(self, "Clippiz", str(exc))
            self._validate_template_field()
            return
        capture_mode = str(self._capture_mode.currentData() or "fullscreen")
        selected_window = self._selected_window_info()
        if (
            self._engine.currentData() == "builtin"
            and capture_mode == "window"
        ):
            if selected_window is None:
                QMessageBox.warning(
                    self,
                    "Clippiz",
                    "Select a window for Specific window capture, or switch "
                    "Capture source to Full desktop.",
                )
                return
            if selected_window.title in self._missing_window_titles:
                QMessageBox.warning(
                    self,
                    "Clippiz",
                    f"Selected capture window “{selected_window.title}” is not "
                    "currently open. Open it, click Refresh windows, or choose "
                    "another window.",
                )
                return
        capture_window_id = int(
            self._base_cfg.get("capture_window_id") or 0
        )
        capture_window_title = str(
            self._base_cfg.get("capture_window_title") or ""
        )
        if selected_window is not None:
            capture_window_id = int(selected_window.hwnd)
            capture_window_title = str(selected_window.title)
        player_hotkeys: dict[str, str] = {}
        used_player_keys: dict[str, str] = {}
        for action, action_label in config.PLAYER_HOTKEY_ACTIONS:
            combo = self._player_hotkey_combos[action]
            key_data = combo.currentData()
            try:
                key_name = config.validate_player_hotkey(key_data)
            except ValueError:
                key_name = "None"
            if key_name != "None":
                if key_name in used_player_keys:
                    QMessageBox.warning(
                        self,
                        "Clippiz",
                        f"Player shortcut '{key_name}' is assigned to both "
                        f"'{used_player_keys[key_name]}' and '{action_label}'. "
                        "Choose a different key or Disabled for one of them.",
                    )
                    return
                used_player_keys[key_name] = action_label
            player_hotkeys[f"player_hotkey_{action}"] = key_name
        raw = dict(self._base_cfg)
        raw.update(
            {
                "capture_engine": self._engine.currentData(),
                "buffer_seconds": self._buffer_seconds.value(),
                "capture_fps": self._capture_fps.value(),
                "capture_bitrate_kbps": self._capture_bitrate.value(),
                "capture_audio_device": self._audio_device.currentText(),
                "capture_mic_device": self._mic_device.currentText(),
                "capture_mode": capture_mode,
                "capture_window_id": capture_window_id,
                "capture_window_title": capture_window_title,
                "obs_host": self._host.text(),
                "obs_port": self._port.value(),
                "obs_password": self._password.text(),
                "auto_launch_obs": self._auto_launch.isChecked(),
                "obs_path": self._obs_path.text(),
                "clips_dir": self._clips_dir.text(),
                "retention_days": self._retention_days.value(),
                "max_clips": self._max_clips.value(),
                "min_free_space_gb": self._min_free_space.value(),
                "hotkey": hotkey,
                "auto_categorize": self._auto_categorize.isChecked(),
                "clip_name_template": clip_name_template,
                "app_profiles_enabled": self._app_profiles_enabled.isChecked(),
                "app_profiles": deepcopy(self._app_profiles),
                "start_with_windows": self._start_with_windows.isChecked(),
                "save_sound": sound,
                "save_sound_file": self._sound_file.text(),
                "player_hotkeys_enabled": self._player_hotkeys_enabled.isChecked(),
                **player_hotkeys,
            }
        )
        self._result = config.normalize_config(raw)
        self.accept()

    def result_config(self) -> dict:
        return deepcopy(self._result)
