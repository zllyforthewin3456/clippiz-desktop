"""Tabbed Linux-style settings window for the Windows Clippiz app."""
from __future__ import annotations

import os
import subprocess
import sys
from copy import deepcopy
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QRunnable, Qt, QThreadPool, QTimer, Signal, Slot
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QTabWidget,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from .. import __version__, config, library, maintenance, paths, player_state, profiles, sounds, trash, winutil
from ..hotkey import normalize_hotkey
from . import theme
from .message_dialogs import QMessageBox
from .profile_dialog import ProfileDialog

SOUND_LABELS = [
    ("Chime", "chime"),
    ("Pop", "pop"),
    ("Success", "success"),
    ("Custom MP3 / audio file", "custom"),
    ("Off", "off"),
]

ENGINE_LABELS = [
    ("Built-in capture (FFmpeg — no OBS needed)", "builtin"),
    ("OBS Studio (legacy)", "obs"),
]


def _library_usage_text(clips_dir: Path) -> str:
    try:
        usage = maintenance.library_usage(clips_dir)
    except Exception:
        return "Unavailable"
    total = library.format_size(int(usage.get("total_size") or 0))
    free = int(usage.get("free_bytes", -1))
    free_text = library.format_size(free) if free >= 0 else "unavailable"
    count = int(usage.get("clips") or 0)
    return f"{count} clip{'s' if count != 1 else ''} · {total} · {free_text} free"


def _trash_summary(clips_dir: Path) -> tuple[str, bool]:
    try:
        entries = trash.list_trash(clips_dir)
    except Exception:
        entries = []
    count = len(entries)
    if not count:
        return "Trash is empty", False
    size = sum(int(item.get("size") or 0) for item in entries)
    summary = f"{count} clip{'s' if count != 1 else ''} · {library.format_size(size)} · restorable"
    return summary, True


class _AudioDevicesSignals(QObject):
    finished = Signal(list)


class _AudioDevicesJob(QRunnable):
    def __init__(self, ffmpeg: Path) -> None:
        super().__init__()
        self.ffmpeg = ffmpeg
        self.signals = _AudioDevicesSignals()

    def run(self) -> None:
        try:
            devices = list(winutil.list_dshow_audio_devices(self.ffmpeg))
        except Exception:
            devices = []
        try:
            self.signals.finished.emit([str(item) for item in devices])
        except RuntimeError:
            pass


class _StorageCleanupSignals(QObject):
    finished = Signal(dict, str, str, str, bool)


class _StorageCleanupJob(QRunnable):
    def __init__(self, clips_dir: Path, **metadata_paths: Path | None) -> None:
        super().__init__()
        self.clips_dir = clips_dir
        self.metadata_paths = metadata_paths
        self.signals = _StorageCleanupSignals()

    def run(self) -> None:
        counts = {}
        error = ""
        try:
            counts = maintenance.safe_cleanup(
                self.clips_dir,
                **self.metadata_paths,
                share_dir=paths.cache_dir() / "share",
                thumbs_dir=paths.thumbs_dir(),
            )
        except Exception as exc:
            error = str(exc) or type(exc).__name__
        usage = _library_usage_text(self.clips_dir)
        trash_text, can_restore = _trash_summary(self.clips_dir)
        self.signals.finished.emit(counts, error, usage, trash_text, can_restore)


