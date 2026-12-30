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
    QLineEdit,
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
        header.setFixedHeight(56)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(12, 8, 12, 8)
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


class _CategoryDialogBase(QDialog):
    """Shared frame/rows/error helpers for category create/rename dialogs."""

    def __init__(self, title: str, confirm_text: str, parent=None) -> None:
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setModal(True)
        self.setMinimumWidth(440)
        self.resize(460, 360)
        self._result = None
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
        heading = QLabel(title, header)
        heading.setObjectName("appHeaderTitle")
        hl.addWidget(heading)
        hl.addStretch(1)
        self._confirm_btn = QPushButton(confirm_text, header)
        self._confirm_btn.setObjectName("primaryButton")
        self._confirm_btn.clicked.connect(self._on_accept)
        hl.addWidget(self._confirm_btn)
        root.addWidget(header)
        body = QWidget(self)
        body.setObjectName("transparentPane")
        self._body = QVBoxLayout(body)
        self._body.setContentsMargins(20, 16, 20, 18)
        self._body.setSpacing(10)
        root.addWidget(body, 1)
        self._rows = QVBoxLayout()
        self._rows.setContentsMargins(0, 4, 0, 0)
        self._rows.setSpacing(0)
        self._body.addLayout(self._rows)
        self._error_label = QLabel("", body)
        self._error_label.setObjectName("dialogError")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)

    def _add_row(self, title: str, control: QWidget) -> QFrame:
        row = QFrame(self)
        row.setObjectName("settingsRow")
        row.setProperty("last", "false")
        rl = QHBoxLayout(row)
        rl.setContentsMargins(8, 10, 8, 10)
        rl.setSpacing(12)
        label = QLabel(title, row)
        label.setObjectName("rowTitle")
        rl.addWidget(label, 1)
        rl.addWidget(control, 0, Qt.AlignmentFlag.AlignVCenter)
        self._rows.addWidget(row)
        return row

    def _finish_rows(self) -> None:
        for index in range(self._rows.count() - 1, -1, -1):
            widget = self._rows.itemAt(index).widget()
            if isinstance(widget, QFrame):
                theme.set_dynamic_property(widget, "last", "true")
                break

    def _add_hint(self, text: str) -> None:
        hint = QLabel(text, self)
        hint.setObjectName("dialogHint")
        hint.setWordWrap(True)
        self._body.addWidget(hint)
        self._body.addWidget(self._error_label)
        self._body.addStretch(1)

    def _show_error(self, message: str) -> None:
        self._error_label.setText(str(message))
        self._error_label.setVisible(True)

    def _name_edit(self, initial: str = "") -> QLineEdit:
        edit = QLineEdit(initial, self)
        edit.setMinimumWidth(240)
        edit.setMaxLength(120)
        edit.returnPressed.connect(self._on_accept)
        return edit

    def _color_combo(self, current: str = "blue") -> QComboBox:
        combo = QComboBox(self)
        for key, label, hex_color in library.category_colors():
            combo.addItem(_color_icon(hex_color), label, key)
        index = combo.findData(current)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.setFixedWidth(180)
        return combo

    def _icon_combo(self, current: str = "folder") -> QComboBox:
        combo = QComboBox(self)
        for key, label, _icon_name in library.category_icons():
            combo.addItem(label, key)
        index = combo.findData(current)
        combo.setCurrentIndex(index if index >= 0 else 0)
        combo.setFixedWidth(180)
        return combo

    def _on_accept(self) -> None:
        raise NotImplementedError


class NewCategoryDialog(_CategoryDialogBase):
    def __init__(self, existing_names=(), parent=None) -> None:
        super().__init__("New category", "Create", parent)
        self._existing_names = set(existing_names or ())
        self._name = self._name_edit("")
        self._color = self._color_combo("blue")
        self._icon = self._icon_combo("folder")
        self._add_row("Category name", self._name)
        self._add_row("Color", self._color)
        self._add_row("Icon", self._icon)
        self._finish_rows()
        self._add_hint(
            "Categories are folders inside clips/. After creating one, use "
            "Move, drag clips onto its chip, or use Style to change its "
            "color and icon."
        )
        self._name.setFocus()

    def _on_accept(self) -> None:
        try:
            cleaned = library.validate_category_name(self._name.text())
        except ValueError as exc:
            self._show_error(str(exc))
            self._name.setFocus()
            return
        if cleaned in self._existing_names:
            self._show_error(f"Category '{cleaned}' already exists")
            self._name.setFocus()
            return
        self._result = (
            cleaned,
            str(self._color.currentData() or "blue"),
            str(self._icon.currentData() or "folder"),
        )
        self.accept()

    def result_category(self) -> tuple[str, str, str] | None:
        return self._result


class RenameCategoryDialog(_CategoryDialogBase):
    def __init__(self, old_name: str, existing_names=(), parent=None) -> None:
        super().__init__("Rename category", "Rename", parent)
        self._existing_names = set(existing_names or ())
        self._old_name = str(old_name)
        self._name = self._name_edit(self._old_name)
        self._add_row("Category name", self._name)
        self._finish_rows()
        self._add_hint(
            "Clips inside this category stay in it; only the category name changes."
        )
        self._name.setFocus()
        self._name.selectAll()

    def _on_accept(self) -> None:
        try:
            cleaned = library.validate_category_name(self._name.text())
        except ValueError as exc:
            self._show_error(str(exc))
            self._name.setFocus()
            return
        if cleaned != self._old_name and cleaned in self._existing_names:
            self._show_error(f"Category '{cleaned}' already exists")
            self._name.setFocus()
            return
        self._result = cleaned
        self.accept()

    def result_name(self) -> str | None:
        return self._result
