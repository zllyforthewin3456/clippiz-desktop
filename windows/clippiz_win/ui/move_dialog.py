"""Linux-style move-to-category picker dialogs."""
from __future__ import annotations

from typing import Iterable, Sequence

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from . import theme


class _MoveRow(QPushButton):
    def __init__(
        self,
        title: str,
        subtitle: str,
        value: str,
        *,
        enabled: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.value = value
        self.setObjectName("moveRow")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setEnabled(enabled)
        self.setMinimumHeight(52)
        self.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )
        layout = QHBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)
        text_col = QVBoxLayout()
        text_col.setContentsMargins(0, 0, 0, 0)
        text_col.setSpacing(2)
        title_label = QLabel(title, self)
        title_label.setObjectName("rowTitle")
        text_col.addWidget(title_label)
        subtitle_label = QLabel(subtitle, self)
        subtitle_label.setObjectName("rowSubtitle")
        subtitle_label.setWordWrap(True)
        text_col.addWidget(subtitle_label)
        layout.addLayout(text_col, 1)
        arrow = QLabel("›" if enabled else "", self)
        arrow.setObjectName("moveArrow")
        layout.addWidget(arrow, 0, Qt.AlignmentFlag.AlignVCenter)
        for widget in (title_label, subtitle_label, arrow):
            widget.setAttribute(
                Qt.WidgetAttribute.WA_TransparentForMouseEvents, True
            )


class MoveTargetDialog(QDialog):
    """List of destination categories; clicking a row chooses immediately."""

    NEW_CATEGORY = "__new_category__"

    def __init__(
        self,
        heading: str,
        description: str,
        destinations: Sequence[tuple[str, str, bool]],
        *,
        allow_new: bool = False,
        new_subtitle: str = "Create a category and move this clip into it",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._result: str | None = None
        self.setObjectName("moveDialog")
        self.setWindowTitle(heading)
        self.setModal(True)
        self.resize(460, 560)
        self.setMinimumWidth(420)

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame(self)
        header.setObjectName("dialogHeader")
        header.setFixedHeight(56)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 8, 12, 8)
        close = QPushButton("Close", header)
        close.setObjectName("flatButton")
        close.clicked.connect(self.reject)
        hl.addWidget(close)
        hl.addStretch(1)
        title = QLabel(heading, header)
        title.setObjectName("appHeaderTitle")
        hl.addWidget(title)
        hl.addStretch(1)
        root.addWidget(header)

        body = QWidget(self)
        body.setObjectName("transparentPane")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(18, 14, 18, 18)
        bl.setSpacing(8)
        root.addWidget(body, 1)

        heading_label = QLabel(heading, body)
        heading_label.setObjectName("dialogHeading")
        heading_label.setWordWrap(True)
        bl.addWidget(heading_label)
        if description:
            desc_label = QLabel(description, body)
            desc_label.setObjectName("dialogIntro")
            desc_label.setWordWrap(True)
            bl.addWidget(desc_label)

        scroll = QScrollArea(body)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        inner = QWidget(scroll)
        inner.setObjectName("transparentPane")
        rows = QVBoxLayout(inner)
        rows.setContentsMargins(0, 4, 0, 0)
        rows.setSpacing(4)
        for label, value, enabled in destinations:
            subtitle = "Current category" if not enabled else "Move here"
            row = _MoveRow(label, subtitle, value, enabled=enabled, parent=inner)
            row.clicked.connect(
                lambda _checked=False, target=value: self._choose(target)
            )
            rows.addWidget(row)
        if allow_new:
            row = _MoveRow(
                "New category…",
                new_subtitle,
                self.NEW_CATEGORY,
                parent=inner,
            )
            row.clicked.connect(
                lambda _checked=False: self._choose(self.NEW_CATEGORY)
            )
            rows.addWidget(row)
        rows.addStretch(1)
        scroll.setWidget(inner)
        bl.addWidget(scroll, 1)

    def _choose(self, value: str) -> None:
        self._result = value
        self.accept()

    def result_target(self) -> str | None:
        return self._result
