"""Add/edit dialog for a Windows per-app profile (Linux-style flat layout)."""
from __future__ import annotations

from copy import deepcopy

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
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
        self.setObjectName("profileDialog")
        editing = profile is not None
        self.setWindowTitle("Edit app profile" if editing else "Add app profile")
        self.setMinimumSize(560, 540)
        self.resize(660, 700)
        self._result: dict | None = None
        source = deepcopy(profile) if isinstance(profile, dict) else {}

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame(self)
        header.setObjectName("dialogHeader")
        header.setFixedHeight(56)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 8, 12, 8)
        hl.setSpacing(8)
        cancel = QPushButton("Cancel", header)
        cancel.setObjectName("flatButton")
        cancel.clicked.connect(self.reject)
        hl.addWidget(cancel)
        hl.addStretch(1)
        title = QLabel("Edit app profile" if editing else "Add app profile", header)
        title.setObjectName("appHeaderTitle")
        hl.addWidget(title)
        hl.addStretch(1)
        save_btn = QPushButton("Save profile", header)
        save_btn.setObjectName("primaryButton")
        save_btn.clicked.connect(self._on_accept)
        hl.addWidget(save_btn)
        root.addWidget(header)

        self._error_label = QLabel("", self)
        self._error_label.setObjectName("dialogError")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        error_wrap = QHBoxLayout()
        error_wrap.setContentsMargins(22, 10, 22, 0)
        error_wrap.addWidget(self._error_label)
        root.addLayout(error_wrap)

        scroll = QScrollArea(self)
        scroll.setObjectName("settingsScroll")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        inner = QWidget(scroll)
        inner.setObjectName("transparentPane")
        outer = QHBoxLayout(inner)
        outer.setContentsMargins(22, 14, 22, 22)
        outer.addStretch(1)
        column = QWidget(inner)
        column.setObjectName("transparentPane")
        column.setMaximumWidth(660)
        column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        col = QVBoxLayout(column)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(20)
        outer.addWidget(column, 100)
        outer.addStretch(1)
        scroll.setWidget(inner)
        root.addWidget(scroll, 1)

        def add_group(title: str, description: str = "") -> QVBoxLayout:
            group = QWidget(self)
            group.setObjectName("transparentPane")
            gl = QVBoxLayout(group)
            gl.setContentsMargins(0, 0, 0, 0)
            gl.setSpacing(6)
            heading = QLabel(title.upper(), group)
            heading.setObjectName("groupHeading")
            gl.addWidget(heading)
            if description:
                desc = QLabel(description, group)
                desc.setObjectName("groupDescription")
                desc.setWordWrap(True)
                gl.addWidget(desc)
            rows = QVBoxLayout()
            rows.setContentsMargins(0, 4, 0, 0)
            rows.setSpacing(0)
            gl.addLayout(rows)
            col.addWidget(group)
            return rows

        def add_row(rows: QVBoxLayout, title: str, subtitle: str, control: QWidget) -> QFrame:
            row = QFrame(self)
            row.setObjectName("settingsRow")
            row.setProperty("last", "false")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(8, 9, 8, 9)
            rl.setSpacing(12)
            left = QVBoxLayout()
            left.setContentsMargins(0, 0, 0, 0)
            left.setSpacing(2)
            title_label = QLabel(title, row)
            title_label.setObjectName("rowTitle")
            title_label.setWordWrap(True)
            left.addWidget(title_label)
            if subtitle:
                sub = QLabel(subtitle, row)
                sub.setObjectName("rowSubtitle")
                sub.setWordWrap(True)
                left.addWidget(sub)
            rl.addLayout(left, 1)
            rl.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
            rows.addWidget(row)
            return row

        def finish(rows: QVBoxLayout) -> None:
            for index in range(rows.count() - 1, -1, -1):
                widget = rows.itemAt(index).widget()
                if isinstance(widget, QFrame):
                    theme.set_dynamic_property(widget, "last", "true")
                    break

        def line_edit(value: str, placeholder: str, width: int = 220) -> QLineEdit:
            edit = QLineEdit(value, self)
            edit.setPlaceholderText(placeholder)
            edit.setFixedWidth(width)
            return edit

        match_rows = add_group(
            "Match",
            "Case-insensitive. Process matches a basename wildcard (* allowed); "
            "title matches part of the window title. At least one is required.",
        )
        self.name_edit = line_edit(str(source.get("name") or ""), "Profile name (optional)")
        self.name_edit.setMaxLength(64)
        add_row(match_rows, "Profile name", "Optional; derived from the matcher when empty.", self.name_edit)

        self.match_process_edit = line_edit(
            str(source.get("match_process") or ""),
            "e.g. game.exe or *.exe",
        )
        self.match_process_edit.setMaxLength(128)
        add_row(
            match_rows,
            "Match process",
            "Base executable name with optional * wildcards.",
            self.match_process_edit,
        )

        self.match_title_edit = line_edit(
            str(source.get("match_title") or ""),
            "Optional case-insensitive title substring",
            230,
        )
        self.match_title_edit.setMaxLength(256)
        add_row(
            match_rows,
            "Match title contains",
            "Part of the foreground window title.",
            self.match_title_edit,
        )

        self.category_combo = QComboBox(self)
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
        self.category_combo.setFixedWidth(220)
        self.category_combo.setToolTip(
            "Optional category for clips saved while this profile matches "
            "(leave blank to use auto-categorization)."
        )
        add_row(
            match_rows,
            "Category override",
            "Optional category for clips saved while this profile matches.",
            self.category_combo,
        )
        finish(match_rows)

        override_rows = add_group(
            "Overrides",
            "0 or Use global inherits the main setting from the other tabs.",
        )

        self.buffer_seconds = QSpinBox(self)
        self.buffer_seconds.setRange(0, 600)
        self.buffer_seconds.setSingleStep(5)
        self.buffer_seconds.setSuffix(" s")
        self.buffer_seconds.setSpecialValueText("Inherit")
        self.buffer_seconds.setFixedWidth(156)
        self.buffer_seconds.setValue(int(source.get("buffer_seconds") or 0))
        add_row(override_rows, "Replay buffer override", "0 = use global buffer length.", self.buffer_seconds)

        self.capture_fps = QSpinBox(self)
        self.capture_fps.setRange(0, 120)
        self.capture_fps.setSuffix(" fps")
        self.capture_fps.setSpecialValueText("Inherit")
        self.capture_fps.setFixedWidth(156)
        self.capture_fps.setValue(int(source.get("capture_fps") or 0))
        add_row(override_rows, "Capture FPS override", "0 = use global FPS.", self.capture_fps)

        self.capture_bitrate = QSpinBox(self)
        self.capture_bitrate.setRange(0, 100000)
        self.capture_bitrate.setSingleStep(500)
        self.capture_bitrate.setSuffix(" kbps")
        self.capture_bitrate.setSpecialValueText("Inherit")
        self.capture_bitrate.setFixedWidth(164)
        self.capture_bitrate.setValue(int(source.get("capture_bitrate_kbps") or 0))
        add_row(
            override_rows,
            "Bitrate override",
            "Kilobits per second; 0 = use global bitrate.",
            self.capture_bitrate,
        )

        self.encoder_combo = QComboBox(self)
        self.encoder_combo.addItem("Use global encoder", None)
        self.encoder_combo.addItem("CPU — H.264 (FFmpeg libx264)", "cpu-h264")
        idx = self.encoder_combo.findData(source.get("capture_encoder"))
        self.encoder_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.encoder_combo.setFixedWidth(200)
        self.encoder_row = add_row(override_rows, "Encoder override", "", self.encoder_combo)
        self.encoder_row.setVisible(False)

        self.quality_combo = QComboBox(self)
        self.quality_combo.addItem("Use global quality", None)
        for quality in config.CAPTURE_QUALITY_CHOICES:
            self.quality_combo.addItem(
                config.CAPTURE_QUALITY_LABELS.get(quality, quality.title()), quality
            )
        idx = self.quality_combo.findData(source.get("capture_quality"))
        self.quality_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.quality_combo.setFixedWidth(180)
        add_row(override_rows, "Quality override", "Used when rate control is Auto.", self.quality_combo)

        self.rate_mode_combo = QComboBox(self)
        self.rate_mode_combo.addItem("Use global rate control", None)
        self.rate_mode_combo.addItem("Auto — constant quality", "auto")
        self.rate_mode_combo.addItem("CBR — constant bitrate", "cbr")
        idx = self.rate_mode_combo.findData(source.get("capture_rate_mode"))
        self.rate_mode_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.rate_mode_combo.setFixedWidth(200)
        add_row(override_rows, "Rate control override", "", self.rate_mode_combo)

        def tri_combo(value, inherits: str = "Use global setting") -> QComboBox:
            combo = QComboBox(self)
            combo.addItem(inherits, None)
            combo.addItem("On", True)
            combo.addItem("Off", False)
            if value is None:
                combo.setCurrentIndex(0)
            elif bool(value):
                combo.setCurrentIndex(1)
            else:
                combo.setCurrentIndex(2)
            combo.setFixedWidth(170)
            return combo

        self.cursor_combo = tri_combo(source.get("record_cursor"), "Use global setting")
        add_row(override_rows, "Record cursor override", "", self.cursor_combo)

        self.audio_output_combo = tri_combo(source.get("audio_output"))
        self.audio_output_row = add_row(
            override_rows, "Desktop audio override", "", self.audio_output_combo
        )
        self.audio_mic_combo = tri_combo(source.get("audio_mic"))
        self.audio_mic_row = add_row(
            override_rows, "Microphone override", "", self.audio_mic_combo
        )

        self.audio_device = line_edit(
            str(source.get("capture_audio_device") or ""),
            "Inherit (leave blank)",
            220,
        )
        self.audio_device.setMaxLength(260)
        self.audio_output_device_row = add_row(
            override_rows,
            "Desktop audio device override",
            "Leave blank to inherit the global device.",
            self.audio_device,
        )

        self.mic_device = line_edit(
            str(source.get("capture_mic_device") or ""),
            "Inherit (leave blank)",
            220,
        )
        self.mic_device.setMaxLength(260)
        self.audio_mic_device_row = add_row(
            override_rows,
            "Microphone device override",
            "Leave blank to inherit the global device.",
            self.mic_device,
        )
        finish(override_rows)

        # Keep legacy OBS-only fields invisible but present for profiles that
        # were authored on Linux or carry future override keys.
        self._audio_device = self.audio_device
        self._mic_device = self.mic_device

        self._error_label.setText("")
        self._sync_controls()

    def _sync_controls(self, *_args) -> None:
        pass

    def _show_error(self, message: str) -> None:
        self._error_label.setText(str(message))
        self._error_label.setVisible(bool(message))

    def _on_accept(self) -> None:
        try:
            profile = self._collect()
        except ValueError as exc:
            self._show_error(str(exc))
            return
        self._show_error("")
        self._result = profile
        self.accept()

    def _collect(self) -> dict:
        name = self.name_edit.text().strip()
        process = self.match_process_edit.text().strip()
        title = self.match_title_edit.text().strip()
        if not process and not title:
            raise ValueError("Enter a process wildcard or a window-title match.")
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
            "capture_encoder": self.encoder_combo.currentData(),
            "capture_quality": self.quality_combo.currentData(),
            "capture_rate_mode": self.rate_mode_combo.currentData(),
            "record_cursor": self.cursor_combo.currentData(),
            "audio_output": self.audio_output_combo.currentData(),
            "audio_mic": self.audio_mic_combo.currentData(),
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
