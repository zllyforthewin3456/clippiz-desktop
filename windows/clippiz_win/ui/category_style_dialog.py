"""Category color/icon style dialog for the Windows Clippiz gallery."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QIcon, QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from .. import library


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
        self.setWindowTitle(f"Style category — {self.category}")
        self.setMinimumWidth(380)

        layout = QVBoxLayout(self)
        intro = QLabel(
            "Choose the color and icon shown in the category selector and on "
            "clips in this category.",
            self,
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.color_combo = QComboBox(self)
        colors = list(library.category_colors())
        self._color_keys: list[str] = []
        for key, label, hex_color in colors:
            self._color_keys.append(key)
            self.color_combo.addItem(_color_icon(hex_color), label, key)
        color_index = self.color_combo.findData(current_color)
        self.color_combo.setCurrentIndex(color_index if color_index >= 0 else 0)
        self.color_combo.currentIndexChanged.connect(self._update_preview)
        form.addRow("Color:", self.color_combo)

        self.icon_combo = QComboBox(self)
        icons = list(library.category_icons())
        self._icon_keys: list[str] = []
        for key, label, _icon_name in icons:
            self._icon_keys.append(key)
            self.icon_combo.addItem(label, key)
        icon_index = self.icon_combo.findData(current_icon)
        self.icon_combo.setCurrentIndex(icon_index if icon_index >= 0 else 0)
        self.icon_combo.currentIndexChanged.connect(self._update_preview)
        form.addRow("Icon:", self.icon_combo)
        layout.addLayout(form)

        preview_row = QHBoxLayout()
        preview_row.addWidget(QLabel("Preview:", self))
        self.preview_label = QLabel("", self)
        self.preview_label.setAlignment(Qt.AlignmentFlag.AlignLeft)
        preview_row.addWidget(self.preview_label, 1)
        layout.addLayout(preview_row)

        reset_btn = QPushButton("Reset to defaults", self)
        reset_btn.clicked.connect(self._reset_defaults)
        layout.addWidget(reset_btn)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save
            | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        buttons.accepted.connect(self._on_accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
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
        self.preview_label.setText(f"{glyph} {self.category}")
        self.preview_label.setStyleSheet(
            f"color: {hex_color}; font-weight: 700; padding: 2px 6px;"
        )

    def _on_accept(self) -> None:
        self._result = (self.selected_color(), self.selected_icon())
        self.accept()

    def result_style(self) -> tuple[str, str] | None:
        return self._result
