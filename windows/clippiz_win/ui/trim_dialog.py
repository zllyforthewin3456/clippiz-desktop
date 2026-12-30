"""Trim range dialog for the Windows Clippiz gallery (Linux-style flat layout)."""
from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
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
        self.setObjectName("trimDialog")
        self.setWindowTitle(f"Trim clip — {self.clip_path.name}")
        self.setMinimumSize(500, 430)
        self.resize(560, 500)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame(self)
        header.setObjectName("dialogHeader")
        header.setFixedHeight(48)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(10, 6, 10, 6)
        hl.setSpacing(8)
        cancel = QPushButton("Cancel", header)
        cancel.setObjectName("flatButton")
        cancel.clicked.connect(self.reject)
        hl.addWidget(cancel)
        hl.addStretch(1)
        title = QLabel("Trim clip", header)
        title.setObjectName("appHeaderTitle")
        hl.addWidget(title)
        hl.addStretch(1)
        self._trim_btn = QPushButton("Trim clip", header)
        self._trim_btn.setObjectName("primaryButton")
        self._trim_btn.clicked.connect(self._on_accept)
        hl.addWidget(self._trim_btn)
        root.addWidget(header)

        self._error_label = QLabel("", self)
        self._error_label.setObjectName("dialogError")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        error_row = QHBoxLayout()
        error_row.setContentsMargins(22, 10, 22, 0)
        error_row.addWidget(self._error_label)
        root.addLayout(error_row)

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
        column.setMaximumWidth(540)
        column.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        col = QVBoxLayout(column)
        col.setContentsMargins(0, 0, 0, 0)
        col.setSpacing(8)
        outer.addWidget(column, 100)
        outer.addStretch(1)
        scroll.setWidget(inner)
        root.addWidget(scroll, 1)

        heading = QLabel(self.clip_path.name, column)
        heading.setObjectName("dialogHeading")
        heading.setWordWrap(True)
        col.addWidget(heading)
        intro = QLabel(
            "Trim saves a new MP4 next to the clip. The original clip is not changed.",
            column,
        )
        intro.setObjectName("dialogIntro")
        intro.setWordWrap(True)
        col.addWidget(intro)

        group_title = QLabel("RANGE", column)
        group_title.setObjectName("groupHeading")
        col.addWidget(group_title)
        group = QVBoxLayout()
        group.setContentsMargins(0, 4, 0, 0)
        group.setSpacing(0)
        col.addLayout(group)

        maximum = (
            float(duration)
            if duration is not None and float(duration) > 0
            else 86400.0
        )

        def add_row(title_text: str, subtitle: str, control: QWidget | None) -> QFrame:
            row = QFrame(self)
            row.setObjectName("settingsRow")
            row.setProperty("last", "false")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(8, 10, 8, 10)
            rl.setSpacing(12)
            left = QVBoxLayout()
            left.setContentsMargins(0, 0, 0, 0)
            left.setSpacing(2)
            label = QLabel(title_text, row)
            label.setObjectName("rowTitle")
            label.setWordWrap(True)
            left.addWidget(label)
            if subtitle:
                sub = QLabel(subtitle, row)
                sub.setObjectName("rowSubtitle")
                sub.setWordWrap(True)
                left.addWidget(sub)
            rl.addLayout(left, 1)
            if control is not None:
                rl.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
            group.addWidget(row)
            return row

        duration_text = (
            f"{float(duration):.2f} s"
            if duration is not None and float(duration) > 0
            else "unknown"
        )
        duration_label = QLabel(duration_text, self)
        duration_label.setObjectName("rowValue")
        add_row("Clip duration", "Length reported by the media probe.", duration_label)

        self._start = QDoubleSpinBox(self)
        self._start.setDecimals(2)
        self._start.setSingleStep(0.5)
        self._start.setRange(0.0, maximum)
        self._start.setSuffix(" s")
        self._start.setValue(0.0)
        self._start.setFixedWidth(130)
        self._start.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.PlusMinus)
        add_row("Start", "Start offset in seconds.", self._start)

        self._end = QDoubleSpinBox(self)
        self._end.setDecimals(2)
        self._end.setSingleStep(0.5)
        self._end.setRange(0.0, maximum)
        self._end.setSuffix(" s")
        self._end.setValue(maximum if duration else min(5.0, maximum))
        self._end.setFixedWidth(130)
        self._end.setButtonSymbols(QAbstractSpinBox.ButtonSymbols.PlusMinus)
        add_row("End", "End offset in seconds.", self._end)

        try:
            output = library.trim_output_name(self.clip_path)
        except Exception:
            output = f"{self.clip_path.stem}-trimmed.mp4"
        self._output_label = QLabel(output, self)
        self._output_label.setObjectName("rowValue")
        self._output_label.setWordWrap(True)
        self._output_label.setToolTip(output)
        add_row("Output file", "Saved next to the original clip.", self._output_label)

        self._length_label = QLabel("", self)
        self._length_label.setObjectName("rowValue")
        add_row("Trimmed length", "", self._length_label)

        for index in range(group.count() - 1, -1, -1):
            widget = group.itemAt(index).widget()
            if isinstance(widget, QFrame):
                theme.set_dynamic_property(widget, "last", "true")
                break

        self._start.valueChanged.connect(self._update_length)
        self._end.valueChanged.connect(self._update_length)
        self._update_length()

    @property
    def output_name(self) -> str:
        return self._output_label.text()

    def _update_length(self, *_args) -> None:
        length = self._end.value() - self._start.value()
        self._length_label.setText(f"{max(0.0, length):.2f} s")

    def _show_error(self, message: str) -> None:
        self._error_label.setText(str(message))
        self._error_label.setVisible(bool(message))

    def _on_accept(self) -> None:
        try:
            self._range = library.validate_trim_range(
                self._start.value(), self._end.value(), self.duration
            )
        except Exception as exc:
            self._show_error(str(exc))
            return
        self._show_error("")
        self.accept()

    def result_range(self) -> tuple[float, float] | None:
        return self._range
