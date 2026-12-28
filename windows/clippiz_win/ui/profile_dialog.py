"""Add/edit dialog for a Windows per-app profile."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QFrame,
    QLabel,
    QLineEdit,
    QMessageBox,
    QSpinBox,
    QVBoxLayout,
)

from .. import config
from . import theme


class ProfileDialog(QDialog):
    def __init__(
        self,
        profile: dict | None = None,
        categories: list[str] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("Edit app profile" if profile else "Add app profile")
        self.setMinimumWidth(460)
        self._result: dict | None = None
        source = deepcopy(profile) if isinstance(profile, dict) else {}

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(11)
        eyebrow = QLabel("APP PROFILE", self)
        eyebrow.setObjectName("eyebrow")
        layout.addWidget(eyebrow)
        heading = QLabel(
            "Edit profile" if profile else "New profile", self
        )
        heading.setObjectName("libraryTitle")
        layout.addWidget(heading)
        intro = QLabel(
            "Match a foreground process wildcard and/or window-title substring. "
            "Blank capture fields inherit the global settings.",
            self,
        )
        intro.setObjectName("dialogIntro")
        intro.setWordWrap(True)
        layout.addWidget(intro)

        card = QFrame(self)
        card.setObjectName("dialogCard")
        card_layout = QVBoxLayout(card)
        card_layout.setContentsMargins(14, 12, 14, 12)
        form = QFormLayout()
        form.setHorizontalSpacing(16)
        form.setVerticalSpacing(9)
        form.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        card_layout.addLayout(form)
        self.name_edit = QLineEdit(str(source.get("name") or ""), card)
        self.name_edit.setMaxLength(64)
        self.name_edit.setPlaceholderText("e.g. Valorant")
        form.addRow("Profile name:", self.name_edit)

        self.match_process_edit = QLineEdit(
            str(source.get("match_process") or ""), card
        )
        self.match_process_edit.setMaxLength(128)
        self.match_process_edit.setPlaceholderText(
            "e.g. VALORANT-Win64-Shipping.exe or *.exe"
        )
        form.addRow("Match process:", self.match_process_edit)

        self.match_title_edit = QLineEdit(
            str(source.get("match_title") or ""), card
        )
        self.match_title_edit.setMaxLength(256)
        self.match_title_edit.setPlaceholderText(
            "Optional case-insensitive title substring"
        )
        form.addRow("Match title contains:", self.match_title_edit)

        self.category_combo = QComboBox(card)
        self.category_combo.setEditable(True)
        self.category_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.category_combo.addItem("")
        for name in categories or []:
            self.category_combo.addItem(name)
        current_category = str(source.get("category") or "")
        if current_category:
            index = self.category_combo.findText(current_category)
            if index < 0:
                self.category_combo.addItem(current_category)
                index = self.category_combo.findText(current_category)
            self.category_combo.setCurrentIndex(index)
        else:
            self.category_combo.setCurrentIndex(0)
        self.category_combo.setToolTip(
            "Optional category for clips saved while this profile matches "
            "(leave blank to use auto-categorization)."
        )
        form.addRow("Category:", self.category_combo)

        self.buffer_seconds = QSpinBox(card)
        self.buffer_seconds.setRange(0, 600)
        self.buffer_seconds.setSuffix(" s")
        self.buffer_seconds.setSpecialValueText("Inherit")
        self.buffer_seconds.setValue(int(source.get("buffer_seconds") or 0))
        form.addRow("Buffer seconds:", self.buffer_seconds)

        self.capture_fps = QSpinBox(card)
        self.capture_fps.setRange(0, 120)
        self.capture_fps.setSuffix(" fps")
        self.capture_fps.setSpecialValueText("Inherit")
        self.capture_fps.setValue(int(source.get("capture_fps") or 0))
        form.addRow("Capture FPS:", self.capture_fps)

        self.capture_bitrate = QSpinBox(card)
        self.capture_bitrate.setRange(0, 100000)
        self.capture_bitrate.setSingleStep(500)
        self.capture_bitrate.setSuffix(" kbps")
        self.capture_bitrate.setSpecialValueText("Inherit")
        self.capture_bitrate.setValue(
            int(source.get("capture_bitrate_kbps") or 0)
        )
        form.addRow("Video bitrate:", self.capture_bitrate)

        self.audio_device = QLineEdit(
            str(source.get("capture_audio_device") or ""), card
        )
        self.audio_device.setMaxLength(260)
        self.audio_device.setPlaceholderText("Inherit (leave blank)")
        form.addRow("Desktop audio device:", self.audio_device)

        self.mic_device = QLineEdit(
            str(source.get("capture_mic_device") or ""), card
        )
        self.mic_device.setMaxLength(260)
        self.mic_device.setPlaceholderText("Inherit (leave blank)")
        form.addRow("Microphone device:", self.mic_device)
        layout.addWidget(card)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText("Save profile")
            ok_button.setObjectName("primary")
            theme.repolish(ok_button)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

    def _on_accept(self) -> None:
        try:
            profile = self._collect()
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid app profile", str(exc))
            return
        self._result = profile
        self.accept()

    def _collect(self) -> dict:
        name = self.name_edit.text().strip()
        if not name:
            raise ValueError("Profile name is required.")
        process = self.match_process_edit.text().strip()
        title = self.match_title_edit.text().strip()
        if not process and not title:
            raise ValueError(
                "Enter a process wildcard or a window-title match."
            )
        category = self.category_combo.currentText().strip()
        if category:
            cleaned_category = config._validate_profile_category(category)
            if cleaned_category != category:
                raise ValueError(
                    "Category name is invalid (max 48 chars, no path separators)."
                )
        buffer_seconds = int(self.buffer_seconds.value())
        if buffer_seconds and buffer_seconds < 5:
            raise ValueError("Buffer seconds must be 0 (inherit) or at least 5.")
        fps = int(self.capture_fps.value())
        if fps and fps < 15:
            raise ValueError("Capture FPS must be 0 (inherit) or at least 15.")
        bitrate = int(self.capture_bitrate.value())
        if bitrate and bitrate < 1000:
            raise ValueError(
                "Video bitrate must be 0 (inherit) or at least 1000 kbps."
            )
        raw = {
            "name": name,
            "match_process": process,
            "match_title": title,
            "category": category,
            "buffer_seconds": buffer_seconds or None,
            "capture_fps": fps or None,
            "capture_bitrate_kbps": bitrate or None,
            "capture_audio_device": self.audio_device.text().strip() or None,
            "capture_mic_device": self.mic_device.text().strip() or None,
        }
        normalized = config.normalize_app_profile(raw)
        if normalized is None:
            raise ValueError(
                "Enter a process wildcard or a window-title match."
            )
        return normalized

    def result_profile(self) -> dict | None:
        return deepcopy(self._result) if self._result is not None else None
