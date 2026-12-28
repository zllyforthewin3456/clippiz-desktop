"""Settings dialog for the Windows Clippiz app."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from .. import config, winutil
from ..hotkey import normalize_hotkey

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
        self.setWindowTitle("Clippiz Settings")
        self.setMinimumWidth(600)
        self._base_cfg = deepcopy(cfg)
        self._result = deepcopy(cfg)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Built-in capture records your desktop with FFmpeg and keeps a "
            "rolling replay buffer - no OBS required. Choose the legacy OBS "
            "backend only if you want OBS scenes, sources, or filters.",
            self,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()

        self._engine = QComboBox(self)
        for label, value in ENGINE_LABELS:
            self._engine.addItem(label, value)
        current_engine = str(cfg.get("capture_engine") or "builtin")
        engine_index = self._engine.findData(current_engine)
        self._engine.setCurrentIndex(engine_index if engine_index >= 0 else 0)
        form.addRow("Capture engine:", self._engine)

        self._buffer_seconds = QSpinBox(self)
        self._buffer_seconds.setRange(5, 600)
        self._buffer_seconds.setSuffix(" s")
        self._buffer_seconds.setValue(int(cfg.get("buffer_seconds") or 60))
        self._buffer_seconds.setToolTip(
            "How many seconds of gameplay Save Clip keeps in the replay buffer."
        )
        form.addRow("Replay buffer length:", self._buffer_seconds)

        self._capture_fps = QSpinBox(self)
        self._capture_fps.setRange(15, 120)
        self._capture_fps.setSuffix(" fps")
        self._capture_fps.setValue(int(cfg.get("capture_fps") or 60))
        form.addRow("Capture frame rate:", self._capture_fps)

        self._capture_bitrate = QSpinBox(self)
        self._capture_bitrate.setRange(1000, 100000)
        self._capture_bitrate.setSingleStep(500)
        self._capture_bitrate.setSuffix(" kbps")
        self._capture_bitrate.setValue(int(cfg.get("capture_bitrate_kbps") or 12000))
        form.addRow("Video bitrate:", self._capture_bitrate)

        self._audio_device = QComboBox(self)
        self._audio_device.setEditable(True)
        self._audio_device.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._audio_device.setEditText(str(cfg.get("capture_audio_device") or ""))
        self._audio_device.lineEdit().setPlaceholderText(
            "Optional: Speakers / Stereo Mix"
        )
        self._audio_device.setToolTip(
            "DirectShow audio device name for desktop/game audio. Use "
            "Detect audio devices below or type a name manually."
        )
        form.addRow("Desktop audio device:", self._audio_device)

        self._mic_device = QComboBox(self)
        self._mic_device.setEditable(True)
        self._mic_device.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self._mic_device.setEditText(str(cfg.get("capture_mic_device") or ""))
        self._mic_device.lineEdit().setPlaceholderText("Optional: Microphone")
        self._mic_device.setToolTip(
            "DirectShow microphone device name. Leave both audio fields empty "
            "for a video-only clip."
        )
        form.addRow("Microphone device:", self._mic_device)

        self._detect_audio_btn = QPushButton("Detect audio devices", self)
        self._detect_audio_btn.clicked.connect(self._detect_audio_devices)
        form.addRow("", self._detect_audio_btn)

        self._host = QLineEdit(str(cfg.get("obs_host") or "127.0.0.1"), self)
        form.addRow("OBS host:", self._host)

        self._port = QSpinBox(self)
        self._port.setRange(1, 65535)
        self._port.setValue(int(cfg.get("obs_port") or 4455))
        form.addRow("OBS WebSocket port:", self._port)

        self._password = QLineEdit(str(cfg.get("obs_password") or ""), self)
        self._password.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("OBS WebSocket password:", self._password)

        self._auto_launch = QCheckBox("Start OBS automatically when needed", self)
        self._auto_launch.setChecked(bool(cfg.get("auto_launch_obs", True)))
        form.addRow("", self._auto_launch)

        self._obs_path = QLineEdit(str(cfg.get("obs_path") or ""), self)
        self._obs_path_row = self._path_row(self._obs_path, self._browse_obs)
        form.addRow("OBS executable (optional):", self._obs_path_row)

        self._clips_dir = QLineEdit(str(cfg.get("clips_dir") or ""), self)
        self._clips_dir.setPlaceholderText("Default: Videos\\Clippiz")
        form.addRow(
            "Clips folder:",
            self._path_row(self._clips_dir, self._browse_clips),
        )

        self._retention_days = QSpinBox(self)
        self._retention_days.setRange(0, 3650)
        self._retention_days.setSuffix(" days")
        self._retention_days.setSpecialValueText("Forever")
        self._retention_days.setValue(int(cfg.get("retention_days") or 0))
        self._retention_days.setToolTip(
            "Delete saved clips older than this many days (0 = keep forever)."
        )
        form.addRow("Keep clips for:", self._retention_days)

        self._max_clips = QSpinBox(self)
        self._max_clips.setRange(0, 100000)
        self._max_clips.setSpecialValueText("Unlimited")
        self._max_clips.setValue(int(cfg.get("max_clips") or 0))
        self._max_clips.setToolTip(
            "Keep at most this many clips, deleting the oldest first "
            "(0 = unlimited)."
        )
        form.addRow("Maximum clips:", self._max_clips)

        self._min_free_space = QSpinBox(self)
        self._min_free_space.setRange(0, 100000)
        self._min_free_space.setSuffix(" GB")
        self._min_free_space.setSpecialValueText("Off")
        self._min_free_space.setValue(int(cfg.get("min_free_space_gb") or 0))
        self._min_free_space.setToolTip(
            "Show a low-disk warning in the gallery below this free space "
            "(0 = no warning)."
        )
        form.addRow("Low-disk warning below:", self._min_free_space)

        self._hotkey = QLineEdit(str(cfg.get("hotkey") or "Ctrl+Shift+S"), self)
        self._hotkey.setPlaceholderText("Ctrl+Shift+S")
        form.addRow("Save Clip hotkey:", self._hotkey)

        self._auto_categorize = QCheckBox(
            "Automatically create categories for games/apps when clips are saved",
            self,
        )
        self._auto_categorize.setChecked(
            bool(cfg.get("auto_categorize", True))
        )
        form.addRow("", self._auto_categorize)

        self._start_with_windows = QCheckBox(
            "Start Clippiz minimized when Windows starts",
            self,
        )
        self._start_with_windows.setChecked(
            bool(cfg.get("start_with_windows", False))
        )
        form.addRow("", self._start_with_windows)

        self._sound = QComboBox(self)
        for label, value in SOUND_LABELS:
            self._sound.addItem(label, value)
        current_sound = str(cfg.get("save_sound") or "chime")
        index = self._sound.findData(current_sound)
        self._sound.setCurrentIndex(index if index >= 0 else 0)
        self._sound.currentIndexChanged.connect(self._sync_sound_controls)
        form.addRow("Clip saved sound:", self._sound)

        self._sound_file = QLineEdit(str(cfg.get("save_sound_file") or ""), self)
        form.addRow(
            "Custom sound file:",
            self._path_row(self._sound_file, self._browse_sound),
        )
        layout.addLayout(form)

        self._native_widgets = [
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
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._sync_sound_controls()
        self._sync_engine_controls()

    def _path_row(self, line_edit: QLineEdit, browse) -> QWidget:
        container = QWidget(self)
        row = QHBoxLayout(container)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(line_edit, 1)
        button = QPushButton("Browse…", self)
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

    def _sync_engine_controls(self) -> None:
        native = self._engine.currentData() == "builtin"
        for widget in self._native_widgets:
            widget.setEnabled(native)
        for widget in self._obs_widgets:
            widget.setEnabled(not native)

    def _on_accept(self) -> None:
        sound = str(self._sound.currentData() or "chime")
        if sound == "custom" and not self._sound_file.text().strip():
            QMessageBox.warning(self, "Clippiz", "Choose a custom sound file or select another sound.")
            return
        try:
            hotkey = normalize_hotkey(self._hotkey.text())
        except ValueError as exc:
            QMessageBox.warning(self, "Clippiz", f"Invalid hotkey: {exc}")
            return
        raw = dict(self._base_cfg)
        raw.update(
            {
                "capture_engine": self._engine.currentData(),
                "buffer_seconds": self._buffer_seconds.value(),
                "capture_fps": self._capture_fps.value(),
                "capture_bitrate_kbps": self._capture_bitrate.value(),
                "capture_audio_device": self._audio_device.currentText(),
                "capture_mic_device": self._mic_device.currentText(),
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
                "start_with_windows": self._start_with_windows.isChecked(),
                "save_sound": sound,
                "save_sound_file": self._sound_file.text(),
            }
        )
        self._result = config.normalize_config(raw)
        self.accept()

    def result_config(self) -> dict:
        return deepcopy(self._result)
