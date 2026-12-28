"""Trim range dialog for the Windows Clippiz gallery."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QLabel,
    QMessageBox,
    QVBoxLayout,
)

from .. import library
from . import theme


class TrimDialog(QDialog):
    def __init__(
        self,
        clip_path: Path,
        duration: Optional[float] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.clip_path = Path(clip_path)
        self.duration = duration
        self._range: tuple[float, float] | None = None
        self.setWindowTitle(f"Trim clip — {self.clip_path.name}")
        self.setMinimumWidth(420)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(11)
        eyebrow = QLabel("FRAME-ACCURATE TRIM", self)
        eyebrow.setObjectName("eyebrow")
        layout.addWidget(eyebrow)
        heading = QLabel("Trim clip", self)
        heading.setObjectName("libraryTitle")
        layout.addWidget(heading)
        filename = QLabel(self.clip_path.name, self)
        filename.setObjectName("subtitle")
        filename.setWordWrap(True)
        layout.addWidget(filename)
        intro = QLabel(
            "Trim saves a new MP4 next to the clip. The original clip is not "
            "changed.",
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
        duration_text = (
            f"{float(duration):.2f} s"
            if duration is not None and float(duration) > 0
            else "unknown"
        )
        form.addRow("Clip duration:", QLabel(duration_text, card))

        maximum = (
            float(duration)
            if duration is not None and float(duration) > 0
            else 86400.0
        )
        self._start = QDoubleSpinBox(card)
        self._start.setDecimals(2)
        self._start.setSingleStep(0.5)
        self._start.setRange(0.0, maximum)
        self._start.setSuffix(" s")
        self._start.setValue(0.0)
        form.addRow("Start:", self._start)

        self._end = QDoubleSpinBox(card)
        self._end.setDecimals(2)
        self._end.setSingleStep(0.5)
        self._end.setRange(0.0, maximum)
        self._end.setSuffix(" s")
        self._end.setValue(maximum if duration else min(5.0, maximum))
        form.addRow("End:", self._end)

        try:
            output = library.trim_output_name(self.clip_path)
        except Exception:
            output = f"{self.clip_path.stem}-trimmed.mp4"
        self._output_label = QLabel(output, card)
        self._output_label.setObjectName("dialogHint")
        self._output_label.setWordWrap(True)
        form.addRow("Output file:", self._output_label)

        self._length_label = QLabel("", card)
        form.addRow("Trimmed length:", self._length_label)
        layout.addWidget(card)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        ok_button = buttons.button(QDialogButtonBox.StandardButton.Ok)
        if ok_button is not None:
            ok_button.setText("Trim clip")
            ok_button.setObjectName("primary")
            theme.repolish(ok_button)
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self._start.valueChanged.connect(self._update_length)
        self._end.valueChanged.connect(self._update_length)
        self._update_length()

    @property
    def output_name(self) -> str:
        return self._output_label.text()

    def _update_length(self, *_args) -> None:
        length = self._end.value() - self._start.value()
        self._length_label.setText(f"{max(0.0, length):.2f} s")

    def _on_accept(self) -> None:
        try:
            self._range = library.validate_trim_range(
                self._start.value(), self._end.value(), self.duration
            )
        except Exception as exc:
            QMessageBox.warning(self, "Invalid trim range", str(exc))
            return
        self.accept()

    def result_range(self) -> tuple[float, float] | None:
        return self._range
