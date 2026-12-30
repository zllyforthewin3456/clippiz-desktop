from __future__ import annotations

import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QEvent, QPoint, QPointF, QRect, QSize, Qt
from PySide6.QtGui import QEnterEvent, QIcon, QPixmap
from PySide6.QtWidgets import QApplication, QLabel, QPushButton, QWidget

try:
    from clippiz_win import config, favorites, library
    from clippiz_win.ui import clip_grid, main_window as main_window_module
    from clippiz_win.ui import profile_dialog as profile_module
    from clippiz_win.ui import theme, trim_dialog
    from clippiz_win.ui.clip_grid import (
        ClipGrid,
        ClipItem,
        FlowLayout,
        RailChipButton,
        _cover_pixmap,
    )
    from clippiz_win.ui.main_window import MainWindow
    from clippiz_win.ui.profile_dialog import ProfileDialog
    from clippiz_win.ui.trim_dialog import TrimDialog
except Exception as exc:  # pragma: no cover
    raise unittest.SkipTest(f"Qt unavailable: {exc}") from exc

try:
    from .test_ui_smoke import _FakeController
except ImportError:
    from test_ui_smoke import _FakeController


@unittest.skipUnless(QApplication is not None, "PySide6 is not installed")
class UiWidgetParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["clippiz-widget-test"])

    def _window(self, root: Path):
        clips = root / "clips"
        clips.mkdir()
        cfg_path = root / "config.json"
        config.save_config({"clips_dir": str(clips)}, cfg_path)
        controller = _FakeController()
        window = MainWindow(
            config_path=cfg_path,
            controller=controller,
            start_timers=False,
        )
        return window, controller, clips, cfg_path

    def test_flow_layout_cover_pixmap_and_item_helpers(self) -> None:
        host = QWidget()
        layout = FlowLayout(host, margin=4, h_spacing=6, v_spacing=6)
        widgets = []
        for index in range(4):
            label = QLabel(str(index), host)
            label.setFixedSize(60, 30)
            layout.addWidget(label)
            widgets.append(label)
        self.assertEqual(layout.count(), 4)
        self.assertIsNotNone(layout.itemAt(0))
        self.assertIsNone(layout.itemAt(99))
        self.assertIsNone(layout.takeAt(99))
        self.assertTrue(layout.hasHeightForWidth())
        height = layout.heightForWidth(140)
        self.assertGreater(height, 30)
        layout.setGeometry(QRect(0, 0, 140, 200))
        self.assertGreaterEqual(layout.sizeHint().width(), 60)
        self.assertGreaterEqual(layout.minimumSize().width(), 60)
        self.assertEqual(layout.expandingDirections(), Qt.Orientation(0))
        popped = layout.takeAt(0)
        self.assertIsNotNone(popped)

        self.assertTrue(_cover_pixmap(QPixmap(), 10, 10).isNull())
        source = QPixmap(80, 40)
        source.fill(Qt.GlobalColor.red)
        covered = _cover_pixmap(source, 40, 40)
        self.assertEqual((covered.width(), covered.height()), (40, 40))
        self.assertTrue(_cover_pixmap(source, 0, 10).isNull())
        scaled_source = QPixmap(120, 80)
        scaled_source.fill(Qt.GlobalColor.blue)
        scaled_source.setDevicePixelRatio(1.5)
        scaled_cover = _cover_pixmap(scaled_source, 80, 45)
        self.assertEqual(scaled_cover.devicePixelRatio(), 1.5)
        self.assertEqual((scaled_cover.width(), scaled_cover.height()), (120, 68))

        chip = RailChipButton(
            "All clips", theme.category_swatch_icon("blue", "video"), 3, "__all__"
        )
        self.assertEqual(chip.text(), "All clips")
        self.assertEqual(chip.category_value, "__all__")
        self.assertIn("3", chip._count.text())
        chip.set_count(8)
        self.assertEqual(chip._count.text(), "8")
        self.assertIn("8", chip.toolTip())

    def test_clip_grid_card_interactions_and_proxy_api(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, _controller, clips, _cfg = self._window(root)
            try:
                clip = clips / "Funny Clip.mp4"
                clip.write_bytes(b"video")
                now = time.time()
                # Fresh clip shows the NEW badge.
                window._last_clip_signature = None
                window._refresh_clips(force=True)
                grid = window._clip_list
                self.assertEqual(grid.count(), 1)
                item = grid.item(0)
                card = item.card
                self.assertIsNotNone(card)
                self.assertFalse(card._new_badge.isHidden())
                self.assertIn("Funny Clip.mp4", item.text())
                self.assertEqual(item.toolTip(), str(clip))
                self.assertEqual(item.data(Qt.ItemDataRole.UserRole), str(clip))
                self.assertIsNotNone(item.icon())
                self.assertIsNone(grid.item(5))
                self.assertIsNone(grid.item_by_path("missing"))
                self.assertIs(grid.item_by_path(str(clip)), item)

                # ItemAt hit-testing and visualItemRect.
                card.setGeometry(QRect(10, 10, 224, 186))
                point = card.mapTo(grid.viewport(), QPoint(20, 20))
                self.assertIs(grid.itemAt(point), item)
                self.assertEqual(
                    grid.visualItemRect(item).size(), card.size()
                )
                self.assertEqual(grid.visualItemRect(None), QRect())

                self.assertFalse(card._select.isHidden())
                self.assertEqual(
                    (card._select.width(), card._select.height()), (26, 26)
                )
                self.assertEqual(card._select.y(), 8)
                self.assertGreaterEqual(
                    card._select.x(),
                    card._thumb_frame.width() - card._select.width() - 8,
                )
                self.assertLess(card._select.x(), card._thumb_frame.width())

                # Background metadata updates the card badge without blocking.
                window._on_media_timing(str(clip), 12.5, 30.0)
                self.assertEqual(item.clip.duration, 12.5)
                self.assertEqual(item.clip.fps, 30.0)
                self.assertEqual(card._badge.text(), "0:12 · 30 fps")

                # Checkbox selection updates the window selection bar.
                card._select.setChecked(True)
                self.assertTrue(item.isSelected())
                self.assertEqual(len(window._selected_clips()), 1)
                self.assertTrue(window._batch_copy_btn.isEnabled())
                card._select.setChecked(False)
                self.assertFalse(item.isSelected())

                # Favorite button toggles favorites via the window.
                card._favorite.click()
                self.assertTrue(window._is_favorite(item.clip))
                self.assertTrue(
                    favorites.load_favorites(window.favorites_path)
                )
                # Favorite toggle refreshes the grid; re-fetch current items.
                item = grid.item(0)
                card = item.card
                card.sync_from_item()

                # Menu button opens the shared context menu action path.
                with mock.patch.object(
                    window, "_show_clip_context_menu"
                ) as show_menu:
                    card._menu.click()
                    show_menu.assert_called_once_with(item.clip, mock.ANY)

                # Thumbnail click, double-click and quick actions invoke callbacks.
                with mock.patch.object(
                    window, "_play_clip"
                ) as play:
                    card._thumb.clicked.emit()
                    play.assert_called_once_with(item.clip)
                # Patch grid handlers and click quick action buttons.
                quick_buttons = card._quick.findChildren(QPushButton)
                self.assertEqual(len(quick_buttons), 4)
                with (
                    mock.patch.object(grid, "_play") as play,
                    mock.patch.object(grid, "_trim") as trim,
                    mock.patch.object(grid, "_copy_path") as copy_path,
                    mock.patch.object(grid, "_delete") as delete,
                ):
                    for button in quick_buttons:
                        button.click()
                    play.assert_called_once()
                    trim.assert_called_once()
                    copy_path.assert_called_once()
                    delete.assert_called_once()

                # The card trash action always goes through the confirmation
                # path instead of deleting immediately.
                with mock.patch.object(
                    window, "_delete_clip_with_confirm"
                ) as confirm_delete:
                    grid._delete(item)
                    confirm_delete.assert_called_once_with(item.clip)

                # Hover actions switch the footer between date and actions.
                card.enterEvent(
                    QEnterEvent(QPointF(0, 0), QPointF(0, 0), QPointF(0, 0))
                )
                self.assertTrue(card._date.isHidden())
                self.assertFalse(card._quick.isHidden())
                card.leaveEvent(QEvent(QEvent.Type.Leave))
                self.assertFalse(card._date.isHidden())
                self.assertTrue(card._quick.isHidden())

                # Icon installation scales/ignores invalid icons.
                card.set_icon(QIcon())
                thumb = QPixmap(640, 360)
                thumb.fill(Qt.GlobalColor.blue)
                grid.update_thumbnail(str(clip), QIcon(thumb))
                self.assertIsNotNone(item.thumbnail)

                # Selection helpers.
                grid.setCurrentRow(0)
                self.assertEqual(grid.currentRow(), 0)
                self.assertEqual(grid.currentItem(), item)
                grid.setCurrentRow(99)
                grid.setCurrentRowSilently(0)
                grid.setCurrentRowSilently(99)
                grid.blockSignals(True)
                grid.blockSignals(False)
                grid.refresh_item_selection()
                grid.clearSelection()
                grid.setCurrentItem(None)
                self.assertIsNone(grid.currentItem())
                self.assertEqual(grid.currentRow(), -1)

                # Empty state text updates.
                grid.set_empty_state("Nothing", "Try again")
                self.assertEqual(grid._empty_title_label.text(), "Nothing")
                self.assertEqual(grid._empty_subtitle_label.text(), "Try again")

                # Compact resize updates existing cards.
                grid.set_tile_size((176, 99))
                self.assertEqual(card.width(), 176)

                # Repeated refreshes keep a stable layout item count.
                initial_count = grid._root.count()
                for _ in range(5):
                    window._last_clip_signature = None
                    window._refresh_clips(force=True)
                self.assertEqual(grid._root.count(), initial_count)
                # Empty state also keeps the stretch item and can repopulate.
                window._gallery_search = "no-such-clip-xyz"
                window._refresh_clips(force=True)
                empty_count = grid._root.count()
                window._gallery_search = ""
                window._refresh_clips(force=True)
                self.assertEqual(grid._root.count(), initial_count)
                window._gallery_search = "no-such-clip-xyz"
                window._refresh_clips(force=True)
                self.assertEqual(grid._root.count(), empty_count)
            finally:
                window._really_quit = True
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_compact_card_badges_stay_inside_thumbnail(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, _controller, clips, _cfg = self._window(root)
            try:
                (clips / "Valorant").mkdir()
                clip = clips / "Valorant" / "Long category clip.mp4"
                clip.write_bytes(b"video")
                window._last_clip_signature = None
                window._refresh_clips(force=True)
                grid = window._clip_list
                grid.set_tile_size((176, 99))
                card = grid.item(0).card
                window._on_media_timing(str(clip), 12.5, 30.0)
                frame_w = card._thumb_frame.width()
                self.assertEqual(frame_w, 176)
                self.assertFalse(card._badge.isHidden())
                self.assertFalse(card._category_badge.isHidden())
                for badge in (card._badge, card._category_badge):
                    self.assertGreaterEqual(badge.x(), 4)
                    self.assertLessEqual(badge.geometry().right(), frame_w - 6)
                self.assertLess(
                    card._category_badge.geometry().right(),
                    card._badge.x(),
                )
            finally:
                window._really_quit = True
                window.close()

    def test_profile_dialog_extended_overrides_and_optional_name(self) -> None:
        parent_profile = {
            "name": "",
            "match_process": "Game.exe",
            "match_title": "Title",
            "category": "Cat",
            "buffer_seconds": 90,
            "capture_fps": 45,
            "capture_bitrate_kbps": 8000,
            "capture_encoder": "cpu-h264",
            "capture_quality": "ultra",
            "capture_rate_mode": "auto",
            "record_cursor": False,
            "audio_output": True,
            "audio_mic": False,
            "capture_audio_device": "Speakers",
            "capture_mic_device": "Mic",
        }
        dialog = ProfileDialog(parent_profile, ["Cat", "Other"])
        try:
            self.assertEqual(dialog.encoder_combo.currentData(), "cpu-h264")
            self.assertEqual(dialog.quality_combo.currentData(), "ultra")
            self.assertEqual(dialog.rate_mode_combo.currentData(), "auto")
            self.assertIs(dialog.cursor_combo.currentData(), False)
            self.assertIs(dialog.audio_output_combo.currentData(), True)
            self.assertIs(dialog.audio_mic_combo.currentData(), False)
            self.assertEqual(dialog._collect()["name"], "Game.exe")
            dialog.quality_combo.setCurrentIndex(
                dialog.quality_combo.findData("medium")
            )
            dialog.rate_mode_combo.setCurrentIndex(
                dialog.rate_mode_combo.findData("cbr")
            )
            dialog.cursor_combo.setCurrentIndex(dialog.cursor_combo.findData(True))
            dialog.audio_mic_combo.setCurrentIndex(
                dialog.audio_mic_combo.findData(True)
            )
            dialog.audio_output_combo.setCurrentIndex(
                dialog.audio_output_combo.findData(None)
            )
            result = dialog._collect()
            self.assertEqual(result["capture_quality"], "medium")
            self.assertEqual(result["capture_rate_mode"], "cbr")
            self.assertIs(result["record_cursor"], True)
            self.assertIs(result["audio_mic"], True)
            self.assertIsNone(result["audio_output"])
        finally:
            dialog.deleteLater()
            self.app.processEvents()

    def test_trim_dialog_invalid_range_shows_inline_error(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = root / "Replay.mp4"
            clip.write_bytes(b"video")
            dialog = TrimDialog(clip, 10.0)
            try:
                self.assertEqual(dialog._error_label.text(), "")
                dialog._start.setValue(5.0)
                dialog._end.setValue(2.0)
                dialog._on_accept()
                self.assertTrue(dialog._error_label.text())
                self.assertIsNone(dialog.result_range())
                self.assertNotEqual(dialog.result(), TrimDialog.DialogCode.Accepted)
                dialog._end.setValue(8.0)
                dialog._on_accept()
                self.assertEqual(dialog._error_label.text(), "")
                self.assertEqual(dialog.result_range(), (5.0, 8.0))
            finally:
                dialog.deleteLater()
                self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
