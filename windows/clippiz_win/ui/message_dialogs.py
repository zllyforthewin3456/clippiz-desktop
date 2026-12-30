"""Linux-style Qt replacements for QInputDialog/QMessageBox on Windows.

The static API mirrors the Qt helpers used by the gallery so callers and tests
can keep the same signatures while getting flat, rounded dark-slate dialogs
instead of native-looking platform message boxes.
"""
from __future__ import annotations

from typing import Any, Iterable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox as _QtMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import theme


class _AlertDialog(QDialog):
    def __init__(
        self,
        parent,
        title: str,
        message: str,
        *,
        confirm_text: str = "OK",
        cancel_text: str = "Cancel",
        show_cancel: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("alertDialog")
        self.setWindowTitle(str(title or theme.active_app_name()))
        self.setModal(True)
        self.setMinimumWidth(400)
        self.setMaximumWidth(540)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        header = QFrame(self)
        header.setObjectName("dialogHeader")
        header.setFixedHeight(56)
        hl = QHBoxLayout(header)
        hl.setContentsMargins(14, 8, 14, 8)
        title_label = QLabel(str(title or theme.active_app_name()), header)
        title_label.setObjectName("appHeaderTitle")
        hl.addWidget(title_label, 1)
        root.addWidget(header)

        body = QWidget(self)
        body.setObjectName("transparentPane")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 16, 20, 16)
        bl.setSpacing(16)
        text = QLabel(str(message or ""), body)
        text.setObjectName("dialogHint")
        text.setWordWrap(True)
        text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        bl.addWidget(text)
        buttons = QHBoxLayout()
        buttons.setSpacing(8)
        buttons.addStretch(1)
        cancel_btn = None
        if show_cancel:
            cancel_btn = QPushButton(cancel_text, body)
            cancel_btn.setMinimumWidth(84)
            cancel_btn.clicked.connect(self.reject)
            buttons.addWidget(cancel_btn)
        confirm = QPushButton(confirm_text, body)
        confirm.setObjectName("primaryButton")
        confirm.setMinimumWidth(84)
        confirm.clicked.connect(self.accept)
        buttons.addWidget(confirm)
        if cancel_btn is not None:
            # Default to the safe choice for destructive confirmations.
            cancel_btn.setDefault(True)
            cancel_btn.setAutoDefault(True)
            confirm.setAutoDefault(False)
        else:
            confirm.setDefault(True)
        bl.addLayout(buttons)
        root.addWidget(body)


class QMessageBox:
    StandardButton = _QtMessageBox.StandardButton

    @classmethod
    def warning(cls, parent, title: str, message: str, *args: Any, **kwargs: Any):
        dialog = _AlertDialog(parent, title, message, confirm_text="OK")
        dialog.exec()
        return cls.StandardButton.Ok

    @classmethod
    def question(
        cls,
        parent,
        title: str,
        message: str,
        buttons=None,
        defaultButton=None,
    ):
        label = "Confirm"
        lower = str(title or "").lower()
        if "delete" in lower:
            label = "Delete"
        elif "merge" in lower:
            label = "Merge"
        dialog = _AlertDialog(
            parent,
            title,
            message,
            confirm_text=label,
            show_cancel=True,
        )
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return cls.StandardButton.Yes if accepted else cls.StandardButton.No

    @classmethod
    def information(cls, parent, title: str, message: str, *args: Any, **kwargs: Any):
        return cls.warning(parent, title, message)


class _InputDialog(QDialog):
    def __init__(
        self,
        parent,
        title: str,
        label: str,
        *,
        initial_text: str = "",
        items: Iterable[Any] | None = None,
        current: int = 0,
        editable: bool = False,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("inputDialog")
        self.setWindowTitle(str(title or theme.active_app_name()))
        self.setModal(True)
        self.setMinimumWidth(440)
        self._value = ""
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
        heading = QLabel(str(title or theme.active_app_name()), header)
        heading.setObjectName("appHeaderTitle")
        hl.addWidget(heading)
        hl.addStretch(1)
        ok = QPushButton("OK", header)
        ok.setObjectName("primaryButton")
        ok.clicked.connect(self._accept)
        hl.addWidget(ok)
        root.addWidget(header)

        body = QWidget(self)
        body.setObjectName("transparentPane")
        bl = QVBoxLayout(body)
        bl.setContentsMargins(20, 16, 20, 18)
        bl.setSpacing(10)
        prompt = QLabel(str(label or ""), body)
        prompt.setObjectName("dialogHeading")
        prompt.setWordWrap(True)
        bl.addWidget(prompt)

        self._combo: QComboBox | None = None
        self._edit: QLineEdit | None = None
        if items is not None:
            combo = QComboBox(body)
            combo.setEditable(bool(editable))
            combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
            for item in items:
                combo.addItem(str(item))
            if combo.count():
                combo.setCurrentIndex(max(0, min(int(current), combo.count() - 1)))
            if initial_text:
                combo.setEditText(str(initial_text))
            self._combo = combo
            self._edit = combo.lineEdit() if editable else None
            bl.addWidget(combo)
            if self._edit is not None:
                self._edit.returnPressed.connect(self._accept)
        else:
            edit = QLineEdit(str(initial_text or ""), body)
            edit.selectAll()
            edit.returnPressed.connect(self._accept)
            self._edit = edit
            bl.addWidget(edit)
        root.addWidget(body)

    def _accept(self) -> None:
        if self._combo is not None:
            self._value = self._combo.currentText()
        elif self._edit is not None:
            self._value = self._edit.text()
        self.accept()

    def value(self) -> str:
        return self._value

    def showEvent(self, event) -> None:  # noqa: N802 (Qt API)
        super().showEvent(event)
        if self._edit is not None:
            self._edit.setFocus()
            self._edit.selectAll()


class QInputDialog:
    @staticmethod
    def getText(
        parent,
        title: str,
        label: str,
        echo: Any = None,
        text: str = "",
        flags: Any = None,
        inputMethodHints: Any = None,
    ) -> tuple[str, bool]:
        dialog = _InputDialog(parent, title, label, initial_text=str(text or ""))
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return (dialog.value() if accepted else ""), accepted

    @staticmethod
    def getItem(
        parent,
        title: str,
        label: str,
        items: Iterable[Any],
        current: int = 0,
        editable: bool = True,
        flags: Any = None,
        inputMethodHints: Any = None,
    ) -> tuple[str, bool]:
        dialog = _InputDialog(
            parent,
            title,
            label,
            items=items,
            current=current,
            editable=editable,
        )
        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return (dialog.value() if accepted else ""), accepted
