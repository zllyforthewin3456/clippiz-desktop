"""Rename-clip dialog with Linux-style inline validation."""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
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


class RenameClipDialog(QDialog):
    def __init__(
        self,
        clip_name: str,
        *,
        checker: Optional[Callable[[str], tuple[bool, str]]] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._clip_name = str(clip_name)
        self._checker = checker
        self._result: Optional[str] = None
        self.setObjectName("renameClipDialog")
        self.setWindowTitle("Rename clip")
        self.setModal(True)
        self.setMinimumWidth(460)
        self.resize(470, 300)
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
        heading = QLabel("Rename clip", header)
        heading.setObjectName("appHeaderTitle")
        hl.addWidget(heading)
        hl.addStretch(1)
        self._rename_btn = QPushButton("Rename", header)
        self._rename_btn.setObjectName("primaryButton")
        self._rename_btn.clicked.connect(self._on_accept)
        hl.addWidget(self._rename_btn)
        root.addWidget(header)

        body = QWidget(self)
        body.setObjectName("transparentPane")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 16, 20, 18)
        bl.setSpacing(10)
        root.addWidget(body, 1)

        row = QFrame(body)
        row.setObjectName("settingsRow")
        theme.set_dynamic_property(row, "last", "true")
        rl = QHBoxLayout(row)
        rl.setContentsMargins(8, 10, 8, 10)
        rl.setSpacing(12)
        label = QLabel("Clip filename", row)
        label.setObjectName("rowTitle")
        rl.addWidget(label, 1)
        self._name_edit = QLineEdit(self._clip_name, row)
        self._name_edit.setMinimumWidth(240)
        self._name_edit.setMaxLength(240)
        self._name_edit.returnPressed.connect(self._on_accept)
        rl.addWidget(self._name_edit, 0, Qt.AlignmentFlag.AlignVCenter)
        bl.addWidget(row)

        extensions = ", ".join(sorted(library.VIDEO_EXTENSIONS))
        hint = QLabel(
            "The clip stays in the same category folder. Supported extensions: "
            + extensions,
            body,
        )
        hint.setObjectName("dialogHint")
        hint.setWordWrap(True)
        bl.addWidget(hint)
        self._error_label = QLabel("", body)
        self._error_label.setObjectName("dialogError")
        self._error_label.setWordWrap(True)
        self._error_label.setVisible(False)
        bl.addWidget(self._error_label)
        bl.addStretch(1)
        self._name_edit.setFocus()
        self._name_edit.selectAll()

    def _show_error(self, message: str) -> None:
        self._error_label.setText(str(message))
        self._error_label.setVisible(True)
        self._name_edit.setFocus()

    def _on_accept(self) -> None:
        try:
            cleaned = library.normalize_clip_filename(
                self._name_edit.text(), self._clip_name
            )
        except ValueError as exc:
            self._show_error(str(exc))
            return
        if callable(self._checker):
            try:
                ok, error = self._checker(cleaned)
            except Exception as exc:  # noqa: BLE001 - show validation failure
                ok, error = False, str(exc)
            if not ok:
                self._show_error(error or "Could not rename clip")
                return
        self._result = cleaned
        self.accept()

    def result_name(self) -> Optional[str]:
        return self._result
