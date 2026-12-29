"""Category color/icon style dialog for the Windows Clippiz gallery."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from .. import library
from . import theme


def _color_icon(hex_color: str) -> QIcon:
    pixmap = QPixmap(18, 18)
    pixmap.fill(QColor(hex_color))
    return QIcon(pixmap)


class CategoryStyleDialog(QDialog):
    def __init__(
        self,
        category: str,
        current_color: str = "blue",
        current_icon: str = "folder",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.category = str(category)
        self._result: tuple[str, str] | None = None
        self.setObjectName("categoryStyleDialog")
        self.setWindowTitle(f"Style category — {self.category}")
        self.setMinimumWidth(440)
        self.resize(480, 360)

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
        title = QLabel("Category style", header)
        title.setObjectName("appHeaderTitle")
        hl.addWidget(title)
        hl.addStretch(1)
        save_btn = QPushButton("Save style", header)
        save_btn.setObjectName("primaryButton")
        save_btn.clicked.connect(self._on_accept)
        hl.addWidget(save_btn)
        root.addWidget(header)

        body = QWidget(self)
        body.setObjectName("transparentPane")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 16, 20, 18)
        bl.setSpacing(10)
        root.addWidget(body, 1)

        heading = QLabel(self.category, body)
        heading.setObjectName("dialogHeading")
        heading.setWordWrap(True)
        bl.addWidget(heading)
        intro = QLabel(
            "Choose the color and icon shown in the category selector and on "
            "clips in this category.",
            body,
        )
        intro.setObjectName("dialogIntro")
        intro.setWordWrap(True)
        bl.addWidget(intro)

        group_heading = QLabel("STYLE", body)
        group_heading.setObjectName("groupHeading")
        bl.addWidget(group_heading)

        rows = QVBoxLayout()
        rows.setContentsMargins(0, 4, 0, 0)
        rows.setSpacing(0)
        bl.addLayout(rows)

        def add_row(title_text: str, control: QWidget) -> QFrame:
            row = QFrame(body)
            row.setObjectName("settingsRow")
            row.setProperty("last", "false")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(8, 10, 8, 10)
            rl.setSpacing(12)
            label = QLabel(title_text, row)
            label.setObjectName("rowTitle")
            rl.addWidget(label, 1)
            rl.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
            rows.addWidget(row)
            return row

        self.color_combo = QComboBox(self)
        for key, label, hex_color in library.category_colors():
            self.color_combo.addItem(_color_icon(hex_color), label, key)
        color_index = self.color_combo.findData(current_color)
        self.color_combo.setCurrentIndex(color_index if color_index >= 0 else 0)
        self.color_combo.currentIndexChanged.connect(self._update_preview)
        self.color_combo.setFixedWidth(180)
        add_row("Color", self.color_combo)

        self.icon_combo = QComboBox(self)
        for key, label, _icon_name in library.category_icons():
            self.icon_combo.addItem(label, key)
        icon_index = self.icon_combo.findData(current_icon)
        self.icon_combo.setCurrentIndex(icon_index if icon_index >= 0 else 0)
        self.icon_combo.currentIndexChanged.connect(self._update_preview)
        self.icon_combo.setFixedWidth(180)
        add_row("Icon", self.icon_combo)

        self.preview_label = QLabel("", body)
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.preview_label.setMinimumHeight(40)
        add_row("Preview", self.preview_label)

        for index in range(rows.count() - 1, -1, -1):
            widget = rows.itemAt(index).widget()
            if isinstance(widget, QFrame):
                theme.set_dynamic_property(widget, "last", "true")
                break

        reset_btn = QPushButton("Reset to defaults", body)
        reset_btn.setObjectName("flatButton")
        reset_btn.clicked.connect(self._reset_defaults)
        bl.addWidget(reset_btn, 0, Qt.AlignmentFlag.AlignLeft)
        bl.addStretch(1)
        self._update_preview()

    def selected_color(self) -> str:
        data = self.color_combo.currentData()
        return str(data) if data else "blue"

    def selected_icon(self) -> str:
        data = self.icon_combo.currentData()
        return str(data) if data else "folder"

    def _reset_defaults(self) -> None:
        for combo, value in (
            (self.color_combo, "blue"),
            (self.icon_combo, "folder"),
        ):
            index = combo.findData(value)
            if index >= 0:
                combo.setCurrentIndex(index)

    def _update_preview(self, *_args) -> None:
        color = self.selected_color()
        icon = self.selected_icon()
        glyph = library.category_icon_glyph(icon)
        hex_color = library.category_color_hex(color)
        qcolor = QColor(hex_color)
        self.preview_label.setText(f"{glyph}  {self.category}")
        self.preview_label.setStyleSheet(
            f"color: {hex_color}; font-weight: 700; padding: 6px 16px;"
            f" border-radius: 12px; border: 1px solid {hex_color};"
            f" background-color: rgba({qcolor.red()}, {qcolor.green()}, "
            f"{qcolor.blue()}, 36);"
        )

    def _on_accept(self) -> None:
        self._result = (self.selected_color(), self.selected_icon())
        self.accept()

    def result_style(self) -> tuple[str, str] | None:
        return self._result
