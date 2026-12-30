from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest import mock

from PySide6.QtWidgets import QDialog

try:
    from clippiz_win.ui import message_dialogs
except Exception:  # pragma: no cover
    message_dialogs = None


@unittest.skipUnless(message_dialogs is not None, "PySide6 is not installed")
class MessageDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtWidgets import QApplication

        cls.app = QApplication.instance() or QApplication(["dialog-test"])

    def test_get_text_accepts_edited_value_and_cancel_returns_empty(self) -> None:
        def accept_exec(dialog):
            self.assertIsNotNone(dialog._edit)
            dialog._edit.setText("  My Clip  ")
            dialog._accept()
            return int(QDialog.DialogCode.Accepted)

        with mock.patch.object(
            message_dialogs._InputDialog, "exec", accept_exec
        ):
            value, ok = message_dialogs.QInputDialog.getText(
                None, "Rename clip", "New name:", text="Old"
            )
        self.assertEqual((value, ok), ("  My Clip  ", True))

        with mock.patch.object(
            message_dialogs._InputDialog,
            "exec",
            return_value=int(QDialog.DialogCode.Rejected),
        ):
            value, ok = message_dialogs.QInputDialog.getText(
                None, "Rename clip", "New name:", text="Old"
            )
        self.assertEqual((value, ok), ("", False))

    def test_get_item_accepts_selection_and_editable_text(self) -> None:
        def accept_exec(dialog):
            self.assertIsNotNone(dialog._combo)
            self.assertEqual(dialog._combo.currentText(), "Funny")
            dialog._accept()
            return int(QDialog.DialogCode.Accepted)

        with mock.patch.object(
            message_dialogs._InputDialog, "exec", accept_exec
        ):
            value, ok = message_dialogs.QInputDialog.getItem(
                None,
                "Move clip",
                "Move to:",
                ["Uncategorized", "Funny"],
                1,
                False,
            )
        self.assertEqual((value, ok), ("Funny", True))

        def accept_custom(dialog):
            dialog._combo.setEditText("New Category")
            dialog._accept()
            return int(QDialog.DialogCode.Accepted)

        with mock.patch.object(
            message_dialogs._InputDialog, "exec", accept_custom
        ):
            value, ok = message_dialogs.QInputDialog.getItem(
                None,
                "Move clip",
                "Move to:",
                ["Uncategorized"],
                0,
                True,
            )
        self.assertEqual((value, ok), ("New Category", True))

    def test_alert_warning_and_question_return_expected_buttons(self) -> None:
        StandardButton = message_dialogs.QMessageBox.StandardButton
        with mock.patch.object(
            message_dialogs._AlertDialog, "exec", return_value=1
        ):
            self.assertEqual(
                message_dialogs.QMessageBox.warning(
                    None, "Delete clip", "Move to Trash?"
                ),
                StandardButton.Ok,
            )
            self.assertEqual(
                message_dialogs.QMessageBox.information(
                    None, "Info", "Done"
                ),
                StandardButton.Ok,
            )
        with mock.patch.object(
            message_dialogs._AlertDialog, "exec", return_value=1
        ):
            self.assertEqual(
                message_dialogs.QMessageBox.question(
                    None,
                    "Delete clip",
                    "Move to Trash?",
                    StandardButton.Yes | StandardButton.No,
                    StandardButton.No,
                ),
                StandardButton.Yes,
            )
        with mock.patch.object(
            message_dialogs._AlertDialog, "exec", return_value=0
        ):
            self.assertEqual(
                message_dialogs.QMessageBox.question(
                    None,
                    "Merge clips",
                    "Merge?",
                    StandardButton.Yes | StandardButton.No,
                    StandardButton.No,
                ),
                StandardButton.No,
            )

    def test_dialog_widgets_construct_and_accept_programmatically(self) -> None:
        from PySide6.QtWidgets import QPushButton

        alert = message_dialogs._AlertDialog(
            None, "Delete clip", "Move to Trash?", show_cancel=True, confirm_text="Delete"
        )
        self.assertEqual(alert.objectName(), "alertDialog")
        buttons = {button.text(): button for button in alert.findChildren(QPushButton)}
        self.assertTrue(buttons["Cancel"].isDefault())
        self.assertFalse(buttons["Delete"].isDefault())
        alert.accept()
        input_dialog = message_dialogs._InputDialog(
            None, "Title", "Label", initial_text="hello"
        )
        input_dialog._edit.setText("changed")
        input_dialog._accept()
        self.assertEqual(input_dialog.value(), "changed")
        choice_dialog = message_dialogs._InputDialog(
            None, "Move", "Choose", items=["A", "B"], current=1, editable=False
        )
        choice_dialog._accept()
        self.assertEqual(choice_dialog.value(), "B")


if __name__ == "__main__":
    unittest.main()
