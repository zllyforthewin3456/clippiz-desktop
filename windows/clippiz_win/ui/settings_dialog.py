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

from .. import config
from ..hotkey import normalize_hotkey

SOUND_LABELS = [
    ("Chime", "chime"),
    ("Pop", "pop"),
    ("Success", "success"),
    ("Custom audio file", "custom"),
    ("Off", "off"),
]


class SettingsDialog(QDialog):
    def __init__(self, cfg: dict, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Clippiz Settings")
        self.setMinimumWidth(560)
        self._result = deepcopy(cfg)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Clippiz controls OBS Studio's Replay Buffer over obs-websocket. "
            "In OBS: Tools → WebSocket Server Settings (enable server), and "
            "Settings → Output → Replay Buffer (enable it and set its directory "
            "to match the Clips folder below).",
            self,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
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
        form.addRow(
            "OBS executable (optional):",
            self._path_row(self._obs_path, self._browse_obs),
        )

        self._clips_dir = QLineEdit(str(cfg.get("clips_dir") or ""), self)
        self._clips_dir.setPlaceholderText("Default: Videos\\Clippiz")
        form.addRow(
            "Clips folder:",
            self._path_row(self._clips_dir, self._browse_clips),
        )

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

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._sync_sound_controls()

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
        raw = {
            "obs_host": self._host.text(),
            "obs_port": self._port.value(),
            "obs_password": self._password.text(),
            "auto_launch_obs": self._auto_launch.isChecked(),
            "obs_path": self._obs_path.text(),
            "clips_dir": self._clips_dir.text(),
            "hotkey": hotkey,
            "auto_categorize": self._auto_categorize.isChecked(),
            "save_sound": sound,
            "save_sound_file": self._sound_file.text(),
        }
        self._result = config.normalize_config(raw)
        self.accept()

    def result_config(self) -> dict:
        return deepcopy(self._result)