class SettingsDialog(QDialog):
    def __init__(self, cfg: dict, parent=None, initial_tab: str | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("settingsWindow")
        self.setWindowTitle(f"{theme.active_app_name()} Settings")
        self.setMinimumSize(760, 520)
        self.resize(1120, 760)
        self._base_cfg = deepcopy(cfg)
        self._result = deepcopy(cfg)
        self._app_profiles = config.normalize_app_profiles(cfg.get("app_profiles"))
        self._windows_timer: QTimer | None = None
        self._hotkey_dialog: QDialog | None = None
        self._profile_dialog: QDialog | None = None
        self._upgrades_dialog: QDialog | None = None
        self._applying = False
        self._storage_cleanup_job: _StorageCleanupJob | None = None
        self._audio_detect_job: _AudioDevicesJob | None = None
        self._window_choices: list = [None]
        self._missing_window_titles: set[str] = set()
        self._saved_window_id = int(cfg.get("capture_window_id") or 0)
        self._saved_window_title = str(cfg.get("capture_window_title") or "")
        self._positions_path = getattr(parent, "player_positions_path", None)
        self._category_meta_path = getattr(parent, "category_meta_path", None)
        self._favorites_path = getattr(parent, "favorites_path", None)
        self._page_layouts: list[QVBoxLayout] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        # Custom header bar matching the Linux settings window.
        header = QFrame(self)
        header.setObjectName("settingsHeader")
        header.setFixedHeight(56)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 8, 12, 8)
        hl.setSpacing(8)
        logo = QLabel(header)
        logo.setPixmap(theme.logo_pixmap(24))
        logo.setFixedSize(24, 24)
        hl.addWidget(logo)
        self._cancel_btn = QPushButton("Cancel", header)
        self._cancel_btn.setObjectName("flatButton")
        self._cancel_btn.clicked.connect(self.reject)
        hl.addWidget(self._cancel_btn)
        hl.addStretch(1)
        self._heading = QLabel("Settings", header)
        self._heading.setObjectName("appHeaderTitle")
        hl.addWidget(self._heading)
        hl.addStretch(1)
        self._apply_btn = QPushButton("Apply", header)
        self._apply_btn.setObjectName("primaryButton")
        self._apply_btn.clicked.connect(self._on_accept)
        hl.addWidget(self._apply_btn)
        layout.addWidget(header)

        self._error_container = QWidget(self)
        self._error_container.setObjectName("transparentPane")
        self._error_container.setVisible(False)
        error_wrap = QHBoxLayout(self._error_container)
        error_wrap.setContentsMargins(16, 8, 16, 0)
        self._error_banner = QLabel("", self._error_container)
        self._error_banner.setObjectName("storageWarning")
        self._error_banner.setWordWrap(True)
        self._error_banner.setVisible(False)
        error_wrap.addWidget(self._error_banner)
        layout.addWidget(self._error_container)

        self._tabs = QTabWidget(self)
        self._tabs.setDocumentMode(True)
        self._tabs.setUsesScrollButtons(False)
        self._tabs.setElideMode(Qt.TextElideMode.ElideNone)
        try:
            self._tabs.tabBar().setExpanding(True)
            self._tabs.tabBar().setDrawBase(False)
        except Exception:
            pass
        layout.addWidget(self._tabs, 1)

        self._build_capture_tab(cfg)
        self._build_apps_tab(cfg)
        self._build_encoding_tab(cfg)
        self._build_audio_tab(cfg)
        self._build_sounds_tab(cfg)
        self._build_hotkey_tab(cfg)
        self._build_player_tab(cfg)
        self._build_storage_tab(cfg)
        self._build_about_tab(cfg)
        for page_layout in self._page_layouts:
            page_layout.addStretch(1)

        self._refresh_profile_list()
        self._validate_template_field()
        self._validate_hotkey_field()
        self._sync_sound_controls()
        self._sync_player_controls()
        self._sync_profile_controls()
        self._sync_engine_controls()
        self._refresh_library_usage()
        self._refresh_trash_row()

        tab_map = {
            "capture": 0,
            "apps": 1,
            "encoding": 2,
            "audio": 3,
            "sounds": 4,
            "hotkey": 5,
            "player": 6,
            "storage": 7,
            "about": 8,
        }
        if initial_tab in tab_map:
            self._tabs.setCurrentIndex(tab_map[initial_tab])

    # -------------------------------------------------------- layout helpers
    def _paragraph_label(self, text: str, object_name: str, parent: QWidget) -> QLabel:
        label = QLabel(text, parent)
        label.setObjectName(object_name)
        label.setWordWrap(True)
        label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        return label

    def _make_page(self) -> tuple[QScrollArea, QVBoxLayout]:
        scroll = QScrollArea(self)
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget(scroll)
        inner.setObjectName("transparentPane")
        outer = QHBoxLayout(inner)
        outer.setContentsMargins(24, 24, 24, 24)
        outer.setSpacing(0)
        outer.addStretch(1)
        column = QWidget(inner)
        column.setObjectName("transparentPane")
        column.setMaximumWidth(580)
        column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        col = QVBoxLayout(column)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(22)
        outer.addWidget(column, 100)
        outer.addStretch(1)
        scroll.setWidget(inner)
        self._page_layouts.append(col)
        return scroll, col

    def _make_group(self, page_layout: QVBoxLayout, title: str, description: str = "") -> QVBoxLayout:
        group = QWidget(self)
        group.setObjectName("transparentPane")
        layout = QVBoxLayout(group)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)
        heading = QLabel(title.upper(), group)
        heading.setObjectName("groupHeading")
        layout.addWidget(heading)
        if description:
            desc = self._paragraph_label(description, "groupDescription", group)
            layout.addWidget(desc)
        rows = QVBoxLayout()
        rows.setContentsMargins(0, 4, 0, 0)
        rows.setSpacing(0)
        layout.addLayout(rows)
        page_layout.addWidget(group)
        return rows

    def _finish_group(self, rows: QVBoxLayout) -> None:
        for index in range(rows.count() - 1, -1, -1):
            widget = rows.itemAt(index).widget()
            if isinstance(widget, QFrame):
                theme.set_dynamic_property(widget, "last", "true")
                break

    def _add_row(
        self,
        rows: QVBoxLayout,
        title: str,
        subtitle: str,
        controls: list[QWidget] | QWidget | None = None,
    ) -> QFrame:
        row = QFrame(self)
        row.setObjectName("settingsRow")
        row.setProperty("last", "false")
        hl = QHBoxLayout(row)
        hl.setContentsMargins(8, 11, 8, 11)
        hl.setSpacing(12)
        left = QVBoxLayout()
        left.setContentsMargins(0, 0, 0, 0)
        left.setSpacing(2)
        title_label = QLabel(title, row)
        title_label.setObjectName("rowTitle")
        title_label.setWordWrap(True)
        left.addWidget(title_label)
        if subtitle:
            sub = self._paragraph_label(subtitle, "rowSubtitle", row)
            left.addWidget(sub)
        hl.addLayout(left, 1)
        if controls is not None:
            if isinstance(controls, QWidget):
                controls = [controls]
            control_box = QHBoxLayout()
            control_box.setContentsMargins(0, 0, 0, 0)
            control_box.setSpacing(6)
            for control in controls:
                control_box.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
            hl.addLayout(control_box)
        rows.addWidget(row)
        return row

    def _combo(self, items: list[tuple[str, str]], current: str, *, width: int = 190) -> QComboBox:
        combo = QComboBox(self)
        for label, value in items:
            combo.addItem(label, value)
        index = combo.findData(current)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.setFixedWidth(width)
        return combo

    def _spin(self, value: int, minimum: int, maximum: int, step: int = 1, suffix: str = "") -> QSpinBox:
        box = QSpinBox(self)
        box.setRange(minimum, maximum)
        box.setSingleStep(step)
        box.setValue(max(minimum, min(maximum, int(value))))
        if suffix:
            box.setSuffix(suffix)
        box.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.PlusMinus)
        box.setFixedWidth(160)
        return box

    def _switch(self, checked: bool) -> theme.ToggleSwitch:
        return theme.ToggleSwitch(self, checked=checked)

    # ------------------------------------------------------------ Capture
    def _build_capture_tab(self, cfg: dict) -> None:
        page, col = self._make_page()
        rows = self._make_group(
            col,
            "Recording",
            "Changing capture or encoding settings restarts the replay buffer. "
            "With built-in capture you may need to start it again after Apply.",
        )
        engine_label = str(cfg.get("capture_engine") or "builtin")
        self._engine = self._combo(ENGINE_LABELS, engine_label, width=230)
        self._engine.currentIndexChanged.connect(self._sync_engine_controls)
        self._engine_row = self._add_row(
            rows,
            "Capture engine",
            "Built-in FFmpeg capture is local and needs no OBS installation. "
            "OBS Studio remains available as an optional legacy backend.",
            self._engine,
        )
        mode = str(cfg.get("capture_mode") or "fullscreen")
        self._capture_mode = self._combo(
            [("Full Screen", "fullscreen"), ("Specific App / Game", "window")],
            mode,
        )
        self._capture_mode.currentIndexChanged.connect(self._sync_capture_source_controls)
        self._capture_mode_row = self._add_row(
            rows,
            "Recording source",
            "Record the full desktop or target one visible application window.",
            self._capture_mode,
        )
        self._window_combo = QComboBox(self)
        self._window_combo.setFixedWidth(230)
        self._window_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._window_status_label = self._paragraph_label("", "rowSubtitle", self)
        self._window_row = self._add_row(
            rows,
            "Application window",
            "Keep the selected window open while capturing; closing it stops capture.",
            self._window_combo,
        )
        self._refresh_windows_btn = QPushButton("Refresh", self)
        self._refresh_windows_btn.setFixedWidth(90)
        self._refresh_windows_btn.clicked.connect(self._refresh_windows)
        self._window_refresh_row = self._add_row(
            rows,
            "Running application windows",
            "Refresh the list of currently visible windows.",
            self._refresh_windows_btn,
        )
        self._window_status_row = self._add_row(
            rows, "Window status", "", None
        )
        # Put the status text under the control for the row above.
        _ = self._window_status_label
        self._window_status_row.layout().itemAt(0).layout().addWidget(self._window_status_label)
        self._buffer_seconds = self._spin(
            int(cfg.get("buffer_seconds") or 60), 2, 3600, 5, " s"
        )
        self._add_row(
            rows,
            "Replay buffer length",
            "Seconds kept in memory; Save Clip saves the last N seconds.",
            self._buffer_seconds,
        )
        self._capture_fps = self._spin(
            int(cfg.get("capture_fps") or 60), 15, 240, 1, " fps"
        )
        self._add_row(
            rows,
            "Frame rate (FPS)",
            "Frames per second; 30 or 60 is typical for gameplay clips.",
            self._capture_fps,
        )
        self._cursor_switch = self._switch(bool(cfg.get("record_cursor", True)))
        self._record_cursor_row = self._add_row(
            rows,
            "Record cursor",
            "Draw the mouse pointer in the captured video.",
            self._cursor_switch,
        )
        self._finish_group(rows)
        self._tabs.addTab(page, "Capture")
        self._refresh_windows()

    # -------------------------------------------------------------- Apps
    def _build_apps_tab(self, cfg: dict) -> None:
        page, col = self._make_page()
        rows = self._make_group(
            col,
            "Per-app intelligence",
            "Uses the foreground Windows application when a clip is saved. "
            "If the foreground app cannot be read, clips keep their normal "
            "location and filename.",
        )
        self._auto_categorize = self._switch(bool(cfg.get("auto_categorize", True)))
        self._add_row(
            rows,
            "Auto-categorize clips by app",
            "On by default: save clips into a category named after the foreground "
            "game/app, or the matching profile's Category override.",
            self._auto_categorize,
        )
        self._clip_name_template = QLineEdit(str(cfg.get("clip_name_template") or ""), self)
        self._clip_name_template.setMaxLength(400)
        self._clip_name_template.setPlaceholderText("e.g. {app} {date} {time}")
        self._clip_name_template.setFixedWidth(230)
        self._clip_name_template.textChanged.connect(self._validate_template_field)
        self._add_row(
            rows,
            "Clip filename template",
            "Placeholders: {app}, {title}, {date}, {time}, {profile}. "
            "Leave empty to keep the default saved filename.",
            self._clip_name_template,
        )
        self._template_status_label = self._paragraph_label("", "rowSubtitle", self)
        status_row = self._add_row(rows, "Template check", "", None)
        status_row.layout().itemAt(0).layout().addWidget(self._template_status_label)
        self._finish_group(rows)

        profile_rows = self._make_group(
            col,
            "App profiles",
            "Match by process basename (* wildcards allowed) and/or window title "
            "text. The first matching profile wins; capture overrides restart the "
            "built-in backend automatically.",
        )
        self._app_profiles_enabled = self._switch(bool(cfg.get("app_profiles_enabled", True)))
        self._app_profiles_enabled.toggled.connect(self._sync_profile_controls)
        self._add_row(
            profile_rows,
            "Enable per-app profiles",
            "Automatically apply the matching profile's FPS, buffer, bitrate, "
            "encoder and audio overrides.",
            self._app_profiles_enabled,
        )
        self._profile_list = QListWidget(self)
        self._profile_list.setObjectName("profileList")
        self._profile_list.setFixedHeight(84)
        self._profile_list.itemSelectionChanged.connect(self._sync_profile_controls)
        profile_list_row = self._add_row(profile_rows, "Profiles", "", None)
        profile_list_row.layout().itemAt(0).layout().addWidget(self._profile_list)
        self._add_profile_btn = QPushButton("Add…", self)
        self._add_profile_btn.clicked.connect(self._add_profile)
        self._edit_profile_btn = QPushButton("Edit…", self)
        self._edit_profile_btn.clicked.connect(self._edit_profile)
        self._duplicate_profile_btn = QPushButton("Duplicate", self)
        self._duplicate_profile_btn.clicked.connect(self._duplicate_profile)
        self._delete_profile_btn = QPushButton("Delete", self)
        self._delete_profile_btn.clicked.connect(self._delete_profile)
        for button in (
            self._add_profile_btn,
            self._edit_profile_btn,
            self._duplicate_profile_btn,
            self._delete_profile_btn,
        ):
            button.setMinimumWidth(76)
        self._add_row(
            profile_rows,
            "Manage profiles",
            "Create, edit, duplicate, or delete a per-app profile.",
            [
                self._add_profile_btn,
                self._edit_profile_btn,
                self._duplicate_profile_btn,
                self._delete_profile_btn,
            ],
        )
        self._finish_group(profile_rows)
        self._tabs.addTab(page, "Apps")

    # ---------------------------------------------------------- Encoding
    def _build_encoding_tab(self, cfg: dict) -> None:
        page, col = self._make_page()
        rows = self._make_group(
            col,
            "Encoding",
            "The built-in backend records with FFmpeg libx264. Rate control "
            "balances file size and visual quality; OBS legacy uses its own OBS "
            "encoder settings.",
        )
        self._encoder = self._combo(
            [("CPU — H.264 (FFmpeg libx264)", "cpu-h264")],
            str(cfg.get("capture_encoder") or "cpu-h264"),
        )
        self._encoder_row = self._add_row(
            rows,
            "Video encoder",
            "Hardware encoders are managed by OBS legacy on Windows; built-in "
            "capture uses H.264 for broad compatibility.",
            self._encoder,
        )
        self._quality = self._combo(
            [(config.CAPTURE_QUALITY_LABELS[q], q) for q in config.CAPTURE_QUALITY_CHOICES],
            str(cfg.get("capture_quality") or "high"),
        )
        self._quality_row = self._add_row(
            rows,
            "Quality (auto rate control)",
            "Used when rate control is Auto — constant quality.",
            self._quality,
        )
        self._rate_mode = self._combo(
            [("Auto — constant quality", "auto"), ("CBR — constant bitrate", "cbr")],
            str(cfg.get("capture_rate_mode") or "cbr"),
        )
        self._rate_mode.currentIndexChanged.connect(self._sync_rate_controls)
        self._rate_row = self._add_row(
            rows,
            "Rate control",
            "Auto adapts quality to the scene; CBR targets a fixed bitrate.",
            self._rate_mode,
        )
        self._capture_bitrate = self._spin(
            int(cfg.get("capture_bitrate_kbps") or 12000), 500, 200000, 500, " kbps"
        )
        self._bitrate_row = self._add_row(
            rows,
            "Bitrate (CBR)",
            "Kilobits per second; used when rate control is CBR.",
            self._capture_bitrate,
        )
        self._finish_group(rows)
        self._sync_rate_controls()
        self._tabs.addTab(page, "Encoding")

    # ------------------------------------------------------------- Audio
    def _build_audio_tab(self, cfg: dict) -> None:
        page, col = self._make_page()
        rows = self._make_group(
            col,
            "Audio",
            "Uses DirectShow audio devices on Windows. Enable desktop audio "
            "and/or microphone and choose the matching device.",
        )
        self._audio_output_switch = self._switch(
            bool(cfg.get("audio_output", bool(cfg.get("capture_audio_device"))))
        )
        self._audio_output_switch.toggled.connect(self._sync_audio_controls)
        self._add_row(
            rows,
            "Record desktop audio",
            "Game and system sound.",
            self._audio_output_switch,
        )
        self._audio_device = QComboBox(self)
        self._audio_device.setEditable(True)
        self._audio_device.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._audio_device.setFixedWidth(210)
        self._audio_device.setEditText(str(cfg.get("capture_audio_device") or ""))
        self._audio_device.lineEdit().setPlaceholderText("Optional: Speakers / Stereo Mix")
        self._add_row(
            rows,
            "Desktop audio device",
            "Select a detected device or type its exact DirectShow name.",
            self._audio_device,
        )
        self._audio_mic_switch = self._switch(
            bool(cfg.get("audio_mic", bool(cfg.get("capture_mic_device"))))
        )
        self._audio_mic_switch.toggled.connect(self._sync_audio_controls)
        self._add_row(
            rows,
            "Record microphone",
            "Voice chat input.",
            self._audio_mic_switch,
        )
        self._mic_device = QComboBox(self)
        self._mic_device.setEditable(True)
        self._mic_device.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._mic_device.setFixedWidth(210)
        self._mic_device.setEditText(str(cfg.get("capture_mic_device") or ""))
        self._mic_device.lineEdit().setPlaceholderText("Optional: Microphone")
        self._add_row(
            rows,
            "Microphone device",
            "Select a detected microphone or type its exact DirectShow name.",
            self._mic_device,
        )
        self._detect_audio_btn = QPushButton("Detect audio devices", self)
        self._detect_audio_btn.clicked.connect(self._detect_audio_devices)
        self._add_row(
            rows,
            "Audio device detection",
            "List available DirectShow playback and recording devices.",
            self._detect_audio_btn,
        )
        self._audio_status_label = self._paragraph_label("", "rowSubtitle", self)
        status_row = self._add_row(rows, "Detection status", "", None)
        status_row.layout().itemAt(0).layout().addWidget(self._audio_status_label)
        self._finish_group(rows)
        self._sync_audio_controls()
        self._tabs.addTab(page, "Audio")

    # ------------------------------------------------------------ Sounds
    def _build_sounds_tab(self, cfg: dict) -> None:
        page, col = self._make_page()
        rows = self._make_group(
            col,
            "Sounds",
            "Play a short sound after every successful clip save. Changes apply "
            "to the next clip save (app, tray, CLI or hotkey).",
        )
        self._sound = self._combo(SOUND_LABELS, str(cfg.get("save_sound") or "chime"))
        self._sound.currentIndexChanged.connect(self._sync_sound_controls)
        self._sound_row = self._add_row(
            rows, "Clip saved sound", "Played each time a clip is saved.", self._sound
        )
        self._sound_file = QLineEdit(str(cfg.get("save_sound_file") or ""), self)
        self._sound_file.setFixedWidth(220)
        self._sound_file.textChanged.connect(self._sync_sound_controls)
        self._choose_sound_btn = QPushButton("Choose…", self)
        self._choose_sound_btn.clicked.connect(self._browse_sound)
        self._clear_sound_btn = QPushButton("Clear", self)
        self._clear_sound_btn.clicked.connect(self._on_clear_custom_sound)
        self._custom_sound_row = self._add_row(
            rows,
            "Custom MP3 / audio file",
            "Used when Clip saved sound is Custom. The file stays in its original folder.",
            [self._sound_file, self._choose_sound_btn, self._clear_sound_btn],
        )
        self._sound_test_btn = QPushButton("Play", self)
        self._sound_test_btn.clicked.connect(self._on_test_sound)
        self._add_row(
            rows,
            "Test sound",
            "Preview the selected clip-saved sound.",
            self._sound_test_btn,
        )
        self._finish_group(rows)
        self._tabs.addTab(page, "Sounds")

    # ----------------------------------------------------------- Hotkey
    def _build_hotkey_tab(self, cfg: dict) -> None:
        page, col = self._make_page()
        rows = self._make_group(
            col,
            "Save clip shortcut",
            "This shortcut saves a clip while Clippiz is running. Click Record "
            "shortcut, press the keys you want, then click Apply in the top-right "
            "corner to activate it.",
        )
        self._hotkey = QLineEdit(str(cfg.get("hotkey") or "Ctrl+Shift+S"), self)
        self._hotkey.setFixedWidth(176)
        self._hotkey.setPlaceholderText("Ctrl+Shift+S")
        self._hotkey.textChanged.connect(self._validate_hotkey_field)
        self._hotkey_record_btn = QPushButton("Record shortcut…", self)
        self._hotkey_record_btn.setObjectName("primaryButton")
        self._hotkey_record_btn.setToolTip(
            "Click, then press the key combination you want to use for saving clips"
        )
        self._hotkey_record_btn.clicked.connect(self._open_hotkey_recorder)
        self._hotkey_row = self._add_row(
            rows,
            "Shortcut used to save a clip",
            "Click Record shortcut, press the key combination you want, then "
            "click Apply at the top right.",
            [self._hotkey, self._hotkey_record_btn],
        )
        self._hotkey_status_label = self._paragraph_label("", "rowSubtitle", self)
        status_row = self._add_row(rows, "Shortcut status", "", None)
        status_row.layout().itemAt(0).layout().addWidget(self._hotkey_status_label)
        self._finish_group(rows)
        self._tabs.addTab(page, "Hotkey")

    # ----------------------------------------------------------- Player
    def _build_player_tab(self, cfg: dict) -> None:
        page, col = self._make_page()
        rows = self._make_group(
            col,
            "Player shortcuts",
            "Keys apply while the built-in player window is focused. Duplicates "
            "are rejected when saving settings; choose Disabled to turn an action off.",
        )
        self._player_hotkeys_enabled = self._switch(
            bool(cfg.get("player_hotkeys_enabled", True))
        )
        self._player_hotkeys_enabled.toggled.connect(self._sync_player_controls)
        self._add_row(
            rows,
            "Enable player keyboard shortcuts",
            "Allow the shortcuts below inside the player window.",
            self._player_hotkeys_enabled,
        )
        self._player_hotkey_combos: dict[str, QComboBox] = {}
        choice_items = [
            ("Disabled" if key == "None" else key, key)
            for key in config.PLAYER_HOTKEY_CHOICES
        ]
        for action, action_label in config.PLAYER_HOTKEY_ACTIONS:
            combo = self._combo(choice_items, str(cfg.get(f"player_hotkey_{action}", config.PLAYER_HOTKEY_DEFAULTS[action])), width=140)
            self._player_hotkey_combos[action] = combo
            self._add_row(rows, action_label, "", combo)
        self._finish_group(rows)
        self._tabs.addTab(page, "Player")

    # ---------------------------------------------------------- Storage
    def _build_storage_tab(self, cfg: dict) -> None:
        page, col = self._make_page()
        rows = self._make_group(
            col,
            "Clips",
            "Where saved clips live and how much space the library currently uses.",
        )
        self._clips_dir = QLineEdit(str(cfg.get("clips_dir") or ""), self)
        self._clips_dir.setPlaceholderText("Default: Videos\\Clippiz")
        self._clips_dir.setFixedWidth(210)
        self._browse_clips_btn = QPushButton("Browse…", self)
        self._browse_clips_btn.clicked.connect(self._browse_clips)
        self._open_clips_btn = QPushButton("Open", self)
        self._open_clips_btn.clicked.connect(self._open_clips_folder)
        self._clips_row = self._add_row(
            rows,
            "Clips folder",
            "Leave empty to use the default Videos\\Clippiz folder.",
            [self._clips_dir, self._browse_clips_btn, self._open_clips_btn],
        )
        self._library_usage_label = self._paragraph_label("", "rowSubtitle", self)
        self._library_usage_row = self._add_row(rows, "Library usage", "", None)
        self._library_usage_row.layout().itemAt(0).layout().addWidget(self._library_usage_label)
        self._usage_refresh_btn = QPushButton("Refresh", self)
        self._usage_refresh_btn.clicked.connect(self._refresh_library_usage)
        self._library_usage_row.layout().addWidget(self._usage_refresh_btn)
        self._finish_group(rows)

        storage_rows = self._make_group(
            col,
            "Storage",
            "Automatic cleanup and low-disk warnings for the clips folder. "
            "Retention only removes regular clip files and never touches categories "
            "or other files.",
        )
        self._retention_days = self._spin(
            int(cfg.get("retention_days") or 0), 0, 3650, 1, " days"
        )
        self._retention_days.setSpecialValueText("Keep forever")
        self._add_row(
            rows=storage_rows,
            title="Delete clips older than",
            subtitle="0 = keep all clips forever.",
            controls=self._retention_days,
        )
        self._max_clips = self._spin(int(cfg.get("max_clips") or 0), 0, 100000, 10)
        self._max_clips.setSpecialValueText("Unlimited")
        self._add_row(
            rows=storage_rows,
            title="Keep at most",
            subtitle="0 = unlimited. Oldest clips beyond this count are removed.",
            controls=self._max_clips,
        )
        self._min_free_space = self._spin(
            int(cfg.get("min_free_space_gb") or 1), 0, 100000, 1, " GB"
        )
        self._min_free_space.setSpecialValueText("Off")
        self._add_row(
            rows=storage_rows,
            title="Low disk space warning",
            subtitle="Warn when free space drops below this; 0 = off.",
            controls=self._min_free_space,
        )
        self._storage_cleanup_btn = QPushButton("Clean up", self)
        self._storage_cleanup_btn.clicked.connect(self._run_storage_cleanup)
        cleanup_row = self._add_row(
            rows=storage_rows,
            title="Clean up storage now",
            subtitle="",
            controls=self._storage_cleanup_btn,
        )
        self._storage_cleanup_status = self._paragraph_label(
            "Remove stale temp files, expired trash and orphan cache entries.",
            "rowSubtitle",
            cleanup_row,
        )
        self._storage_cleanup_status.setTextFormat(Qt.TextFormat.PlainText)
        cleanup_row.layout().itemAt(0).layout().addWidget(self._storage_cleanup_status)
        self._clear_positions_btn = QPushButton("Clear", self)
        self._clear_positions_btn.clicked.connect(self._clear_player_positions)
        self._clear_positions_row = self._add_row(
            rows=storage_rows,
            title="Clear player resume positions",
            subtitle="Forget saved playback positions for all clips.",
            controls=self._clear_positions_btn,
        )
        self._trash_summary_label = self._paragraph_label("", "rowSubtitle", self)
        self._open_trash_btn = QPushButton("Open", self)
        self._open_trash_btn.clicked.connect(self._open_trash_folder)
        self._restore_trash_btn = QPushButton("Restore all", self)
        self._restore_trash_btn.clicked.connect(self._restore_trash_all)
        self._trash_row = self._add_row(
            rows=storage_rows,
            title="Trash",
            subtitle="Deleted clips stay here until restored or pruned.",
            controls=[self._open_trash_btn, self._restore_trash_btn],
        )
        self._trash_row.layout().itemAt(0).layout().addWidget(self._trash_summary_label)
        self._finish_group(storage_rows)
        self._tabs.addTab(page, "Storage")

    # ------------------------------------------------------------ About
    def _build_about_tab(self, cfg: dict) -> None:
        page, col = self._make_page()
        rows = self._make_group(col, "About")
        self._about_label = QLabel(
            f"{theme.active_app_name()} {__version__} — built-in FFmpeg capture, "
            "no OBS required. OBS Studio is available as an optional legacy backend.",
            self,
        )
        self._about_label.setObjectName("rowSubtitle")
        self._about_label.setWordWrap(True)
        about_row = self._add_row(rows, "Clippiz", "", None)
        about_row.layout().itemAt(0).layout().addWidget(self._about_label)
        self._start_with_windows_switch = self._switch(
            bool(cfg.get("start_with_windows", False))
        )
        self._start_with_windows = self._start_with_windows_switch
        self._add_row(
            rows,
            "Start Clippiz in tray on login",
            "Adds a per-user Windows Run entry that opens hidden in the tray in "
            "the Capture stopped state.",
            self._start_with_windows_switch,
        )
        self._theme_status_label = QLabel(
            f"Theme: {theme.active_theme().get('name') or 'Default'}", self
        )
        self._theme_status_label.setObjectName("rowSubtitle")
        self._theme_status_label.setToolTip(str(paths.theme_dir()))
        self._open_theme_btn = QPushButton("Open folder", self)
        self._open_theme_btn.clicked.connect(self._open_theme_folder)
        self._reload_theme_btn = QPushButton("Reload theme", self)
        self._reload_theme_btn.clicked.connect(self._reload_theme)
        self._add_row(
            rows,
            "App theme folder",
            "Edit theme.json or add a custom icon/background, then Reload.",
            [self._theme_status_label, self._open_theme_btn, self._reload_theme_btn],
        )
        self._theme_feedback_label = self._paragraph_label("", "rowSubtitle", self)
        self._theme_feedback_label.setVisible(False)
        feedback_row = self._add_row(rows, "Theme status", "", None)
        feedback_row.layout().itemAt(0).layout().addWidget(self._theme_feedback_label)

        self._logs_row = QLabel(str(paths.data_dir()), self)
        self._logs_row.setObjectName("rowSubtitle")
        self._open_logs_btn = QPushButton("Open", self)
        self._open_logs_btn.clicked.connect(self._open_logs_folder)
        self._add_row(
            rows,
            "Logs folder",
            "Open the folder containing Clippiz logs.",
            [self._logs_row, self._open_logs_btn],
        )
        self._config_row = QLabel(str(paths.data_dir()), self)
        self._config_row.setObjectName("rowSubtitle")
        self._open_config_btn = QPushButton("Open", self)
        self._open_config_btn.clicked.connect(self._open_config_folder)
        self._add_row(
            rows,
            "Config folder",
            "Open the folder containing config.json and app data.",
            [self._config_row, self._open_config_btn],
        )
        self._diagnostics_btn = QPushButton("Copy", self)
        self._diagnostics_btn.clicked.connect(self._copy_diagnostics)
        self._diagnostics_row = self._add_row(
            rows,
            "Diagnostics",
            "Version, recorder, paths, theme and capture status.",
            self._diagnostics_btn,
        )
        self._upgrades_btn = QPushButton("View", self)
        self._upgrades_btn.clicked.connect(self._open_upgrades_dialog)
        self._add_row(
            rows,
            "Upgrades and changelog",
            "View what changed in recent Clippiz updates.",
            self._upgrades_btn,
        )
        self._reset_btn = QPushButton("Reset", self)
        self._reset_btn.clicked.connect(self._reset_defaults)
        self._add_row(
            rows,
            "Reset settings",
            "Load the default values into this window; click Apply to save.",
            self._reset_btn,
        )
        self._finish_group(rows)

        obs_rows = self._make_group(
            col,
            "Legacy OBS Studio",
            "Legacy backend only: enable OBS WebSocket and Replay Buffer in OBS, "
            "then choose OBS Studio (legacy) under Capture.",
        )
        self._host = QLineEdit(str(cfg.get("obs_host") or "127.0.0.1"), self)
        self._host.setFixedWidth(190)
        self._add_row(obs_rows, "OBS host", "WebSocket host, usually 127.0.0.1.", self._host)
        self._port = self._spin(int(cfg.get("obs_port") or 4455), 1, 65535, 1)
        self._add_row(obs_rows, "OBS WebSocket port", "Default port is 4455.", self._port)
        self._password = QLineEdit(str(cfg.get("obs_password") or ""), self)
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        self._password.setFixedWidth(190)
        self._add_row(obs_rows, "OBS WebSocket password", "", self._password)
        self._auto_launch = self._switch(bool(cfg.get("auto_launch_obs", True)))
        self._add_row(
            obs_rows,
            "Start OBS automatically when needed",
            "Launch the selected OBS executable if it is not already running.",
            self._auto_launch,
        )
        self._obs_path = QLineEdit(str(cfg.get("obs_path") or ""), self)
        self._obs_path.setFixedWidth(210)
        self._obs_browse_btn = QPushButton("Browse…", self)
        self._obs_browse_btn.clicked.connect(self._browse_obs)
        self._obs_path_row = QWidget(self)
        obs_path_layout = QHBoxLayout(self._obs_path_row)
        obs_path_layout.setContentsMargins(0, 0, 0, 0)
        obs_path_layout.setSpacing(6)
        obs_path_layout.addWidget(self._obs_path)
        obs_path_layout.addWidget(self._obs_browse_btn)
        self._add_row(
            obs_rows,
            "OBS executable",
            "Optional path to obs64.exe; otherwise common install locations are checked.",
            self._obs_path_row,
        )
        self._finish_group(obs_rows)
        self._tabs.addTab(page, "About")

        self._native_widgets = [
            self._capture_mode,
            self._window_combo,
            self._refresh_windows_btn,
            self._buffer_seconds,
            self._capture_fps,
            self._cursor_switch,
            self._encoder,
            self._quality,
            self._rate_mode,
            self._capture_bitrate,
            self._audio_output_switch,
            self._audio_device,
            self._audio_mic_switch,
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

    # ------------------------------------------------------- old API helpers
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
        label.setObjectName("groupHeading")
        return label

    def _path_row(self, line_edit: QLineEdit, browse, *, parent=None) -> QWidget:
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
        if self._audio_detect_job is not None:
            return
        ffmpeg = winutil.find_ffmpeg_executable()
        if ffmpeg is None:
            message = (
                "FFmpeg was not found. Use the standalone Clippiz.exe or install "
                "FFmpeg, then try again."
            )
            self._audio_status_label.setText(message)
            return
        job = _AudioDevicesJob(Path(ffmpeg))
        self._audio_detect_job = job
        self._detect_audio_btn.setEnabled(False)
        self._audio_status_label.setText("Scanning for DirectShow audio devices…")
        job.signals.finished.connect(
            self._audio_devices_found, Qt.ConnectionType.QueuedConnection
        )
        QThreadPool.globalInstance().start(job)

    @Slot(list)
    def _audio_devices_found(self, devices: list) -> None:
        self._audio_detect_job = None
        self._sync_engine_controls()
        clean = [str(name).strip() for name in (devices or []) if str(name).strip()]
        if not clean:
            self._audio_status_label.setText(
                "No DirectShow audio devices were found. You can still type a device name manually."
            )
            return
        for combo in (self._audio_device, self._mic_device):
            current = combo.currentText()
            existing = {combo.itemText(index) for index in range(combo.count())}
            for name in clean:
                if name not in existing:
                    combo.addItem(name)
            combo.setEditText(current)
        self._audio_status_label.setText("Found: " + ", ".join(clean))

    def _browse_clips(self) -> None:
        path = QFileDialog.getExistingDirectory(
            self, "Select clips folder", self._clips_dir.text()
        )
        if path:
            self._clips_dir.setText(path)
            self._refresh_library_usage()
            self._refresh_trash_row()

    def _browse_sound(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "Select a sound file",
            "",
            "Audio files (*.wav *.mp3 *.ogg *.flac *.m4a *.aac *.opus);;All files (*)",
        )
        if path:
            self._sound_file.setText(path)

    def _on_clear_custom_sound(self) -> None:
        self._sound_file.clear()

    def _on_test_sound(self) -> None:
        sound = str(self._sound.currentData() or "off")
        played = sounds.play_save_sound(sound, self._sound_file.text().strip())
        self._sound_test_btn.setToolTip(
            "Playing selected sound…" if played else "Could not play the selected sound"
        )

    def _sync_sound_controls(self, *_args) -> None:
        custom = self._sound.currentData() == "custom"
        for widget in (
            self._sound_file,
            self._choose_sound_btn,
            self._clear_sound_btn,
        ):
            widget.setEnabled(custom)
        has_file = bool(self._sound_file.text().strip())
        self._clear_sound_btn.setEnabled(custom and has_file)
        self._sound_test_btn.setEnabled(
            self._sound.currentData() != "off" and (not custom or has_file)
        )

    def _sync_player_controls(self, *_args) -> None:
        enabled = self._player_hotkeys_enabled.isChecked()
        for combo in self._player_hotkey_combos.values():
            combo.setEnabled(enabled)

    def _sync_profile_controls(self, *_args) -> None:
        enabled = self._app_profiles_enabled.isChecked()
        self._profile_list.setEnabled(enabled)
        self._add_profile_btn.setEnabled(enabled)
        has_selection = enabled and self._profile_list.currentRow() >= 0
        self._edit_profile_btn.setEnabled(has_selection)
        self._duplicate_profile_btn.setEnabled(has_selection)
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
            config.validate_clip_name_template(self._clip_name_template.text())
        except ValueError as exc:
            self._template_status_label.setStyleSheet(
                f"color: {theme.active_theme()['error'] if 'error' in theme.active_theme() else '#ec9ca4'}; font-weight: 600;"
            )
            self._template_status_label.setText(str(exc))
            return False
        self._template_status_label.setStyleSheet("")
        self._template_status_label.setObjectName("rowSubtitle")
        self._template_status_label.setText(
            "Placeholders: {app}, {title}, {date}, {time}, {profile}. "
            "Leave empty to keep the default saved filename."
        )
        theme.repolish(self._template_status_label)
        return True

    def _validate_hotkey_field(self, *_args) -> bool:
        raw = self._hotkey.text()
        try:
            normalized = normalize_hotkey(raw)
        except ValueError as exc:
            self._hotkey.setStyleSheet(
                f"border-color: {theme.ERROR};"
            )
            self._hotkey_status_label.setText(f"Invalid shortcut: {exc}")
            return False
        self._hotkey.setStyleSheet("")
        if normalized == str(self._base_cfg.get("hotkey") or ""):
            self._hotkey_status_label.setText(
                f"Registered globally: {normalized}. Active while Clippiz is running."
            )
        else:
            self._hotkey_status_label.setText(
                f"New shortcut: {normalized}. Click Apply at the top right to activate it."
            )
        return True

    def _open_hotkey_recorder(self) -> None:
        if self._hotkey_dialog is not None:
            try:
                self._hotkey_dialog.raise_()
                self._hotkey_dialog.activateWindow()
                return
            except Exception:
                self._hotkey_dialog = None
        dialog = QDialog(self)
        dialog.setObjectName("hotkeyRecorder")
        dialog.setWindowTitle("Record save shortcut")
        dialog.setModal(True)
        dialog.setFixedSize(480, 270)
        outer = QVBoxLayout(dialog)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        header = QFrame(dialog)
        header.setObjectName("dialogHeader")
        header.setFixedHeight(56)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 8, 12, 8)
        cancel = QPushButton("Cancel", header)
        cancel.setObjectName("flatButton")
        cancel.clicked.connect(dialog.reject)
        hl.addWidget(cancel)
        hl.addStretch(1)
        title = QLabel("Record save shortcut", header)
        title.setObjectName("appHeaderTitle")
        hl.addWidget(title)
        hl.addStretch(1)
        outer.addWidget(header)
        body = QVBoxLayout()
        body.setContentsMargins(16, 16, 16, 16)
        body.setSpacing(12)
        prompt = QHBoxLayout()
        prompt.setSpacing(8)
        icon = QLabel(dialog)
        icon.setPixmap(theme.icon("keyboard", None, 20).pixmap(20, 20))
        prompt.addWidget(icon)
        heading = QLabel("Press the shortcut you want to record", dialog)
        heading.setObjectName("dialogHeading")
        prompt.addWidget(heading, 1)
        body.addLayout(prompt)
        hint = self._paragraph_label(
            "Hold Ctrl, Alt, Shift, or Win and press a key — for example Ctrl+Shift+S. "
            "F1–F12 also work without a modifier. Press Esc to cancel.",
            "dialogHint",
            dialog,
        )
        body.addWidget(hint)
        preview = QLabel("Waiting for keys…", dialog)
        preview.setObjectName("previewChip")
        body.addWidget(preview, 0, Qt.AlignmentFlag.AlignLeft)
        after_hint = self._paragraph_label(
            "After recording, click Apply in the Settings window to activate the shortcut.",
            "dialogHint",
            dialog,
        )
        body.addWidget(after_hint)
        body.addStretch(1)
        outer.addLayout(body)

        modifier_keys = {
            Qt.Key.Key_Control, Qt.Key.Key_Shift, Qt.Key.Key_Alt,
            Qt.Key.Key_Meta, Qt.Key.Key_AltGr,
        }

        def key_press(event) -> None:
            key = event.key()
            if key == Qt.Key.Key_Escape:
                dialog.reject()
                return
            modifiers = event.modifiers()
            parts: list[str] = []
            if modifiers & Qt.KeyboardModifier.ControlModifier:
                parts.append("Ctrl")
            if modifiers & Qt.KeyboardModifier.AltModifier:
                parts.append("Alt")
            if modifiers & Qt.KeyboardModifier.ShiftModifier:
                parts.append("Shift")
            if modifiers & Qt.KeyboardModifier.MetaModifier:
                parts.append("Win")
            if key in modifier_keys:
                held = " + ".join(parts)
                preview.setText(
                    f"Holding {held} — press the key you want to pair with it"
                    if held
                    else "Press a key together with Ctrl, Alt, Shift, or Win"
                )
                return
            text = QKeySequence(key).toString(QKeySequence.SequenceFormat.PortableText)
            if text in ("Ctrl", "Alt", "Shift", "Meta"):
                return
            if text:
                parts.append(text)
            candidate = "+".join(parts)
            try:
                normalized = normalize_hotkey(candidate)
            except ValueError as exc:
                preview.setText(str(exc))
                return
            self._hotkey.setText(normalized)
            dialog.accept()

        dialog.keyPressEvent = key_press

        def on_close(*_args) -> None:
            if self._hotkey_dialog is dialog:
                self._hotkey_dialog = None
            return None

        dialog.finished.connect(lambda _result: on_close())
        self._hotkey_dialog = dialog
        dialog.show()
        dialog.setFocus()

    def _add_profile(self) -> None:
        if len(self._app_profiles) >= config.APP_PROFILE_MAX_COUNT:
            QMessageBox.warning(
                self, "Clippiz", f"Maximum {config.APP_PROFILE_MAX_COUNT} profiles."
            )
            return
        categories = library.list_categories(config.resolved_clips_dir(self._current_config()))
        dialog = ProfileDialog(None, categories, self)
        self._profile_dialog = dialog
        if dialog.exec() != ProfileDialog.DialogCode.Accepted:
            self._profile_dialog = None
            return
        result = dialog.result_profile()
        self._profile_dialog = None
        if result is None:
            return
        self._app_profiles.append(result)
        self._refresh_profile_list(select_row=len(self._app_profiles) - 1)

    def _edit_profile(self) -> None:
        row = self._profile_list.currentRow()
        if row < 0 or row >= len(self._app_profiles):
            return
        categories = library.list_categories(config.resolved_clips_dir(self._current_config()))
        dialog = ProfileDialog(self._app_profiles[row], categories, self)
        self._profile_dialog = dialog
        if dialog.exec() != ProfileDialog.DialogCode.Accepted:
            self._profile_dialog = None
            return
        result = dialog.result_profile()
        self._profile_dialog = None
        if result is None:
            return
        self._app_profiles[row] = result
        self._refresh_profile_list(select_row=row)

    def _delete_profile(self) -> None:
        row = self._profile_list.currentRow()
        if row < 0 or row >= len(self._app_profiles):
            return
        self._app_profiles.pop(row)
        self._refresh_profile_list(select_row=min(row, len(self._app_profiles) - 1))

    def _duplicate_profile(self) -> None:
        row = self._profile_list.currentRow()
        if row < 0 or row >= len(self._app_profiles):
            return
        if len(self._app_profiles) >= config.APP_PROFILE_MAX_COUNT:
            QMessageBox.warning(
                self, "Clippiz", f"Maximum {config.APP_PROFILE_MAX_COUNT} profiles."
            )
            return
        source = deepcopy(self._app_profiles[row])
        base_name = str(source.get("name") or "App profile").strip() or "App profile"
        used = {str(item.get("name") or "") for item in self._app_profiles}
        name = f"{base_name} copy"
        number = 2
        while name in used:
            name = f"{base_name} copy {number}"
            number += 1
        source["name"] = name
        self._app_profiles.insert(row + 1, config.normalize_app_profile(source) or source)
        self._refresh_profile_list(select_row=row + 1)

    def _open_profile_dialog(self, index: int | None = None) -> None:
        if index is None:
            self._add_profile()
        else:
            if 0 <= index < self._profile_list.count():
                self._profile_list.setCurrentRow(index)
            self._edit_profile()

    def _current_config(self) -> dict:
        raw = dict(self._base_cfg)
        raw["clips_dir"] = self._clips_dir.text()
        return config.normalize_config(raw)

    def _clips_path(self) -> Path:
        return config.resolved_clips_dir(self._current_config())

    def _sync_engine_controls(self, *_args) -> None:
        native = self._engine.currentData() == "builtin"
        for widget in getattr(self, "_native_widgets", []):
            widget.setEnabled(native)
        for widget in getattr(self, "_obs_widgets", []):
            widget.setEnabled(not native)
        self._sync_capture_source_controls()
        self._sync_rate_controls()
        self._sync_audio_controls()

    def _sync_capture_source_controls(self, *_args) -> None:
        native = self._engine.currentData() == "builtin" if hasattr(self, "_engine") else True
        window_mode = (
            native
            and self._capture_mode.currentData() == "window"
        )
        for row in (
            getattr(self, "_window_row", None),
            getattr(self, "_window_refresh_row", None),
            getattr(self, "_window_status_row", None),
        ):
            if row is not None:
                row.setVisible(window_mode)
        if hasattr(self, "_window_status_label"):
            self._update_window_status()

    def _native_engine(self) -> bool:
        return (
            not hasattr(self, "_engine")
            or self._engine.currentData() == "builtin"
        )

    def _sync_rate_controls(self, *_args) -> None:
        if not hasattr(self, "_rate_mode"):
            return
        native = self._native_engine()
        auto = self._rate_mode.currentData() == "auto"
        self._rate_mode.setEnabled(native)
        if hasattr(self, "_quality"):
            self._quality.setEnabled(native and auto)
        if hasattr(self, "_capture_bitrate"):
            self._capture_bitrate.setEnabled(native and not auto)

    def _sync_audio_controls(self, *_args) -> None:
        if not hasattr(self, "_audio_device"):
            return
        native = self._native_engine()
        self._audio_output_switch.setEnabled(native)
        self._audio_mic_switch.setEnabled(native)
        self._detect_audio_btn.setEnabled(
            native and self._audio_detect_job is None
        )
        self._audio_device.setEnabled(
            native and self._audio_output_switch.isChecked()
        )
        self._mic_device.setEnabled(
            native and self._audio_mic_switch.isChecked()
        )

    def _selected_window_info(self):
        if not hasattr(self, "_window_combo") or self._window_combo.count() <= 0:
            return None
        data = self._window_combo.currentData()
        if not isinstance(data, int) or data < 0 or data >= len(self._window_choices):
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
                "No visible windows found. Open the app/game, then click Refresh."
            )
            return
        if selected is not None and selected.title in self._missing_window_titles:
            self._window_status_label.setText(
                f"Selected window “{selected.title}” is not currently open. "
                "Open it again, click Refresh, or choose another window."
            )
            return
        count = len(self._window_choices) - 1
        self._window_status_label.setText(
            f"{count} visible window(s). Keep the selected window open while capturing."
        )

    def _refresh_windows(self, *_args) -> None:
        if not hasattr(self, "_window_combo"):
            return
        current = self._selected_window_info()
        wanted_id = int(current.hwnd) if current is not None else int(self._saved_window_id or 0)
        wanted_title = str(current.title) if current is not None else str(self._saved_window_title or "")
        try:
            windows = winutil.list_windows()
        except Exception:
            windows = []
        choices: list = [None]
        missing: set[str] = set()
        if wanted_title and not any(window.title == wanted_title for window in windows):
            choices.append(winutil.WindowInfo(wanted_id, wanted_title, "", 0))
            missing.add(wanted_title)
        choices.extend(windows)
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
            self._window_combo.addItem(f"{window.title}{process}{suffix}", index)
        selected_index = 0
        if wanted_title:
            for index, window in enumerate(choices):
                if window is None:
                    continue
                if window.title == wanted_title and (not wanted_id or int(window.hwnd) == wanted_id):
                    selected_index = index
                    break
            if selected_index == 0:
                for index, window in enumerate(choices):
                    if window is not None and window.title == wanted_title:
                        selected_index = index
                        break
        position = self._window_combo.findData(selected_index)
        self._window_combo.setCurrentIndex(position if position >= 0 else 0)
        self._window_combo.blockSignals(False)
        self._update_window_status()

    def _open_theme_folder(self) -> None:
        try:
            theme.ensure_theme_folder()
            target = paths.theme_dir()
            target.mkdir(parents=True, exist_ok=True)
            winutil.open_path(target)
            self._theme_feedback_label.setText(f"Theme folder: {target}")
            self._theme_feedback_label.setVisible(True)
        except OSError as exc:
            QMessageBox.warning(self, theme.active_app_name(), f"Could not open the theme folder: {exc}")

    def _reload_theme(self) -> None:
        palette = theme.reload_theme(QApplication.instance())
        app_name = str(palette.get("app_name") or "Clippiz")
        theme_name = str(palette.get("name") or "Default")
        self.setWindowTitle(f"{app_name} Settings")
        self.setWindowIcon(theme.app_icon())
        if hasattr(self, "_about_label"):
            self._about_label.setText(
                f"{app_name} {__version__} — built-in FFmpeg capture, no OBS "
                "required. OBS Studio is available as an optional legacy backend."
            )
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
                parent.statusBar().showMessage(f"Theme reloaded: {theme_name}", 4000)
            except Exception:
                pass
        theme.repolish(self)
        self.update()

    def _refresh_library_usage(self) -> None:
        if hasattr(self, "_library_usage_label"):
            self._library_usage_label.setText(_library_usage_text(self._clips_path()))

    def _refresh_trash_row(self) -> None:
        if not hasattr(self, "_trash_summary_label"):
            return
        summary, can_restore = _trash_summary(self._clips_path())
        self._trash_summary_label.setText(summary)
        self._restore_trash_btn.setEnabled(
            can_restore and self._storage_cleanup_job is None
        )

    def _open_trash_folder(self) -> None:
        try:
            folder = trash.trash_dir(self._clips_path())
            folder.mkdir(parents=True, exist_ok=True)
            winutil.open_path(folder)
        except OSError as exc:
            QMessageBox.warning(self, "Clippiz", f"Could not open Trash: {exc}")

    def _restore_trash_all(self) -> None:
        try:
            restored = trash.restore_all(self._clips_path())
        except Exception as exc:
            self._trash_summary_label.setText(f"Could not restore Trash: {exc}")
            return
        self._refresh_trash_row()
        self._refresh_library_usage()
        parent = self.parent()
        if parent is not None and hasattr(parent, "_refresh_clips"):
            try:
                parent._last_clip_signature = None
                parent._refresh_clips(force=True)
            except Exception:
                pass
        self._trash_summary_label.setText(
            f"Restored {len(restored)} clip{'s' if len(restored) != 1 else ''}"
            if restored
            else "Trash is empty"
        )

    def _clear_player_positions(self) -> None:
        removed = player_state.clear_all_positions(self._positions_path)
        self._clear_positions_btn.setToolTip(
            f"Cleared {removed} saved position{'s' if removed != 1 else ''}"
        )

    def _run_storage_cleanup(self) -> None:
        if self._storage_cleanup_job is not None:
            return
        job = _StorageCleanupJob(
            self._clips_path(),
            positions_path=self._positions_path,
            category_meta_path=self._category_meta_path,
            favorites_path=self._favorites_path,
        )
        self._storage_cleanup_job = job
        self._storage_cleanup_status.setText("Cleaning up…")
        self._storage_cleanup_btn.setToolTip("")
        for button in (
            self._storage_cleanup_btn,
            self._restore_trash_btn,
            self._clear_positions_btn,
            self._apply_btn,
            self._cancel_btn,
        ):
            button.setEnabled(False)
        job.signals.finished.connect(self._storage_cleanup_done)
        QThreadPool.globalInstance().start(job)

    @Slot(dict, str, str, str, bool)
    def _storage_cleanup_done(
        self,
        counts: dict[str, int],
        error: str,
        usage: str,
        trash_text: str,
        can_restore: bool,
    ) -> None:
        job = self._storage_cleanup_job
        self._storage_cleanup_job = None
        for button in (
            self._storage_cleanup_btn,
            self._clear_positions_btn,
            self._apply_btn,
            self._cancel_btn,
        ):
            button.setEnabled(True)
        if job.clips_dir == self._clips_path():
            self._library_usage_label.setText(usage)
            self._trash_summary_label.setText(trash_text)
            self._restore_trash_btn.setEnabled(can_restore)
        else:
            self._refresh_trash_row()
        if error:
            self._storage_cleanup_status.setText(f"Storage cleanup failed: {error}")
            return
        total = sum(counts.values())
        noun = "item" if total == 1 else "items"
        self._storage_cleanup_status.setText(
            f"Storage cleanup finished — removed {total} stale {noun}"
        )
        self._storage_cleanup_btn.setToolTip(
            f"Cleaned {counts.get('temp_files', 0)} temp file(s), "
            f"{counts.get('trash', 0)} expired Trash item(s), "
            f"{counts.get('share_files', 0)} old share file(s), "
            f"{counts.get('thumbnails', 0)} orphan thumbnail(s) and "
            f"{counts.get('empty_categories', 0)} empty category folder(s)."
        )

    def _open_logs_folder(self) -> None:
        try:
            paths.data_dir().mkdir(parents=True, exist_ok=True)
            winutil.open_path(paths.data_dir())
        except OSError as exc:
            QMessageBox.warning(self, "Clippiz", f"Could not open logs folder: {exc}")

    def _open_config_folder(self) -> None:
        try:
            paths.data_dir().mkdir(parents=True, exist_ok=True)
            winutil.open_path(paths.data_dir())
        except OSError as exc:
            QMessageBox.warning(self, "Clippiz", f"Could not open config folder: {exc}")

    def _open_clips_folder(self) -> None:
        try:
            clips = self._clips_path()
            clips.mkdir(parents=True, exist_ok=True)
            winutil.open_path(clips)
        except OSError as exc:
            QMessageBox.warning(self, "Clippiz", f"Could not open clips folder: {exc}")

    def _diagnostics_text(self) -> str:
        cfg = self._current_config()
        lines = [
            f"{theme.active_app_name()} {__version__}",
            f"windows=built-in FFmpeg capture, optional OBS legacy",
            f"data={paths.data_dir()}",
            f"clips={self._clips_path()}",
            f"theme={theme.active_theme().get('name') or 'Default'}",
            f"capture_engine={cfg.get('capture_engine') or 'builtin'}",
            f"capture_mode={cfg.get('capture_mode') or 'fullscreen'}",
            f"hotkey={self._hotkey.text()}",
            f"profiles={len(self._app_profiles)}",
        ]
        return "\n".join(lines)

    def _copy_diagnostics(self) -> None:
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self._diagnostics_text())
        self._diagnostics_btn.setToolTip("Diagnostics copied to clipboard")

    def _upgrades_text(self) -> str:
        candidates = []
        if hasattr(sys, "_MEIPASS"):
            candidates.append(Path(getattr(sys, "_MEIPASS")) / "upgrades" / "README.md")
        root = Path(__file__).resolve().parents[3]
        candidates.extend([root / "upgrades" / "README.md", Path.cwd() / "upgrades" / "README.md"])
        for candidate in candidates:
            try:
                if candidate.is_file():
                    return candidate.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
        return "No upgrades changelog was found in this build."

    def _open_upgrades_dialog(self) -> None:
        if self._upgrades_dialog is not None:
            try:
                self._upgrades_dialog.raise_()
                self._upgrades_dialog.activateWindow()
                return
            except Exception:
                self._upgrades_dialog = None
        dialog = QDialog(self)
        dialog.setWindowTitle(f"{theme.active_app_name()} Upgrades")
        dialog.resize(700, 620)
        layout = QVBoxLayout(dialog)
        layout.setContentsMargins(0, 0, 0, 0)
        header = QFrame(dialog)
        header.setObjectName("dialogHeader")
        header.setFixedHeight(56)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 8, 12, 8)
        close = QPushButton("Close", header)
        close.setObjectName("flatButton")
        close.clicked.connect(dialog.accept)
        hl.addWidget(close)
        hl.addStretch(1)
        title = QLabel("Upgrades and changelog", header)
        title.setObjectName("appHeaderTitle")
        hl.addWidget(title)
        hl.addStretch(1)
        layout.addWidget(header)
        body = QTextEdit(dialog)
        body.setReadOnly(True)
        body.setPlainText(self._upgrades_text())
        layout.addWidget(body, 1)

        def on_close(*_args) -> None:
            if self._upgrades_dialog is dialog:
                self._upgrades_dialog = None

        dialog.finished.connect(lambda _r: on_close())
        self._upgrades_dialog = dialog
        dialog.show()

    def _set_custom_sound_path(self, path: str) -> bool:
        candidate = Path(os.path.expandvars(os.path.expanduser(str(path or ""))))
        if not candidate.is_file():
            return False
        self._sound_file.setText(str(candidate))
        index = self._sound.findData("custom")
        if index >= 0:
            self._sound.setCurrentIndex(index)
        return True

    def _reset_defaults(self) -> None:
        cfg = config.normalize_config({})
        self._engine.setCurrentIndex(max(0, self._engine.findData(cfg["capture_engine"])))
        self._capture_mode.setCurrentIndex(max(0, self._capture_mode.findData(cfg["capture_mode"])))
        self._buffer_seconds.setValue(int(cfg["buffer_seconds"]))
        self._capture_fps.setValue(int(cfg["capture_fps"]))
        self._cursor_switch.setChecked(bool(cfg["record_cursor"]))
        self._auto_categorize.setChecked(bool(cfg["auto_categorize"]))
        self._clip_name_template.setText(str(cfg["clip_name_template"]))
        self._app_profiles_enabled.setChecked(bool(cfg["app_profiles_enabled"]))
        self._app_profiles = []
        self._refresh_profile_list()
        self._encoder.setCurrentIndex(max(0, self._encoder.findData(cfg["capture_encoder"])))
        self._quality.setCurrentIndex(max(0, self._quality.findData(cfg["capture_quality"])))
        self._rate_mode.setCurrentIndex(max(0, self._rate_mode.findData(cfg["capture_rate_mode"])))
        self._capture_bitrate.setValue(int(cfg["capture_bitrate_kbps"]))
        self._audio_output_switch.setChecked(bool(cfg["audio_output"]))
        self._audio_device.setEditText(str(cfg["capture_audio_device"]))
        self._audio_mic_switch.setChecked(bool(cfg["audio_mic"]))
        self._mic_device.setEditText(str(cfg["capture_mic_device"]))
        self._sound.setCurrentIndex(max(0, self._sound.findData(cfg["save_sound"])))
        self._sound_file.setText(str(cfg["save_sound_file"]))
        self._hotkey.setText(str(cfg["hotkey"]))
        self._player_hotkeys_enabled.setChecked(bool(cfg["player_hotkeys_enabled"]))
        for action, _label in config.PLAYER_HOTKEY_ACTIONS:
            combo = self._player_hotkey_combos[action]
            idx = combo.findData(cfg[f"player_hotkey_{action}"])
            if idx >= 0:
                combo.setCurrentIndex(idx)
        self._clips_dir.setText("")
        self._retention_days.setValue(int(cfg["retention_days"]))
        self._max_clips.setValue(int(cfg["max_clips"]))
        self._min_free_space.setValue(int(cfg["min_free_space_gb"]))
        self._start_with_windows_switch.setChecked(bool(cfg["start_with_windows"]))
        self._host.setText(str(cfg["obs_host"]))
        self._port.setValue(int(cfg["obs_port"]))
        self._password.setText("")
        self._auto_launch.setChecked(bool(cfg["auto_launch_obs"]))
        self._obs_path.setText("")
        self._sync_engine_controls()
        self._sync_sound_controls()
        self._sync_player_controls()
        self._sync_profile_controls()
        self._validate_template_field()
        self._validate_hotkey_field()

    def _show_error(self, message: str) -> None:
        self._error_banner.setText(message)
        visible = bool(message)
        self._error_banner.setVisible(visible)
        self._error_container.setVisible(visible)

    def _on_accept(self) -> None:
        if self._applying or self._storage_cleanup_job is not None:
            return
        sound = str(self._sound.currentData() or "chime")
        sound_file = self._sound_file.text().strip()
        if sound == "custom" and not sound_file:
            self._show_error("Choose a custom sound file or select another sound.")
            return
        if sound == "custom":
            candidate = Path(os.path.expandvars(os.path.expanduser(sound_file)))
            if candidate.suffix.lower() not in {
                ".wav", ".mp3", ".ogg", ".flac", ".m4a", ".aac", ".opus",
            }:
                self._show_error("Custom sound must be an audio file (WAV, MP3, OGG, FLAC, M4A, AAC or OPUS).")
                return
            if not candidate.is_file():
                self._show_error("Custom sound file does not exist.")
                return
        try:
            hotkey = normalize_hotkey(self._hotkey.text())
        except ValueError as exc:
            self._show_error(f"Invalid hotkey: {exc}")
            self._hotkey.setFocus()
            return
        try:
            clip_name_template = config.validate_clip_name_template(
                self._clip_name_template.text()
            )
        except ValueError as exc:
            self._show_error(str(exc))
            self._validate_template_field()
            return
        capture_mode = str(self._capture_mode.currentData() or "fullscreen")
        selected_window = self._selected_window_info()
        if self._engine.currentData() == "builtin" and capture_mode == "window":
            if selected_window is None:
                self._show_error(
                    "Select a window for Specific App / Game capture, or switch "
                    "Recording source to Full Screen."
                )
                return
            if selected_window.title in self._missing_window_titles:
                self._show_error(
                    f"Selected capture window “{selected_window.title}” is not "
                    "currently open. Open it, click Refresh, or choose another window."
                )
                return
        capture_window_id = int(self._base_cfg.get("capture_window_id") or 0)
        capture_window_title = str(self._base_cfg.get("capture_window_title") or "")
        if selected_window is not None:
            capture_window_id = int(selected_window.hwnd)
            capture_window_title = str(selected_window.title)
        player_hotkeys: dict[str, str] = {}
        used_player_keys: dict[str, str] = {}
        for action, action_label in config.PLAYER_HOTKEY_ACTIONS:
            combo = self._player_hotkey_combos[action]
            try:
                key_name = config.validate_player_hotkey(combo.currentData())
            except ValueError:
                key_name = "None"
            if key_name != "None":
                if key_name in used_player_keys:
                    self._show_error(
                        f"Player shortcut '{key_name}' is assigned to both "
                        f"'{used_player_keys[key_name]}' and '{action_label}'. "
                        "Choose a different key or Disabled for one of them."
                    )
                    return
                used_player_keys[key_name] = action_label
            player_hotkeys[f"player_hotkey_{action}"] = key_name
        raw = dict(self._base_cfg)
        raw.update({
            "capture_engine": self._engine.currentData(),
            "buffer_seconds": self._buffer_seconds.value(),
            "capture_fps": self._capture_fps.value(),
            "capture_bitrate_kbps": self._capture_bitrate.value(),
            "capture_encoder": self._encoder.currentData(),
            "capture_quality": self._quality.currentData(),
            "capture_rate_mode": self._rate_mode.currentData(),
            "record_cursor": self._cursor_switch.isChecked(),
            "audio_output": self._audio_output_switch.isChecked(),
            "audio_mic": self._audio_mic_switch.isChecked(),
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
            "start_with_windows": self._start_with_windows_switch.isChecked(),
            "save_sound": sound,
            "save_sound_file": sound_file,
            "player_hotkeys_enabled": self._player_hotkeys_enabled.isChecked(),
            **player_hotkeys,
        })
        self._result = config.normalize_config(raw)
        if not self._validate_hotkey_field():
            self._show_error("Invalid hotkey.")
            return
        self.accept()

    def done(self, result: int) -> None:
        if self._storage_cleanup_job is None:
            super().done(result)

    def result_config(self) -> dict:
        return deepcopy(self._result)
