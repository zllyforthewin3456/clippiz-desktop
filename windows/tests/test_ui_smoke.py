from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - optional local dependency
    QApplication = None
    Qt = None


class _FakeController:
    def __init__(self) -> None:
        self.cfg = None
        self.saved_counter = 0
        self.last_saved_path = ""
        self.state = "disconnected"
        self.message = "OBS not connected"
        self.connected = False
        self.saved_path = ""
        self.save_error: Exception | None = None
        self.configure_calls: list[dict] = []
        self.start_calls: list[dict] = []
        self.stop_calls: list[dict] = []
        self.save_seconds: list[object] = []

    def configure(self, cfg) -> None:
        self.configure_calls.append(dict(cfg))
        self.cfg = dict(cfg)

    def refresh(self, cfg, allow_launch=False):
        self.configure(cfg)
        return self.status()

    def start(self, cfg):
        self.start_calls.append(dict(cfg))
        self.configure(cfg)
        self.state = "running"
        self.message = "Replay Buffer is recording"
        return self.status()

    def stop(self, cfg):
        self.stop_calls.append(dict(cfg))
        self.configure(cfg)
        self.state = "connected"
        self.message = "OBS connected — Replay Buffer stopped"
        return self.status()

    def save(self, cfg, *, seconds=None):
        self.save_seconds.append(seconds)
        if self.save_error is not None:
            raise self.save_error
        if self.saved_path:
            self.saved_counter += 1
            self.last_saved_path = self.saved_path
            return self.saved_path
        return ""

    def status(self):
        return {
            "state": self.state,
            "message": self.message,
            "connected": self.connected,
            "last_error": "",
            "last_saved_path": self.last_saved_path,
            "saved_counter": self.saved_counter,
        }

    def disconnect(self) -> None:
        self.connected = False


@unittest.skipUnless(QApplication is not None, "PySide6 is not installed")
class UiSmokeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            cls.app = QApplication.instance() or QApplication(["clippiz-test"])
        except Exception as exc:  # e.g. missing Qt platform plugin in headless CI
            raise unittest.SkipTest(f"Qt could not start: {exc}")

    def test_main_window_and_settings_dialog_construct(self) -> None:
        from clippiz_win import config
        from clippiz_win.ui.main_window import MainWindow
        from clippiz_win.ui.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            (clips / "Funny").mkdir(parents=True)
            (clips / "Replay.mp4").write_bytes(b"not a real video")
            (clips / "Funny" / "Clutch.mkv").write_bytes(b"not a real video")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            controller = _FakeController()
            window = MainWindow(
                config_path=cfg_path,
                controller=controller,
                start_timers=False,
            )
            self.assertEqual(
                window._category_combo.count(), 5
            )  # All, Recent, Uncategorized, Favorites, Funny
            self.assertGreaterEqual(
                window._category_combo.findData("__favorites__"), 0
            )
            self.assertEqual(window._clip_list.count(), 2)
            self.assertTrue(window.cfg["auto_categorize"])
            dialog = SettingsDialog(window.cfg, window)
            self.assertEqual(dialog.result_config()["clips_dir"], str(clips))
            self.assertEqual(dialog.result_config()["capture_engine"], "builtin")
            self.assertGreaterEqual(dialog._engine.findData("obs"), 0)
            self.assertEqual(dialog._buffer_seconds.value(), 60)
            self.assertTrue(dialog._audio_device.isEditable())
            self.assertEqual(dialog._audio_device.currentText(), "")
            self.assertFalse(dialog._start_with_windows.isChecked())
            self.assertEqual(dialog._retention_days.value(), 0)
            self.assertEqual(dialog._max_clips.value(), 0)
            self.assertEqual(dialog._min_free_space.value(), 1)
            tab_labels = [
                dialog._tabs.tabText(i) for i in range(dialog._tabs.count())
            ]
            self.assertEqual(dialog._tabs.count(), 9)
            for label in (
                "Capture",
                "Apps",
                "Encoding",
                "Audio",
                "Sounds",
                "Hotkey",
                "Player",
                "Storage",
                "About",
            ):
                self.assertIn(label, tab_labels)
            dialog._engine.setCurrentIndex(dialog._engine.findData("obs"))
            self.assertFalse(dialog._buffer_seconds.isEnabled())
            self.assertFalse(dialog._detect_audio_btn.isEnabled())
            self.assertTrue(dialog._host.isEnabled())
            dialog.deleteLater()
            controller.state = "running"
            window._apply_status(controller.status())
            self.assertEqual(window._capture_btn.text(), "Stop capture")
            self.assertFalse(window._copy_btn.isEnabled())
            window._clip_list.setCurrentRow(0)
            self.assertTrue(window._copy_btn.isEnabled())
            from unittest import mock
            from clippiz_win.ui import main_window as main_window_module

            selected = window._selected_clip()
            with (
                mock.patch.object(
                    main_window_module.share,
                    "prepare_mp4_for_paste",
                    return_value=selected.path,
                ) as prepare_mock,
                mock.patch.object(
                    main_window_module.share, "copy_files_to_clipboard"
                ) as copy_mock,
                mock.patch.object(
                    window._pool, "start", side_effect=lambda job, *args: job.run()
                ),
            ):
                window._on_copy_clip()
            prepare_mock.assert_called_once_with(selected.path)
            copy_mock.assert_called_once()
            args, kwargs = copy_mock.call_args
            self.assertEqual(args[0], [selected.path])
            self.assertEqual(kwargs["hwnd"], int(window.winId()))
            self.assertIn("Copied clip to clipboard", window.statusBar().currentMessage())
            self.assertTrue(window._copy_btn.isEnabled())
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_instance_request_save_forwards_to_running_capture(self) -> None:
        from unittest import mock

        from clippiz_win import config, winutil
        from clippiz_win.obs import ObsError
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            clip = clips / "Replay.mp4"
            clip.write_bytes(b"not a real video")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            controller = _FakeController()
            controller.saved_path = str(clip)
            window = MainWindow(
                config_path=cfg_path,
                controller=controller,
                start_timers=False,
            )
            game = winutil.ForegroundWindow(
                4242, "VALORANT-Win64-Shipping.exe", "Valorant"
            )
            window._foreground.observe(game)
            self.assertEqual(window.handle_instance_request({"cmd": "ping"}), {"ok": True})
            unknown = window.handle_instance_request({"cmd": "nope"})
            self.assertFalse(unknown["ok"])
            self.assertIn("Unknown request", unknown["error"])

            with (
                mock.patch.object(window._foreground, "poll", return_value=game),
                mock.patch.object(
                    main_window_module.sounds,
                    "play_save_sound",
                    return_value=False,
                ),
            ):
                response = window.handle_instance_request({"cmd": "save"})
            self.assertTrue(response["ok"], response)
            moved = clips / "Valorant" / "Replay.mp4"
            self.assertEqual(response["path"], str(moved))
            self.assertTrue(moved.is_file())
            self.assertFalse(clip.exists())

            controller.save_error = ObsError("Capture is not running. Click Start Capture first.")
            with (
                mock.patch.object(window._foreground, "poll", return_value=game),
                mock.patch.object(
                    main_window_module.QMessageBox,
                    "warning",
                ) as warning_mock,
            ):
                failed = window.handle_instance_request({"cmd": "save"})
            self.assertFalse(failed["ok"])
            self.assertIn("Capture is not running", failed["error"])
            warning_mock.assert_not_called()
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_saved_clip_is_auto_categorized_for_foreground_game(self) -> None:
        from unittest import mock

        from clippiz_win import config, winutil
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            clip = clips / "Replay.mp4"
            clip.write_bytes(b"not a real video")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            game = winutil.ForegroundWindow(
                4242, "VALORANT-Win64-Shipping.exe", "Valorant"
            )
            window._foreground.observe(game)
            with mock.patch(
                "clippiz_win.ui.main_window.sounds.play_save_sound",
                return_value=False,
            ):
                window._handle_saved_event(str(clip))
            moved = clips / "Valorant" / "Replay.mp4"
            self.assertTrue(moved.is_file())
            self.assertFalse(clip.exists())
            self.assertGreaterEqual(window._category_combo.findData("Valorant"), 0)
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def _wait_for(self, condition, timeout: float = 3.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.app.processEvents()
            if condition():
                return True
            time.sleep(0.01)
        return False

    def test_search_sort_favorites_state_and_rename_move_delete(self) -> None:
        from unittest import mock

        from clippiz_win import config, favorites, library
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            (clips / "Funny").mkdir(parents=True)
            alpha = clips / "Alpha.mp4"
            beta = clips / "Funny" / "Beta.mkv"
            gamma = clips / "Gamma.mov"
            alpha.write_bytes(b"a" * 4)
            beta.write_bytes(b"b" * 12)
            gamma.write_bytes(b"c" * 8)
            now = time.time()
            os.utime(alpha, (now - 30, now - 30))
            os.utime(beta, (now - 20, now - 20))
            os.utime(gamma, (now - 10, now - 10))
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            self.assertEqual(window._clip_list.count(), 3)
            self.assertEqual([c.name for c in window._clips], ["Gamma.mov", "Beta.mkv", "Alpha.mp4"])

            # Search by clip name and category, saved to config.json.
            window._search_edit.setText("funny")
            self.assertEqual(window._clip_list.count(), 1)
            self.assertEqual(window._clips[0].name, "Beta.mkv")
            self.assertEqual(
                config.load_config(cfg_path)["gallery_search"], "funny"
            )
            self.assertFalse(window._search_edit._clear_btn.isHidden())
            window._search_edit._clear_btn.click()
            self.assertEqual(window._search_edit.text(), "")
            self.assertTrue(window._search_edit._clear_btn.isHidden())
            self.assertEqual(window._clip_list.count(), 3)

            # All eight sort modes are available and persisted.
            self.assertEqual(window._sort_combo.count(), 8)
            for label, mode in (
                ("Oldest first", "oldest"),
                ("Name A–Z", "name_asc"),
                ("Name Z–A", "name_desc"),
                ("Largest first", "largest"),
                ("Smallest first", "smallest"),
                ("Longest first", "longest"),
                ("Shortest first", "shortest"),
                ("Newest first", "newest"),
            ):
                index = window._sort_combo.findData(mode)
                self.assertGreaterEqual(index, 0, label)
                window._sort_combo.setCurrentIndex(index)
                self.assertEqual(window._gallery_sort, mode)
            window._sort_combo.setCurrentIndex(window._sort_combo.findData("name_asc"))
            self.assertEqual(
                [c.name for c in window._clips],
                ["Alpha.mp4", "Beta.mkv", "Gamma.mov"],
            )

            # Persisted category filter restores on next launch.
            window._category_combo.setCurrentIndex(
                window._category_combo.findData("Funny")
            )
            self.assertEqual(window._clip_list.count(), 1)
            self.assertEqual(
                window._view_mode_combo.currentData(), "grid"
            )
            window._view_mode_combo.setCurrentIndex(
                window._view_mode_combo.findData("compact")
            )
            saved_cfg = config.load_config(cfg_path)
            self.assertEqual(saved_cfg["gallery_filter"], "Funny")
            self.assertEqual(saved_cfg["gallery_sort"], "name_asc")
            self.assertEqual(saved_cfg["gallery_view_mode"], "compact")
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            self.assertEqual(window._gallery_filter, "Funny")
            self.assertEqual(window._gallery_sort, "name_asc")
            self.assertEqual(window._view_mode, "compact")
            self.assertEqual(window._view_mode_combo.currentData(), "compact")
            self.assertEqual(window._tile_size, (176, 99))
            self.assertEqual(window._clip_list.count(), 1)

            # Favorites: toggle, filter, persist, remap on move/rename, remove on delete.
            window._category_combo.setCurrentIndex(
                window._category_combo.findData("__all__")
            )
            window._clip_list.setCurrentRow(
                next(
                    i
                    for i in range(window._clip_list.count())
                    if "Alpha.mp4"
                    in str(
                        window._clip_list.item(i).data(
                            Qt.ItemDataRole.UserRole
                        )
                    )
                )
            )
            alpha_clip = window._selected_clip()
            self.assertIsNotNone(alpha_clip)
            window._toggle_favorite(alpha_clip)
            fav_path = window.favorites_path
            self.assertEqual(
                favorites.load_favorites(fav_path), {"Alpha.mp4"}
            )
            self.assertTrue(
                window._clip_list.currentItem().text().startswith("★")
            )
            self.assertEqual(window._favorite_btn.text(), "★ Unfavorite")
            window._category_combo.setCurrentIndex(
                window._category_combo.findData("__favorites__")
            )
            self.assertEqual(window._clip_list.count(), 1)
            self.assertEqual(
                config.load_config(cfg_path)["gallery_filter"], "__favorites__"
            )
            window._category_combo.setCurrentIndex(
                window._category_combo.findData("__all__")
            )

            # Move remaps favorite to the category-relative key.
            moved = window._move_clip_to(alpha_clip, "Funny")
            self.assertEqual(favorites.load_favorites(fav_path), {"Funny/Alpha.mp4"})
            window._last_clip_signature = None
            window._populate_categories()
            window._refresh_clips(force=True)
            moved_clip = next(c for c in window._clips if c.path == moved)
            self.assertTrue(window._is_favorite(moved_clip))

            # Rename validates, clears cache, and remaps favorite.
            self.assertTrue(window._rename_clip(moved_clip, "Renamed"))
            renamed = clips / "Funny" / "Renamed.mp4"
            self.assertTrue(renamed.is_file())
            self.assertFalse(moved.exists())
            self.assertEqual(
                favorites.load_favorites(fav_path), {"Funny/Renamed.mp4"}
            )
            with mock.patch.object(main_window_module.QMessageBox, "warning") as warning:
                self.assertFalse(window._rename_clip(
                    next(c for c in window._clips if c.path == renamed),
                    "bad/name.mp4",
                ))
            warning.assert_called_once()
            self.assertTrue(renamed.is_file())

            # Copy path and open in folder helpers.
            renamed_clip = next(c for c in window._clips if c.path == renamed)
            window._copy_clip_path(renamed_clip)
            self.assertEqual(QApplication.clipboard().text(), str(renamed))
            with mock.patch.object(
                main_window_module.winutil, "reveal_path"
            ) as reveal_mock:
                window._open_clip_location(renamed_clip)
            reveal_mock.assert_called_once_with(renamed)

            # Delete removes favorite and refresh prunes it from disk.
            window._clip_list.setCurrentRow(
                next(
                    i
                    for i in range(window._clip_list.count())
                    if str(renamed)
                    in str(
                        window._clip_list.item(i).data(
                            Qt.ItemDataRole.UserRole
                        )
                    )
                )
            )
            with mock.patch.object(
                main_window_module.QMessageBox,
                "question",
                return_value=main_window_module.QMessageBox.StandardButton.Yes,
            ):
                window._delete_selected_clip()
            self.assertFalse(renamed.exists())
            self.assertEqual(favorites.load_favorites(fav_path), set())
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_multi_select_batch_move_collision_and_delete(self) -> None:
        from unittest import mock

        from clippiz_win import config
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            (clips / "Funny").mkdir(parents=True)
            a = clips / "A.mp4"
            b = clips / "B.mp4"
            existing = clips / "Funny" / "A.mp4"
            a.write_bytes(b"root-a")
            b.write_bytes(b"root-b")
            existing.write_bytes(b"existing-a")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            self.assertEqual(window._clip_list.count(), 3)
            # Select the two root clips.
            for index in range(window._clip_list.count()):
                item = window._clip_list.item(index)
                if str(item.data(Qt.ItemDataRole.UserRole)) in (str(a), str(b)):
                    item.setSelected(True)
            self.assertEqual(len(window._selected_clips()), 2)
            self.assertIn("2 clips selected", window._selection_label.text())
            self.assertTrue(window._batch_move_btn.isEnabled())
            with (
                mock.patch.object(
                    main_window_module.MoveTargetDialog,
                    "exec",
                    return_value=main_window_module.QDialog.DialogCode.Accepted,
                ),
                mock.patch.object(
                    main_window_module.MoveTargetDialog,
                    "result_target",
                    return_value="Funny",
                ),
            ):
                window._move_selected_clips()
            self.assertFalse(a.exists())
            self.assertFalse(b.exists())
            self.assertEqual(existing.read_bytes(), b"existing-a")
            self.assertTrue((clips / "Funny" / "A (2).mp4").read_bytes() == b"root-a")
            self.assertTrue((clips / "Funny" / "B.mp4").read_bytes() == b"root-b")
            self.assertEqual(window._clip_list.count(), 3)

            # Batch delete two clips.
            for index in range(window._clip_list.count()):
                item = window._clip_list.item(index)
                path = str(item.data(Qt.ItemDataRole.UserRole))
                if path.endswith("A (2).mp4") or path.endswith("B.mp4"):
                    item.setSelected(True)
            self.assertEqual(len(window._selected_clips()), 2)
            with mock.patch.object(
                main_window_module.QMessageBox,
                "question",
                return_value=main_window_module.QMessageBox.StandardButton.Yes,
            ):
                window._delete_selected_clips()
            self.assertFalse((clips / "Funny" / "A (2).mp4").exists())
            self.assertFalse((clips / "Funny" / "B.mp4").exists())
            self.assertTrue(existing.exists())
            self.assertEqual(window._clip_list.count(), 1)
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_trim_ui_async_duplicate_guard_and_dialog(self) -> None:
        from unittest import mock

        from clippiz_win import config
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow
        from clippiz_win.ui.trim_dialog import TrimDialog

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            source = clips / "Replay.mp4"
            source.write_bytes(b"video")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            clip = window._selected_clip()
            if clip is None:
                window._clip_list.setCurrentRow(0)
                clip = window._selected_clip()
            self.assertIsNotNone(clip)

            dialog = TrimDialog(source, 2.0, window)
            self.assertEqual(dialog.output_name, "Replay-trimmed.mp4")
            dialog._start.setValue(0.5)
            dialog._end.setValue(1.5)
            dialog._on_accept()
            self.assertEqual(dialog.result_range(), (0.5, 1.5))
            dialog.deleteLater()

            started = threading.Event()
            release = threading.Event()
            calls: list[tuple] = []

            def fake_trim(path, *, start, end, duration=None, **kwargs):
                calls.append((Path(path), start, end, duration))
                started.set()
                release.wait(3.0)
                output = Path(path).with_name("Replay-trimmed.mp4")
                output.write_bytes(b"trimmed")
                return output

            with mock.patch.object(
                main_window_module.library, "trim_clip", side_effect=fake_trim
            ):
                self.assertTrue(window._start_trim(clip, 0.5, 1.5, duration=2.0))
                self.assertIn(str(source), window._trimming_paths)
                self.assertFalse(window._start_trim(clip, 0.2, 1.0, duration=2.0))
                self.assertTrue(started.wait(2.0))
                self.assertFalse(window._trim_progress.isHidden())
                release.set()
                self.assertTrue(
                    self._wait_for(lambda: not window._trimming_paths)
                )
            self.assertEqual(
                calls, [(source, 0.5, 1.5, 2.0)]
            )
            self.assertEqual(window._clip_list.count(), 2)
            self.assertIn(
                "Trimmed clip saved", window.statusBar().currentMessage()
            )
            self.assertTrue(window._trim_progress.isHidden())

            # Error path reports status and does not crash.
            with (
                mock.patch.object(
                    main_window_module.library,
                    "trim_clip",
                    side_effect=RuntimeError("simulated trim failure"),
                ),
                mock.patch.object(
                    main_window_module.QMessageBox, "warning"
                ) as warning_mock,
            ):
                self.assertTrue(window._start_trim(clip, 0.2, 1.0, duration=2.0))
                self.assertTrue(
                    self._wait_for(lambda: not window._trimming_paths)
                )
            warning_mock.assert_called_once()
            self.assertIn("Trim failed", window.statusBar().currentMessage())
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_storage_retention_low_disk_warning_and_settings_controls(self) -> None:
        from unittest import mock

        from clippiz_win import config, favorites, maintenance
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow
        from clippiz_win.ui.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            old = clips / "Old.mp4"
            keep = clips / "Keep.mp4"
            old.write_bytes(b"old")
            keep.write_bytes(b"keep")
            now = time.time()
            os.utime(old, (now - 20 * 86400, now - 20 * 86400))
            os.utime(keep, (now - 1 * 86400, now - 1 * 86400))
            cfg_path = root / "config.json"
            config.save_config(
                {"clips_dir": str(clips), "retention_days": 5},
                cfg_path,
            )
            fav_path = root / "favorites.json"
            favorites.save_favorites({"Old.mp4", "Keep.mp4"}, fav_path)
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            self.assertFalse(old.exists())
            self.assertTrue(keep.exists())
            self.assertEqual(
                favorites.load_favorites(fav_path), {"Keep.mp4"}
            )

            # Saving a clip enforces max_clips.
            window.cfg["retention_days"] = 0
            window.cfg["max_clips"] = 1
            new_clip = clips / "New.mp4"
            new_clip.write_bytes(b"new")
            with mock.patch.object(
                main_window_module.sounds, "play_save_sound", return_value=False
            ):
                window._handle_saved_event(str(new_clip))
            self.assertFalse(keep.exists())
            self.assertTrue(new_clip.exists())

            # Low-disk warning label updates from disk_space_warning.
            usage = SimpleNamespace(free=512 * 1024**2)
            window.cfg["min_free_space_gb"] = 10
            with mock.patch.object(
                maintenance, "disk_space", return_value=usage
            ):
                window._refresh_clips(force=True)
            self.assertFalse(window._storage_warning_label.isHidden())
            self.assertIn(
                "Low disk space", window._storage_warning_label.text()
            )
            usage.free = 50 * 1024**3
            with mock.patch.object(
                maintenance, "disk_space", return_value=usage
            ):
                window._refresh_clips(force=True)
            self.assertTrue(window._storage_warning_label.isHidden())

            # Settings fields round-trip and preserve gallery state.
            window.cfg["gallery_search"] = "keep"
            window.cfg["gallery_sort"] = "oldest"
            dialog = SettingsDialog(window.cfg, window)
            self.assertEqual(dialog._retention_days.value(), 0)
            self.assertEqual(dialog._max_clips.value(), 1)
            dialog._retention_days.setValue(30)
            dialog._max_clips.setValue(50)
            dialog._min_free_space.setValue(2)
            dialog._on_accept()
            result = dialog.result_config()
            self.assertEqual(result["retention_days"], 30)
            self.assertEqual(result["max_clips"], 50)
            self.assertEqual(result["min_free_space_gb"], 2)
            self.assertEqual(result["gallery_search"], "keep")
            self.assertEqual(result["gallery_sort"], "oldest")
            dialog.deleteLater()

            # Applying settings also enforces retention immediately.
            old2 = clips / "Old2.mp4"
            old2.write_bytes(b"old2")
            os.utime(old2, (now - 60 * 86400, now - 60 * 86400))
            new_clip.write_bytes(b"new")

            class _FakeSettingsDialog:
                DialogCode = SettingsDialog.DialogCode

                def __init__(self, cfg, parent=None):
                    self.cfg = dict(cfg)

                def exec(self):
                    return SettingsDialog.DialogCode.Accepted

                def result_config(self):
                    out = dict(self.cfg)
                    out["retention_days"] = 10
                    out["max_clips"] = 0
                    out["min_free_space_gb"] = 0
                    return out

            saved_cfg = window.cfg
            with (
                mock.patch.object(
                    main_window_module, "SettingsDialog", _FakeSettingsDialog
                ),
                mock.patch.object(
                    main_window_module.winutil,
                    "apply_start_with_windows",
                    return_value=False,
                ),
            ):
                window._on_settings()
            self.assertFalse(old2.exists())
            self.assertTrue(new_clip.exists())
            self.assertTrue(window._storage_warning_label.isHidden())
            self.assertEqual(config.load_config(cfg_path)["retention_days"], 10)
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_context_menu_actions_and_category_favorite_remap(self) -> None:
        from unittest import mock

        from clippiz_win import config, favorites
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        class _FakeAction:
            def __init__(self, label: str) -> None:
                self.label = label
                self.enabled = True
                self.triggered = SimpleNamespace(connect=lambda *_a, **_k: None)

            def setEnabled(self, enabled: bool) -> None:
                self.enabled = bool(enabled)

        class _FakeMenu:
            def __init__(self, _parent=None) -> None:
                self.labels: list[str] = []

            def addAction(self, label: str) -> _FakeAction:
                self.labels.append(label)
                return _FakeAction(label)

            def addSeparator(self) -> None:
                pass

            def exec(self, _pos) -> None:
                return None

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            (clips / "Funny").mkdir(parents=True)
            root_clip = clips / "Replay.mp4"
            cat_clip = clips / "Funny" / "Replay.mp4"
            root_clip.write_bytes(b"root")
            cat_clip.write_bytes(b"cat")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            fav_path = root / "favorites.json"
            favorites.save_favorites({"Funny/Replay.mp4"}, fav_path)
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )

            # Context menu has all parity actions.
            window._category_combo.setCurrentIndex(
                window._category_combo.findData("Funny")
            )
            self.assertEqual(window._clip_list.count(), 1)
            item = window._clip_list.item(0)
            item.setSelected(True)
            window._clip_list.setCurrentItem(item)
            captured: list[_FakeMenu] = []

            def make_menu(parent=None):
                menu = _FakeMenu(parent)
                captured.append(menu)
                return menu

            with (
                mock.patch.object(main_window_module, "QMenu", make_menu),
                mock.patch.object(
                    window._clip_list, "itemAt", return_value=item
                ),
            ):
                from PySide6.QtCore import QPoint

                window._on_clip_context_menu(QPoint(0, 0))
            labels = captured[0].labels
            # Right-clicking empty gallery space must not fall back to the
            # current clip and open a surprise context menu.
            captured.clear()
            with (
                mock.patch.object(main_window_module, "QMenu", make_menu),
                mock.patch.object(
                    window._clip_list, "itemAt", return_value=None
                ),
            ):
                from PySide6.QtCore import QPoint

                window._on_clip_context_menu(QPoint(0, 0))
            self.assertEqual(captured, [])
            for wanted in (
                "Play",
                "Play in external player",
                "Trim clip…",
                "Share (copy MP4 to paste)",
                "Open in folder",
                "Copy path",
                "Duplicate clip",
                "Rename…",
                "Remove from favorites",
                "Move to category…",
                "Delete…",
            ):
                self.assertIn(wanted, labels)

            # Renaming the category remaps favorite keys.
            with (
                mock.patch.object(
                    main_window_module.RenameCategoryDialog,
                    "exec",
                    return_value=main_window_module.QDialog.DialogCode.Accepted,
                ),
                mock.patch.object(
                    main_window_module.RenameCategoryDialog,
                    "result_name",
                    return_value="Clutch",
                ),
            ):
                window._on_rename_category()
            self.assertEqual(
                favorites.load_favorites(fav_path), {"Clutch/Replay.mp4"}
            )
            self.assertEqual(window._gallery_filter, "Clutch")

            # Deleting the category moves clips safely and remaps favorites
            # to the collision-suffixed destination path.
            with mock.patch.object(
                main_window_module.QMessageBox,
                "question",
                return_value=main_window_module.QMessageBox.StandardButton.Yes,
            ):
                window._on_delete_category()
            self.assertTrue((clips / "Replay (2).mp4").is_file())
            self.assertEqual(root_clip.read_bytes(), b"root")
            self.assertEqual(
                favorites.load_favorites(fav_path), {"Replay (2).mp4"}
            )
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_save_runs_off_ui_thread_and_concurrent_save_is_busy(self) -> None:
        from unittest import mock

        from clippiz_win import config
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        class _BlockingController(_FakeController):
            def __init__(self) -> None:
                super().__init__()
                self.save_started = threading.Event()
                self.save_release = threading.Event()

            def save(self, cfg, *, seconds=None):
                self.save_started.set()
                self.save_release.wait(3.0)
                return super().save(cfg, seconds=seconds)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            clip = clips / "Replay.mp4"
            clip.write_bytes(b"video")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            controller = _BlockingController()
            controller.saved_path = str(clip)
            window = MainWindow(
                config_path=cfg_path,
                controller=controller,
                start_timers=False,
            )
            with mock.patch.object(
                main_window_module.sounds, "play_save_sound", return_value=False
            ):
                started = time.monotonic()
                window._on_save_clip()
                self.assertLess(time.monotonic() - started, 0.5)
                self.assertTrue(controller.save_started.wait(2.0))
                self.assertTrue(window._saving)
                self.assertFalse(window._save_btn.isEnabled())
                # UI remains responsive and a concurrent save is rejected quickly.
                self.assertEqual(
                    window.handle_instance_request({"cmd": "ping"}), {"ok": True}
                )
                busy_started = time.monotonic()
                busy = window.handle_instance_request({"cmd": "save"})
                self.assertLess(time.monotonic() - busy_started, 0.5)
                self.assertFalse(busy["ok"])
                self.assertIn("already in progress", busy["error"])
                controller.save_release.set()
                self.assertTrue(self._wait_for(lambda: not window._saving))
            self.assertTrue(window._save_btn.isEnabled())
            self.assertIn("Clip saved", window.statusBar().currentMessage())
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_settings_tabs_player_hotkeys_and_duplicate_rejection(self) -> None:
        from unittest import mock

        from clippiz_win import config
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow
        from clippiz_win.ui.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            cfg_path = root / "config.json"
            config.save_config(
                {
                    "clips_dir": str(clips),
                    "gallery_search": "clips",
                    "gallery_sort": "name_desc",
                },
                cfg_path,
            )
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            dialog = SettingsDialog(window.cfg, window)
            labels = [
                dialog._tabs.tabText(i) for i in range(dialog._tabs.count())
            ]
            self.assertEqual(
                labels,
                [
                    "Capture",
                    "Apps",
                    "Encoding",
                    "Audio",
                    "Sounds",
                    "Hotkey",
                    "Player",
                    "Storage",
                    "About",
                ],
            )
            # Existing controls still live and usable across tabs.
            dialog._tabs.setCurrentIndex(labels.index("Storage"))
            self.assertEqual(dialog._clips_dir.text(), str(clips))
            dialog._tabs.setCurrentIndex(labels.index("Player"))
            self.assertTrue(dialog._player_hotkeys_enabled.isChecked())
            self.assertEqual(
                dialog._player_hotkey_combos["play_pause"].currentData(),
                "Space",
            )
            dialog._player_hotkey_combos["play_pause"].setCurrentIndex(
                dialog._player_hotkey_combos["play_pause"].findData("P")
            )
            dialog._player_hotkey_combos["skip_back"].setCurrentIndex(
                dialog._player_hotkey_combos["skip_back"].findData("None")
            )
            dialog._on_accept()
            result = dialog.result_config()
            self.assertEqual(result["player_hotkey_play_pause"], "P")
            self.assertEqual(result["player_hotkey_skip_back"], "None")
            self.assertEqual(result["gallery_search"], "clips")
            self.assertEqual(result["gallery_sort"], "name_desc")
            dialog.deleteLater()

            duplicate = SettingsDialog(window.cfg, window)
            duplicate._player_hotkey_combos["skip_forward"].setCurrentIndex(
                duplicate._player_hotkey_combos["skip_forward"].findData("P")
            )
            duplicate._player_hotkey_combos["play_pause"].setCurrentIndex(
                duplicate._player_hotkey_combos["play_pause"].findData("P")
            )
            duplicate._on_accept()
            self.assertFalse(duplicate._error_banner.isHidden())
            self.assertIn("assigned to both", duplicate._error_banner.text())
            self.assertNotEqual(
                duplicate.result(), SettingsDialog.DialogCode.Accepted
            )
            duplicate.deleteLater()
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_category_style_dialog_persistence_and_rename_delete(self) -> None:
        from unittest import mock

        from clippiz_win import config, library
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.category_style_dialog import CategoryStyleDialog
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            (clips / "Funny").mkdir(parents=True)
            (clips / "Funny" / "Clip.mp4").write_bytes(b"video")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            controller = _FakeController()
            window = MainWindow(
                config_path=cfg_path,
                controller=controller,
                start_timers=False,
            )
            meta_path = window.category_meta_path
            self.assertEqual(meta_path, root / "category_meta.json")
            configure_before = len(controller.configure_calls)

            dialog = CategoryStyleDialog("Funny", "red", "star")
            self.assertEqual(dialog.selected_color(), "red")
            self.assertEqual(dialog.selected_icon(), "star")
            self.assertIn("Funny", dialog.preview_label.text())
            dialog._reset_defaults()
            self.assertEqual(dialog.selected_color(), "blue")
            self.assertEqual(dialog.selected_icon(), "folder")
            dialog.color_combo.setCurrentIndex(dialog.color_combo.findData("green"))
            dialog.icon_combo.setCurrentIndex(dialog.icon_combo.findData("record"))
            dialog._on_accept()
            self.assertEqual(dialog.result_style(), ("green", "record"))
            dialog.deleteLater()

            self.assertTrue(
                window._save_category_style("Funny", "green", "record")
            )
            self.assertTrue(meta_path.is_file())
            self.assertEqual(
                library.load_category_meta(meta_path).get("Funny"),
                {"color": "green", "icon": "record"},
            )
            self.assertEqual(len(controller.configure_calls), configure_before)
            funny_index = window._category_combo.findData("Funny")
            self.assertGreaterEqual(funny_index, 0)
            self.assertFalse(window._category_combo.itemIcon(funny_index).isNull())
            self.assertIn("●", window._category_combo.itemText(funny_index))
            self.assertIn(
                "● Funny",
                window._clip_list.item(0).text(),
            )

            # Renaming the category moves its style metadata.
            window._category_combo.setCurrentIndex(funny_index)
            with (
                mock.patch.object(
                    main_window_module.RenameCategoryDialog,
                    "exec",
                    return_value=main_window_module.QDialog.DialogCode.Accepted,
                ),
                mock.patch.object(
                    main_window_module.RenameCategoryDialog,
                    "result_name",
                    return_value="Clutch",
                ),
            ):
                window._on_rename_category()
            self.assertEqual(
                library.load_category_meta(meta_path).get("Clutch"),
                {"color": "green", "icon": "record"},
            )
            self.assertNotIn("Funny", library.load_category_meta(meta_path))
            self.assertEqual(len(controller.configure_calls), configure_before)

            # Deleting the category removes its style metadata.
            with mock.patch.object(
                main_window_module.QMessageBox,
                "question",
                return_value=main_window_module.QMessageBox.StandardButton.Yes,
            ):
                window._on_delete_category()
            self.assertNotIn(
                "Clutch", library.load_category_meta(meta_path)
            )
            self.assertEqual(len(controller.configure_calls), configure_before)
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_player_controls_resume_frame_hotkeys_and_geometry(self) -> None:
        from unittest import mock

        from PySide6.QtCore import QEvent
        from PySide6.QtGui import QKeyEvent

        from clippiz_win import config, player_state
        from clippiz_win.ui import player as player_module
        from clippiz_win.ui.player import PlayerWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = root / "Clip.mp4"
            clip.write_bytes(b"not a real video")
            cfg_path = root / "config.json"
            positions_path = root / "player_positions.json"
            config.save_config(
                {
                    "player_volume": 42,
                    "player_muted": True,
                    "player_width": 800,
                    "player_height": 500,
                    "player_fullscreen": False,
                    "player_hotkey_play_pause": "P",
                    "player_hotkey_skip_back": "None",
                },
                cfg_path,
            )
            self.assertTrue(
                player_state.save_position(clip, 12.0, positions_path)
            )
            media_info = {
                "width": 1280,
                "height": 720,
                "fps": 25.0,
                "video_codec": "h264",
                "audio_codec": "aac",
                "has_audio": True,
                "duration": 60.0,
            }
            with mock.patch.object(
                player_module.player_utils,
                "probe_media",
                return_value=media_info,
            ):
                player = PlayerWindow(
                    clip,
                    config_path=cfg_path,
                    positions_path=positions_path,
                )
            try:
                player._initial_playback_started = True
                self.assertEqual(player._volume, 42)
                self.assertEqual(player._volume_slider.value(), 42)
                self.assertTrue(player._muted)
                self.assertEqual(player._windowed_size, (800, 500))
                self.assertIn("1280×720", player._media_info_label.text())
                self.assertIn("H.264", player._media_info_label.text())
                self.assertIn("AAC", player._media_info_label.text())
                self.assertEqual(player._fps, 25.0)

                player._on_duration(60000)
                self.assertEqual(player._resume_target_ms, 12000)
                self.assertTrue(player._resume_applied)
                self.assertEqual(player._position_ms, 12000)

                player._position_ms = 2000
                player._skip_forward_btn.click()
                self.assertEqual(player._position_ms, 12000)
                player._skip_back_btn.click()
                self.assertEqual(player._position_ms, 2000)
                player._on_position(59000)
                player._skip(10.0)
                self.assertEqual(player._position_ms, 60000)

                player._position_ms = 1000
                player._frame_forward_btn.click()
                self.assertEqual(player._position_ms, 1040)
                player._frame_back_btn.click()
                self.assertEqual(player._position_ms, 1000)

                player._speed_btn.click()
                self.assertEqual(player._speed, 1.5)
                player._speed_btn.click()
                self.assertEqual(player._speed, 2.0)
                player._speed_btn.click()
                self.assertEqual(player._speed, 0.25)
                self.assertIn("0.25", player._speed_btn.text())

                self.assertFalse(player._loop)
                player._loop_btn.click()
                self.assertTrue(player._loop)
                player._loop_btn.click()
                self.assertFalse(player._loop)

                player._volume_slider.setValue(55)
                self.assertEqual(player._volume, 55)
                self.assertEqual(
                    config.load_config(cfg_path)["player_volume"], 55
                )
                player._mute_btn.click()
                self.assertFalse(player._muted)
                self.assertFalse(
                    config.load_config(cfg_path)["player_muted"]
                )
                player._mute_btn.click()
                self.assertTrue(player._muted)

                with (
                    mock.patch.object(player, "showFullScreen") as fs_mock,
                    mock.patch.object(player, "showNormal") as normal_mock,
                ):
                    player._fullscreen_btn.click()
                    self.assertTrue(player._fullscreen)
                    fs_mock.assert_called_once()
                    self.assertTrue(
                        config.load_config(cfg_path)["player_fullscreen"]
                    )
                    player._fullscreen_btn.click()
                    self.assertFalse(player._fullscreen)
                    normal_mock.assert_called_once()

                # Custom hotkey P triggers play/pause, disabled Left doesn't skip.
                cfg = config.load_config(cfg_path)
                cfg["player_hotkeys_enabled"] = True
                cfg["player_hotkey_play_pause"] = "P"
                cfg["player_hotkey_skip_back"] = "None"
                config.save_config(cfg, cfg_path)
                player.reload_preferences(config.load_config(cfg_path))
                with (
                    mock.patch.object(player, "_toggle_play") as toggle_mock,
                    mock.patch.object(player, "_skip") as skip_mock,
                ):
                    p_event = QKeyEvent(
                        QEvent.Type.KeyPress,
                        Qt.Key.Key_P,
                        Qt.KeyboardModifier.NoModifier,
                    )
                    player.keyPressEvent(p_event)
                    self.assertEqual(toggle_mock.call_count, 1)
                    space_event = QKeyEvent(
                        QEvent.Type.KeyPress,
                        Qt.Key.Key_Space,
                        Qt.KeyboardModifier.NoModifier,
                    )
                    player.keyPressEvent(space_event)
                    self.assertEqual(toggle_mock.call_count, 1)
                    left_event = QKeyEvent(
                        QEvent.Type.KeyPress,
                        Qt.Key.Key_Left,
                        Qt.KeyboardModifier.NoModifier,
                    )
                    player.keyPressEvent(left_event)
                    skip_mock.assert_not_called()
                    cfg["player_hotkeys_enabled"] = False
                    config.save_config(cfg, cfg_path)
                    player.reload_preferences(config.load_config(cfg_path))
                    player.keyPressEvent(p_event)
                    self.assertEqual(toggle_mock.call_count, 1)

                # Save frame runs asynchronously and reports status.
                started = threading.Event()
                release = threading.Event()
                frame_out = root / "Clip-frame-0m02s.jpg"

                def fake_extract(path, position, **kwargs):
                    started.set()
                    release.wait(2.0)
                    frame_out.write_bytes(b"\xff\xd8\xff\xd9jpeg")
                    return frame_out

                player._position_ms = 2500
                with mock.patch.object(
                    player_module.library,
                    "extract_frame",
                    side_effect=fake_extract,
                ) as extract_mock:
                    player._save_frame_btn.click()
                    self.assertFalse(player._save_frame_btn.isEnabled())
                    self.assertTrue(started.wait(2.0))
                    release.set()
                    self.assertTrue(
                        self._wait_for(lambda: not player._saving_frame)
                    )
                self.assertTrue(player._save_frame_btn.isEnabled())
                extract_mock.assert_called_once_with(clip, 2.5)
                self.assertEqual(player._last_saved_frame, frame_out)
                self.assertTrue(frame_out.is_file())
                self.assertIn("Frame saved", player._status_label.text())

                # Exact-end position is clamped just inside the final frame.
                end_out = root / "Clip-frame-0m59s.jpg"
                player._position_ms = 60000
                with mock.patch.object(
                    player_module.library,
                    "extract_frame",
                    return_value=end_out,
                ) as end_extract:
                    player._save_frame()
                    self.assertTrue(
                        self._wait_for(lambda: not player._saving_frame)
                    )
                end_position = end_extract.call_args.args[1]
                self.assertGreaterEqual(end_position, 59.9)
                self.assertLess(end_position, 60.0)

                # Friendly no-frame error is shown in status.
                player._position_ms = 2500
                with mock.patch.object(
                    player_module.library,
                    "extract_frame",
                    side_effect=RuntimeError(
                        "No video frame is available at that position."
                    ),
                ):
                    player._save_frame()
                    self.assertTrue(
                        self._wait_for(lambda: not player._saving_frame)
                    )
                self.assertIn(
                    "No video frame is available at that position.",
                    player._status_label.text(),
                )

                # Natural end clears resume; near start/end positions ignored.
                player_state.save_position(clip, 15.0, positions_path)
                player._loop = False
                player._handle_end_of_media()
                self.assertEqual(
                    player_state.load_positions(positions_path), {}
                )
                player._position_ms = 500
                player._remember_position()
                self.assertEqual(
                    player_state.get_position(clip, positions_path), 0.0
                )
                player._position_ms = 15000
                player._remember_position()
                self.assertEqual(
                    player_state.get_position(clip, positions_path), 15.0
                )
                player._position_ms = 59500
                player._remember_position()
                self.assertEqual(
                    player_state.get_position(clip, positions_path), 0.0
                )

                # Window resize/close persists geometry and stops timers.
                player.resize(840, 520)
                self.app.processEvents()
                player.close()
                self.app.processEvents()
                saved = config.load_config(cfg_path)
                self.assertEqual(saved["player_width"], 840)
                self.assertEqual(saved["player_height"], 520)
            finally:
                if not player._closing:
                    player.close()
                player.deleteLater()
                self.app.processEvents()

    def test_tray_menu_extras_and_save_last_seconds(self) -> None:
        from unittest import mock

        from clippiz_win import config
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            clip = clips / "Replay.mp4"
            clip.write_bytes(b"video")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            controller = _FakeController()
            controller.saved_path = str(clip)
            with mock.patch.object(
                main_window_module.QSystemTrayIcon,
                "isSystemTrayAvailable",
                return_value=True,
            ):
                window = MainWindow(
                    config_path=cfg_path,
                    controller=controller,
                    start_timers=False,
                )
            try:
                self.assertIsNotNone(window._tray)
                menu = window._tray.contextMenu()
                menu_actions = menu.actions()
                labels = [action.text() for action in menu_actions]
                self.assertIn("Save last", labels)
                self.assertIn("Open clips folder", labels)
                save_last_action = next(
                    action for action in menu_actions if action.text() == "Save last"
                )
                self.assertIsNotNone(save_last_action.menu())
                sub_labels = [
                    action.text()
                    for action in save_last_action.menu().actions()
                ]
                self.assertEqual(
                    sub_labels,
                    ["Save last 30 seconds", "Save last 60 seconds"],
                )
                self.assertEqual(
                    window._tray_open_folder_action.text(),
                    "Open clips folder",
                )
                with mock.patch.object(
                    main_window_module.sounds,
                    "play_save_sound",
                    return_value=False,
                ):
                    window._tray_save_last_30_action.trigger()
                    self.assertTrue(
                        self._wait_for(lambda: not window._saving)
                    )
                self.assertEqual(controller.save_seconds[-1], 30)
                self.assertTrue(window._save_btn.isEnabled())

                with mock.patch.object(
                    main_window_module.sounds,
                    "play_save_sound",
                    return_value=False,
                ):
                    response = window.handle_instance_request(
                        {"cmd": "save", "seconds": 60}
                    )
                self.assertTrue(response["ok"], response)
                self.assertEqual(controller.save_seconds[-1], 60)
            finally:
                window._really_quit = True
                window.close()
                window.deleteLater()
                self.app.processEvents()

    def test_profile_switch_effective_config_debounce_and_obs_no_restart(self) -> None:
        from unittest import mock

        from clippiz_win import config, winutil
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        profiles = [
            {
                "name": "Meta",
                "match_process": "meta.exe",
                "category": "MetaCat",
            },
            {
                "name": "Game",
                "match_process": "game*.exe",
                "match_title": "Game",
                "category": "GameCat",
                "capture_fps": 30,
                "buffer_seconds": 90,
                "capture_bitrate_kbps": 8000,
            },
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            cfg_path = root / "config.json"
            config.save_config(
                {
                    "clips_dir": str(clips),
                    "capture_fps": 60,
                    "buffer_seconds": 60,
                    "capture_bitrate_kbps": 12000,
                    "app_profiles_enabled": True,
                    "app_profiles": profiles,
                },
                cfg_path,
            )
            controller = _FakeController()
            window = MainWindow(
                config_path=cfg_path,
                controller=controller,
                start_timers=False,
            )
            controller.state = "running"
            controller.connected = True
            window._apply_status(controller.status())
            controller.start_calls.clear()

            # Metadata-only profile from default has the same capture key and
            # activates immediately without restarting capture.
            window._foreground.observe(
                winutil.ForegroundWindow(10, "meta.exe", "Meta App")
            )
            self.assertFalse(window._refresh_active_profile(now=1.0))
            self.assertEqual(window._active_profile["name"], "Meta")
            self.assertEqual(controller.start_calls, [])
            self.assertIn("Profile: Meta", window._profile_label.text())
            self.assertIn("App profile: Meta", window._status_label.toolTip())
            self.assertEqual(window._effective_cfg()["capture_fps"], 60)

            # Capture-affecting profile change is debounced for ~1s.
            window._foreground.observe(
                winutil.ForegroundWindow(11, "game.exe", "Game Window")
            )
            self.assertFalse(window._refresh_active_profile(now=10.0))
            self.assertEqual(controller.start_calls, [])
            self.assertTrue(window._profile_candidate_active)
            self.assertFalse(window._refresh_active_profile(now=10.5))
            self.assertEqual(controller.start_calls, [])
            # Busy/saving defers applying a pending profile switch.
            self.assertTrue(window._refresh_active_profile(now=11.5))
            self.assertEqual(len(controller.start_calls), 1)
            applied = controller.start_calls[0]
            self.assertEqual(applied["capture_fps"], 30)
            self.assertEqual(applied["buffer_seconds"], 90)
            self.assertEqual(applied["capture_bitrate_kbps"], 8000)
            # Base config stays unchanged.
            self.assertEqual(window.cfg["capture_fps"], 60)
            self.assertEqual(window._effective_cfg()["capture_fps"], 30)
            self.assertEqual(window._active_profile["name"], "Game")

            # Switching back to default needs a restart to restore base capture.
            window._foreground.observe(
                winutil.ForegroundWindow(12, "other.exe", "Other")
            )
            self.assertFalse(window._refresh_active_profile(now=12.0))
            self.assertEqual(len(controller.start_calls), 1)
            self.assertTrue(window._refresh_active_profile(now=13.1))
            self.assertEqual(len(controller.start_calls), 2)
            self.assertEqual(controller.start_calls[-1]["capture_fps"], 60)
            self.assertIsNone(window._active_profile)

            # While saving, a pending capture-profile switch is not applied.
            window._foreground.observe(
                winutil.ForegroundWindow(13, "game.exe", "Game Window")
            )
            self.assertFalse(window._refresh_active_profile(now=20.0))
            window._saving = True
            self.assertFalse(window._refresh_active_profile(now=22.0))
            self.assertEqual(len(controller.start_calls), 2)
            window._saving = False
            self.assertTrue(window._refresh_active_profile(now=22.1))
            self.assertEqual(len(controller.start_calls), 3)

            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

        # Legacy OBS backend never auto-restarts on profile switch.
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            cfg_path = root / "config.json"
            config.save_config(
                {
                    "clips_dir": str(clips),
                    "capture_engine": "obs",
                    "app_profiles": profiles,
                },
                cfg_path,
            )
            controller = _FakeController()
            window = MainWindow(
                config_path=cfg_path,
                controller=controller,
                start_timers=False,
            )
            controller.state = "running"
            window._apply_status(controller.status())
            controller.start_calls.clear()
            window._foreground.observe(
                winutil.ForegroundWindow(20, "game.exe", "Game Window")
            )
            self.assertFalse(window._refresh_active_profile(now=1.0))
            self.assertFalse(window._refresh_active_profile(now=2.1))
            self.assertEqual(controller.start_calls, [])
            self.assertEqual(window._active_profile["name"], "Game")
            self.assertIn(
                "OBS", window.statusBar().currentMessage()
            )
            self.assertEqual(window._effective_cfg()["capture_fps"], 30)
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_profile_template_save_categorizes_and_renames_via_ipc(self) -> None:
        from unittest import mock

        from clippiz_win import config, winutil
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            clip = clips / "Replay.mp4"
            clip.write_bytes(b"video")
            cfg_path = root / "config.json"
            config.save_config(
                {
                    "clips_dir": str(clips),
                    "auto_categorize": True,
                    "clip_name_template": "{profile} {app} {date} {time}",
                    "app_profiles_enabled": True,
                    "app_profiles": [
                        {
                            "name": "Valorant",
                            "match_process": "VALORANT-Win64-Shipping.exe",
                            "match_title": "Valorant",
                            "category": "FPS",
                        }
                    ],
                },
                cfg_path,
            )
            controller = _FakeController()
            controller.saved_path = str(clip)
            window = MainWindow(
                config_path=cfg_path,
                controller=controller,
                start_timers=False,
            )
            foreground = winutil.ForegroundWindow(
                30, "VALORANT-Win64-Shipping.exe", "Valorant"
            )
            window._foreground._query = lambda: foreground
            window._foreground.observe(foreground)
            with mock.patch.object(
                main_window_module.sounds, "play_save_sound", return_value=False
            ):
                response = window.handle_instance_request({"cmd": "save"})
            self.assertTrue(response["ok"], response)
            final = Path(response["path"])
            self.assertEqual(final.parent, clips / "FPS")
            self.assertTrue(final.is_file())
            self.assertFalse(clip.exists())
            self.assertIn("Valorant", final.name)
            self.assertIn("VALORANT-Win64-Shipping.exe", final.name)
            self.assertEqual(final.suffix, ".mp4")
            self.assertRegex(
                final.name,
                r"^Valorant VALORANT-Win64-Shipping\.exe \d{4}-\d{2}-\d{2} \d{6}\.mp4$",
            )
            self.assertTrue(
                any(c.name == final.name for c in window._clips)
            )
            self.assertIn("Clip saved", window.statusBar().currentMessage())
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_settings_apps_tab_template_and_profile_editing(self) -> None:
        from unittest import mock

        from clippiz_win import config
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui import profile_dialog as profile_dialog_module
        from clippiz_win.ui import settings_dialog as settings_module
        from clippiz_win.ui.main_window import MainWindow
        from clippiz_win.ui.profile_dialog import ProfileDialog
        from clippiz_win.ui.settings_dialog import SettingsDialog

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            cfg_path = root / "config.json"
            config.save_config(
                {
                    "clips_dir": str(clips),
                    "clip_name_template": "{app} {time}",
                    "app_profiles_enabled": True,
                    "app_profiles": [
                        {
                            "name": "Game",
                            "match_process": "game*.exe",
                            "category": "Games",
                            "capture_fps": 30,
                        }
                    ],
                },
                cfg_path,
            )
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            dialog = SettingsDialog(window.cfg, window)
            self.assertEqual(dialog._clip_name_template.text(), "{app} {time}")
            self.assertTrue(dialog._app_profiles_enabled.isChecked())
            self.assertEqual(dialog._profile_list.count(), 1)
            self.assertIn("Game", dialog._profile_list.item(0).text())
            self.assertIn("30 fps", dialog._profile_list.item(0).text())
            self.assertEqual(dialog._app_profiles[0]["category"], "Games")

            # Invalid template is rejected with a warning and not accepted.
            dialog._clip_name_template.setText("{bad}")
            self.assertFalse(dialog._validate_template_field())
            self.assertIn("Unknown", dialog._template_status_label.text())
            dialog._on_accept()
            self.assertFalse(dialog._error_banner.isHidden())
            self.assertIn("Unknown", dialog._error_banner.text())
            self.assertNotEqual(
                dialog.result(), SettingsDialog.DialogCode.Accepted
            )
            dialog._clip_name_template.setText("{app} {profile}")

            # Add/edit/delete profiles through the dialog buttons.
            added = {
                "name": "Added",
                "match_process": "add.exe",
                "match_title": "",
                "category": "AddedCat",
                "buffer_seconds": None,
                "capture_fps": None,
                "capture_bitrate_kbps": None,
                "capture_audio_device": None,
                "capture_mic_device": None,
            }
            edited = {**added, "name": "Edited", "capture_fps": 45}

            class _FakeProfileDialog:
                DialogCode = ProfileDialog.DialogCode

                def __init__(self, profile=None, categories=None, parent=None):
                    self.profile = profile

                def exec(self):
                    return ProfileDialog.DialogCode.Accepted

                def result_profile(self):
                    return dict(added) if self.profile is None else dict(edited)

            with mock.patch.object(
                settings_module, "ProfileDialog", _FakeProfileDialog
            ):
                dialog._add_profile()
                self.assertEqual(len(dialog._app_profiles), 2)
                self.assertEqual(dialog._profile_list.currentRow(), 1)
                dialog._edit_profile()
                self.assertEqual(dialog._app_profiles[1]["name"], "Edited")
                self.assertEqual(dialog._app_profiles[1]["capture_fps"], 45)
                dialog._profile_list.setCurrentRow(1)
                dialog._delete_profile()
                self.assertEqual(len(dialog._app_profiles), 1)
                self.assertEqual(dialog._profile_list.count(), 1)

            dialog._on_accept()
            result = dialog.result_config()
            self.assertEqual(result["clip_name_template"], "{app} {profile}")
            self.assertEqual(len(result["app_profiles"]), 1)
            self.assertEqual(result["app_profiles"][0]["name"], "Game")
            self.assertTrue(result["app_profiles_enabled"])
            dialog.deleteLater()

            # Direct profile editor validation and roundtrip.
            editor = ProfileDialog(None, ["Existing"])
            editor._on_accept()
            self.assertIn("process wildcard", editor._error_label.text())
            editor.name_edit.setText("My Game")
            editor._on_accept()
            self.assertIn("process wildcard", editor._error_label.text())
            editor.match_process_edit.setText("C:\\Games\\MyGame.exe")
            editor.match_title_edit.setText("My Game")
            editor.category_combo.setEditText("bad/name")
            editor._on_accept()
            self.assertIn("Category name is invalid", editor._error_label.text())
            editor.category_combo.setEditText("MyCategory")
            editor.buffer_seconds.setValue(3)
            editor._on_accept()
            self.assertIn("Buffer seconds", editor._error_label.text())
            editor.buffer_seconds.setValue(90)
            editor.capture_fps.setValue(45)
            editor.capture_bitrate.setValue(9000)
            editor.audio_device.setText("Speakers")
            editor.mic_device.setText("")
            editor._on_accept()
            profile = editor.result_profile()
            self.assertEqual(profile["name"], "My Game")
            self.assertEqual(profile["match_process"], "MyGame.exe")
            self.assertEqual(profile["match_title"], "My Game")
            self.assertEqual(profile["category"], "MyCategory")
            self.assertEqual(profile["buffer_seconds"], 90)
            self.assertEqual(profile["capture_fps"], 45)
            self.assertEqual(profile["capture_bitrate_kbps"], 9000)
            self.assertEqual(profile["capture_audio_device"], "Speakers")
            self.assertIsNone(profile["capture_mic_device"])
            editor.deleteLater()
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_capture_source_settings_validation_and_status(self) -> None:
        from unittest import mock

        from clippiz_win import config, winutil
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui import settings_dialog as settings_module
        from clippiz_win.ui.main_window import MainWindow
        from clippiz_win.ui.settings_dialog import SettingsDialog

        windows = [
            winutil.WindowInfo(111, "Game Window", "game.exe", 123),
            winutil.WindowInfo(222, "Other App", "other.exe", 124),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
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
            with mock.patch.object(
                settings_module.winutil, "list_windows", return_value=windows
            ):
                dialog = SettingsDialog(window.cfg, window)
            self.assertEqual(dialog._capture_mode.currentData(), "fullscreen")
            self.assertEqual(dialog._window_combo.count(), 3)
            self.assertIn(
                "Game Window", dialog._window_combo.itemText(1)
            )
            self.assertIn("game.exe", dialog._window_combo.itemText(1))
            dialog._capture_mode.setCurrentIndex(
                dialog._capture_mode.findData("window")
            )
            dialog._window_combo.setCurrentIndex(
                self._combo_index(dialog._window_combo, 1)
            )
            dialog._on_accept()
            result = dialog.result_config()
            self.assertEqual(result["capture_mode"], "window")
            self.assertEqual(result["capture_window_id"], 111)
            self.assertEqual(result["capture_window_title"], "Game Window")
            dialog.deleteLater()

            # OBS legacy disables capture source controls with a note.
            with mock.patch.object(
                settings_module.winutil, "list_windows", return_value=windows
            ):
                obs_dialog = SettingsDialog(window.cfg, window)
            obs_dialog._engine.setCurrentIndex(
                obs_dialog._engine.findData("obs")
            )
            self.assertFalse(obs_dialog._capture_mode.isEnabled())
            self.assertFalse(obs_dialog._window_combo.isEnabled())
            self.assertFalse(obs_dialog._refresh_windows_btn.isEnabled())
            self.assertIn("OBS", obs_dialog._window_status_label.text())
            obs_dialog.deleteLater()

            # Missing saved window is shown and rejected until changed.
            config.save_config(
                {
                    "clips_dir": str(clips),
                    "capture_mode": "window",
                    "capture_window_id": 999,
                    "capture_window_title": "Closed Window",
                },
                cfg_path,
            )
            window.cfg = config.load_config(cfg_path)
            with mock.patch.object(
                settings_module.winutil, "list_windows", return_value=windows
            ):
                missing_dialog = SettingsDialog(window.cfg, window)
            missing_texts = [
                missing_dialog._window_combo.itemText(i)
                for i in range(missing_dialog._window_combo.count())
            ]
            self.assertTrue(
                any(
                    "Closed Window" in text and "not currently open" in text
                    for text in missing_texts
                )
            )
            missing_dialog._on_accept()
            self.assertFalse(missing_dialog._error_banner.isHidden())
            self.assertIn(
                "not currently open", missing_dialog._error_banner.text()
            )
            missing_dialog.deleteLater()

            # Main window status/start use effective window source.
            window.cfg = config.load_config(cfg_path)
            window.cfg["capture_window_title"] = "Game Window"
            self.assertEqual(
                window._capture_source_description(),
                "Window: Game Window",
            )
            running_status = controller.status()
            running_status.update(
                state="running", message="recording", connected=True
            )
            window._apply_status(running_status)
            self.assertIn(
                "Capturing — Window: Game Window",
                window._status_label.text(),
            )
            self.assertIn(
                "Capture source: Window: Game Window",
                window._status_label.toolTip(),
            )
            controller.state = "disconnected"
            controller.connected = False
            window._apply_status(controller.status())
            with mock.patch.object(
                window._foreground, "poll", return_value=None
            ):
                window._on_toggle_capture()
            self.assertEqual(
                controller.start_calls[-1]["capture_mode"], "window"
            )
            self.assertEqual(
                controller.start_calls[-1]["capture_window_title"],
                "Game Window",
            )
            self.assertIn(
                "Window: Game Window", window.statusBar().currentMessage()
            )
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    @staticmethod
    def _combo_index(combo, data):
        for index in range(combo.count()):
            if combo.itemData(index) == data:
                return index
        return -1

    def test_copy_selected_clips_async_conversion_and_guards(self) -> None:
        from unittest import mock

        from clippiz_win import config, share
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips_dir = root / "clips"
            clips_dir.mkdir()
            first = clips_dir / "A.mp4"
            second = clips_dir / "B.mkv"
            third = clips_dir / "C.mov"
            first.write_bytes(b"a")
            second.write_bytes(b"b")
            third.write_bytes(b"c")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips_dir)}, cfg_path)
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            self.assertEqual(window._clip_list.count(), 3)
            # Select all clips; order should follow gallery order.
            for index in range(window._clip_list.count()):
                window._clip_list.item(index).setSelected(True)
            selected = window._selected_clips()
            self.assertEqual(len(selected), 3)
            self.assertTrue(window._batch_copy_btn.isEnabled())
            converted = [
                root / "converted" / f"{clip.path.stem}.mp4"
                for clip in selected
            ]

            def fake_prepare(path):
                source = Path(path)
                return converted[
                    next(
                        i
                        for i, clip in enumerate(selected)
                        if clip.path == source
                    )
                ]

            with (
                mock.patch.object(
                    main_window_module.share,
                    "prepare_mp4_for_paste",
                    side_effect=fake_prepare,
                ) as prepare_mock,
                mock.patch.object(
                    main_window_module.share,
                    "copy_files_to_clipboard",
                ) as copy_mock,
                mock.patch.object(
                    window._pool, "start", side_effect=lambda job, *args: job.run()
                ),
            ):
                window._on_copy_selected_clips()
            self.assertEqual(prepare_mock.call_count, 3)
            self.assertEqual(
                [call.args[0] for call in prepare_mock.call_args_list],
                [clip.path for clip in selected],
            )
            copy_mock.assert_called_once_with(
                converted, hwnd=int(window.winId())
            )
            self.assertIn(
                "Copied 3 clips to clipboard",
                window.statusBar().currentMessage(),
            )
            self.assertIsNone(window._copy_job)
            self.assertTrue(window._batch_copy_btn.isEnabled())

            # Any conversion failure must not touch the clipboard.
            calls = {"n": 0}

            def fail_second(path):
                calls["n"] += 1
                if calls["n"] == 2:
                    raise share.ShareError("conversion failed")
                return Path(path)

            with (
                mock.patch.object(
                    main_window_module.share,
                    "prepare_mp4_for_paste",
                    side_effect=fail_second,
                ),
                mock.patch.object(
                    main_window_module.share,
                    "copy_files_to_clipboard",
                ) as copy_mock,
                mock.patch.object(
                    main_window_module.QMessageBox, "warning"
                ) as warning,
                mock.patch.object(
                    window._pool, "start", side_effect=lambda job, *args: job.run()
                ),
            ):
                window._on_copy_selected_clips()
            copy_mock.assert_not_called()
            warning.assert_called_once()
            self.assertIn("conversion failed", warning.call_args.args[2])

            # In-progress guard prevents overlapping copy requests.
            window._copy_job = object()
            with mock.patch.object(
                main_window_module.share, "prepare_mp4_for_paste"
            ) as prepare_mock:
                window._on_copy_selected_clips()
            prepare_mock.assert_not_called()
            self.assertIn(
                "already being prepared", window.statusBar().currentMessage()
            )
            window._copy_job = None
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_merge_selected_ui_success_error_and_conflict_guards(self) -> None:
        from unittest import mock

        from clippiz_win import config
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips_dir = root / "clips"
            clips_dir.mkdir()
            a = clips_dir / "A.mp4"
            b = clips_dir / "B.mp4"
            c = clips_dir / "C.mp4"
            for path in (a, b, c):
                path.write_bytes(path.stem.encode())
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips_dir)}, cfg_path)
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            self.assertFalse(window._batch_merge_btn.isEnabled())
            for index in range(window._clip_list.count()):
                item = window._clip_list.item(index)
                path = str(item.data(Qt.ItemDataRole.UserRole))
                if path in (str(a), str(b)):
                    item.setSelected(True)
            selected = window._selected_clips()
            self.assertEqual(len(selected), 2)
            self.assertTrue(window._batch_merge_btn.isEnabled())

            started = threading.Event()
            release = threading.Event()
            merge_paths: list[list[Path]] = []

            def fake_merge(paths, **kwargs):
                merge_paths.append([Path(p) for p in paths])
                started.set()
                release.wait(3.0)
                output = clips_dir / f"{Path(paths[0]).stem}-merged.mp4"
                output.write_bytes(b"merged")
                return output

            with mock.patch.object(
                main_window_module.library,
                "merge_clips",
                side_effect=fake_merge,
            ):
                window._on_merge_selected_clips()
                self.assertTrue(window._merging)
                self.assertFalse(window._batch_merge_btn.isEnabled())
                self.assertFalse(window._trim_progress.isHidden())
                self.assertTrue(started.wait(2.0))
                # Duplicate request is rejected while merging.
                window._on_merge_selected_clips()
                self.assertIn(
                    "already in progress",
                    window.statusBar().currentMessage(),
                )
                release.set()
                self.assertTrue(self._wait_for(lambda: not window._merging))
            self.assertEqual(len(merge_paths), 1)
            self.assertEqual(
                merge_paths[0],
                [clip.path for clip in selected],
            )
            merged = clips_dir / f"{Path(selected[0].path).stem}-merged.mp4"
            self.assertTrue(merged.is_file())
            self.assertTrue(a.is_file())
            self.assertTrue(b.is_file())
            self.assertEqual(window._clip_list.count(), 4)
            self.assertTrue(window._trim_progress.isHidden())
            self.assertIn(
                "Merged clip saved", window.statusBar().currentMessage()
            )

            # Error path reports clearly and preserves clips.
            for index in range(window._clip_list.count()):
                item = window._clip_list.item(index)
                path = str(item.data(Qt.ItemDataRole.UserRole))
                if path in (str(a), str(b)):
                    item.setSelected(True)
            with (
                mock.patch.object(
                    main_window_module.library,
                    "merge_clips",
                    side_effect=RuntimeError("merge exploded"),
                ),
                mock.patch.object(
                    main_window_module.QMessageBox, "warning"
                ) as warning,
            ):
                window._on_merge_selected_clips()
                self.assertTrue(
                    self._wait_for(lambda: not window._merging)
                )
            warning.assert_called_once()
            self.assertIn("Merge failed", window.statusBar().currentMessage())
            self.assertTrue(a.is_file())
            self.assertTrue(b.is_file())

            # Conflict guard while saving/trimming.
            window._saving = True
            with mock.patch.object(
                main_window_module.library, "merge_clips"
            ) as merge_mock:
                window._on_merge_selected_clips()
            merge_mock.assert_not_called()
            self.assertIn(
                "Wait for the current", window.statusBar().currentMessage()
            )
            window._saving = False
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_ipc_status_capture_restart_reload_and_quit(self) -> None:
        from unittest import mock

        from clippiz_win import config, winutil
        from clippiz_win.obs import ObsError
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            cfg_path = root / "config.json"
            config.save_config(
                {
                    "clips_dir": str(clips),
                    "capture_fps": 60,
                    "hotkey": "Ctrl+Shift+S",
                },
                cfg_path,
            )
            controller = _FakeController()
            window = MainWindow(
                config_path=cfg_path,
                controller=controller,
                start_timers=False,
            )
            window._foreground.observe(
                winutil.ForegroundWindow(1, "game.exe", "Game")
            )
            window._active_profile = {"name": "Game Profile"}
            window._update_profile_ui()

            status = window.handle_instance_request({"cmd": "status"})
            self.assertTrue(status["ok"])
            self.assertTrue(status["running"])
            self.assertEqual(status["capture_source"], "Full desktop")
            self.assertEqual(status["active_profile"], "Game Profile")
            self.assertEqual(status["config_path"], str(cfg_path))
            self.assertEqual(status["clips_dir"], str(clips))
            self.assertEqual(status["hotkey"], "Ctrl+Shift+S")
            self.assertFalse(status["busy"])
            self.assertEqual(status["saved_counter"], 0)
            self.assertIn("last_saved_path", status)

            # start-capture / stop-capture / restart through IPC.
            with mock.patch.object(
                main_window_module.QMessageBox, "warning"
            ) as warning:
                started = window.handle_instance_request(
                    {"cmd": "start-capture"}
                )
                self.assertTrue(started["ok"], started)
                self.assertEqual(started["state"], "running")
                self.assertEqual(controller.start_calls[-1]["capture_fps"], 60)
                stopped = window.handle_instance_request(
                    {"cmd": "stop-capture"}
                )
                self.assertTrue(stopped["ok"], stopped)
                self.assertEqual(stopped["state"], "connected")
                self.assertEqual(len(controller.stop_calls), 1)
                restarted = window.handle_instance_request(
                    {"cmd": "restart"}
                )
                self.assertTrue(restarted["ok"], restarted)
                self.assertTrue(restarted["restarted"])
                self.assertEqual(restarted["state"], "running")
                self.assertEqual(len(controller.start_calls), 2)
                warning.assert_not_called()

            # Capture errors are structured IPC errors, never modal dialogs.
            controller.start = mock.Mock(
                side_effect=ObsError("Selected capture window is not open")
            )
            with mock.patch.object(
                main_window_module.QMessageBox, "warning"
            ) as warning:
                failed = window.handle_instance_request(
                    {"cmd": "start-capture"}
                )
            self.assertFalse(failed["ok"])
            self.assertIn("Selected capture window", failed["error"])
            warning.assert_not_called()
            controller.start = mock.Mock(
                side_effect=lambda cfg: (
                    controller.start_calls.append(dict(cfg)),
                    setattr(controller, "state", "running"),
                    setattr(controller, "connected", True),
                    controller.status(),
                )[-1]
            )

            # Reload applies new config, refreshes UI, and restarts capture.
            config.save_config(
                {
                    "clips_dir": str(clips),
                    "capture_fps": 45,
                    "hotkey": "Ctrl+Alt+F9",
                    "clip_name_template": "{app} {date}",
                    "gallery_search": "clue",
                },
                cfg_path,
            )
            controller.state = "running"
            controller.connected = True
            controller.start_calls.clear()
            controller.configure_calls.clear()
            reloaded = window.handle_instance_request({"cmd": "reload"})
            self.assertTrue(reloaded["ok"], reloaded)
            self.assertIn("capture_fps", reloaded["changed"])
            self.assertIn("hotkey", reloaded["changed"])
            self.assertIn("clip_name_template", reloaded["changed"])
            self.assertTrue(reloaded["restarted"])
            self.assertEqual(controller.configure_calls[-1]["capture_fps"], 45)
            self.assertEqual(controller.start_calls[-1]["capture_fps"], 45)
            self.assertEqual(window.cfg["capture_fps"], 45)
            self.assertEqual(window.cfg["hotkey"], "Ctrl+Alt+F9")
            self.assertEqual(window._search_edit.text(), "clue")
            self.assertIn("Reloaded", window.statusBar().currentMessage())

            # Busy reload returns a clear error instead of blocking.
            window._saving = True
            busy = window.handle_instance_request({"cmd": "reload"})
            self.assertFalse(busy["ok"])
            self.assertIn("save is in progress", busy["error"])
            window._saving = False

            # Reload with no changes reports an empty changed list.
            controller.configure_calls.clear()
            controller.start_calls.clear()
            no_change = window.handle_instance_request({"cmd": "reload"})
            self.assertTrue(no_change["ok"], no_change)
            self.assertEqual(no_change["changed"], [])
            self.assertFalse(no_change["restarted"])

            # Invalid config on reload returns a clear error and does not reset.
            broken_bytes = b"{not valid json"
            cfg_path.write_bytes(broken_bytes)
            bad_reload = window.handle_instance_request({"cmd": "reload"})
            self.assertFalse(bad_reload["ok"])
            self.assertIn("Could not reload config", bad_reload["error"])
            self.assertEqual(cfg_path.read_bytes(), broken_bytes)
            self.assertEqual(window.cfg["capture_fps"], 45)

            # Quit schedules the app shutdown and returns a structured reply.
            with mock.patch.object(window, "_quit_app") as quit_mock:
                response = window.handle_instance_request({"cmd": "quit"})
                self.assertTrue(response["ok"])
                self.assertTrue(
                    self._wait_for(lambda: quit_mock.called, timeout=1.0)
                )

            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()


    def test_status_timer_skips_controller_while_save_is_in_progress(self) -> None:
        from unittest import mock

        from PySide6.QtCore import QTimer

        from clippiz_win import config
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        class _BlockingController(_FakeController):
            def __init__(self) -> None:
                super().__init__()
                self.save_started = threading.Event()
                self.save_release = threading.Event()
                self.refresh_calls = 0

            def refresh(self, cfg, allow_launch=False):
                self.refresh_calls += 1
                return super().refresh(cfg, allow_launch=allow_launch)

            def save(self, cfg, *, seconds=None):
                self.save_started.set()
                self.save_release.wait(3.0)
                return super().save(cfg, seconds=seconds)

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            clip = clips / "Replay.mp4"
            clip.write_bytes(b"video")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            controller = _BlockingController()
            controller.saved_path = str(clip)
            window = MainWindow(
                config_path=cfg_path,
                controller=controller,
                start_timers=False,
            )
            timer = QTimer()
            timer.setInterval(20)
            timer.timeout.connect(window._poll_status)
            with mock.patch.object(
                main_window_module.sounds, "play_save_sound", return_value=False
            ):
                timer.start()
                try:
                    window._on_save_clip()
                    self.assertTrue(controller.save_started.wait(2.0))
                    self.assertTrue(window._saving)
                    deadline = time.monotonic() + 0.3
                    while time.monotonic() < deadline:
                        self.app.processEvents()
                        time.sleep(0.01)
                    self.assertEqual(controller.refresh_calls, 0)
                    controller.save_release.set()
                    self.assertTrue(self._wait_for(lambda: not window._saving))
                    self.assertTrue(
                        self._wait_for(
                            lambda: controller.refresh_calls > 0, timeout=1.0
                        )
                    )
                finally:
                    timer.stop()
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_search_typing_debounce_and_immediate_programmatic_filter(self) -> None:
        from unittest import mock

        from clippiz_win import config
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            (clips / "Alpha.mp4").write_bytes(b"a")
            (clips / "Beta.mp4").write_bytes(b"b")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            window._search_edit.setText("Alpha")
            self.assertEqual(window._clip_list.count(), 1)
            self.assertEqual(
                config.load_config(cfg_path)["gallery_search"], "Alpha"
            )
            with mock.patch.object(
                window, "_defer_search_change", return_value=True
            ):
                window._search_edit.setText("Beta")
            self.assertTrue(window._search_debounce_timer.isActive())
            self.assertEqual(
                config.load_config(cfg_path)["gallery_search"], "Alpha"
            )
            window._search_debounce_timer.stop()
            window._apply_search_change()
            self.assertEqual(
                config.load_config(cfg_path)["gallery_search"], "Beta"
            )
            self.assertEqual(window._clip_list.count(), 1)
            self.assertEqual(window._clips[0].name, "Beta.mp4")
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()

    def test_theme_stylesheet_has_refined_surface_selectors(self) -> None:
        from clippiz_win.ui import theme

        sheet = theme.STYLESHEET
        for selector in (
            "QPushButton#saveClipButton",
            "QFrame#selectionBar",
            "QPushButton#chip",
            "QPushButton#playPill",
            "QLabel#statusDot",
            "QLabel#toast",
            "QPushButton#stagePlayButton",
            "QSlider#playerSeek",
            "QFrame#playerStage",
            "QFrame#controlBar",
        ):
            with self.subTest(selector=selector):
                self.assertIn(selector, sheet)
        self.assertIsNotNone(theme.brand_pixmap(42))
        self.assertFalse(theme.category_swatch_icon("green", "star").isNull())


    def test_windows_hotkey_native_event_filter_handles_msg_safely(self) -> None:
        import sys

        if sys.platform != "win32":
            self.skipTest("Windows only")
        import ctypes
        from ctypes import wintypes

        from clippiz_win.ui.hotkey_filter import WinHotkeyFilter

        fired = []
        filter_obj = WinHotkeyFilter(0x434C, lambda: fired.append(True))
        msg = wintypes.MSG()
        msg.message = 0x0312
        msg.wParam = 0x434C
        handled, result = filter_obj.nativeEventFilter(
            b"windows_generic_MSG", ctypes.addressof(msg)
        )
        self.assertTrue(handled)
        self.assertEqual(result, 0)
        self.assertEqual(fired, [True])
        handled, _result = filter_obj.nativeEventFilter(
            b"windows_other_MSG", ctypes.addressof(msg)
        )
        self.assertFalse(handled)
        self.assertEqual(fired, [True])
        msg.wParam = 0x1234
        handled, _result = filter_obj.nativeEventFilter(
            b"windows_generic_MSG", ctypes.addressof(msg)
        )
        self.assertFalse(handled)

    def test_quit_defers_while_trim_is_running_and_skips_error_modal(self) -> None:
        from unittest import mock

        from clippiz_win import config
        from clippiz_win.ui import main_window as main_window_module
        from clippiz_win.ui.main_window import MainWindow

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            clip = clips / "Replay.mp4"
            clip.write_bytes(b"video")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            window = MainWindow(
                config_path=cfg_path,
                controller=_FakeController(),
                start_timers=False,
            )
            window._trimming_paths.add(str(clip))
            window._quit_app()
            self.assertFalse(window._really_quit)
            self.assertTrue(window._quit_after_trim)
            self.assertEqual(window._trim_jobs, [])
            window._trimming_paths.clear()
            with (
                mock.patch.object(window, "_quit_app") as quit_mock,
                mock.patch.object(
                    main_window_module.QMessageBox, "warning"
                ) as warning,
            ):
                window._finish_trim(None, "trim failed", str(clip))
            quit_mock.assert_called_once()
            warning.assert_not_called()
            self.assertFalse(window._quit_after_trim)
            window._really_quit = True
            window.close()
            window.deleteLater()
            self.app.processEvents()


    def test_custom_theme_folder_branding_apply_reload_and_open_folder(self) -> None:
        from unittest import mock

        from PySide6.QtGui import QPalette

        from clippiz_win import config, paths
        from clippiz_win.ui import player as player_module
        from clippiz_win.ui import settings_dialog as settings_module
        from clippiz_win.ui import theme
        from clippiz_win.ui.main_window import MainWindow
        from clippiz_win.ui.player import PlayerWindow
        from clippiz_win.ui.settings_dialog import SettingsDialog

        icon_svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
            '<rect width="64" height="64" rx="12" fill="#e11d48"/>'
            '<circle cx="32" cy="32" r="14" fill="#ffffff"/></svg>'
        )
        saved_sheet = self.app.styleSheet()
        saved_palette = self.app.palette()
        saved_icon = self.app.windowIcon()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            clips = root / "clips"
            clips.mkdir()
            (clips / "Clip.mp4").write_bytes(b"video")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            try:
                with mock.patch.object(paths, "data_dir", return_value=data):
                    self.assertTrue(theme.ensure_theme_folder())
                    theme_dir = paths.theme_dir()
                    self.assertTrue((theme_dir / "theme.json").is_file())
                    self.assertTrue((theme_dir / "README.md").is_file())
                    icon_path = theme_dir / "icon.svg"
                    icon_path.write_text(icon_svg, encoding="utf-8")
                    manifest = theme_dir / "theme.json"
                    manifest.write_text(
                        __import__("json").dumps(
                            {
                                "name": "Ocean Rose",
                                "app_name": "My Clippiz",
                                "accent": "#e11d48",
                                "background": "#081018",
                                "background_alt": "#12233a",
                                "surface": "#101828",
                                "surface_alt": "#17233a",
                                "text": "#f0f9ff",
                                "icon": "icon.svg",
                                "background_image": "",
                            }
                        ),
                        encoding="utf-8",
                    )
                    palette = theme.reload_theme()
                    self.assertEqual(palette["app_name"], "My Clippiz")
                    self.assertIn("#e11d48", self.app.styleSheet())
                    self.assertIn("#081018", self.app.styleSheet())
                    self.assertEqual(
                        self.app.palette()
                        .color(QPalette.ColorRole.Highlight)
                        .name()
                        .lower(),
                        "#e11d48",
                    )
                    self.assertFalse(theme.app_icon().isNull())

                    window = MainWindow(
                        config_path=cfg_path,
                        controller=_FakeController(),
                        start_timers=False,
                    )
                    self.assertEqual(window.windowTitle(), "My Clippiz")
                    self.assertEqual(window._app_title_label.text(), "My Clippiz")
                    self.assertFalse(window._brand_logo_label.pixmap().isNull())
                    dialog = SettingsDialog(window.cfg, window)
                    self.assertEqual(dialog.windowTitle(), "My Clippiz Settings")
                    self.assertEqual(dialog._heading.text(), "Settings")
                    self.assertEqual(
                        dialog._theme_status_label.text(), "Theme: Ocean Rose"
                    )
                    self.assertEqual(dialog._open_theme_btn.text(), "Open folder")
                    self.assertEqual(dialog._reload_theme_btn.text(), "Reload theme")

                    with mock.patch.object(
                        settings_module.winutil, "open_path"
                    ) as open_mock:
                        dialog._open_theme_folder()
                    open_mock.assert_called_once_with(theme_dir)
                    self.assertEqual(
                        __import__("json").loads(
                            manifest.read_text(encoding="utf-8")
                        )["app_name"],
                        "My Clippiz",
                    )

                    player = None
                    try:
                        with mock.patch.object(
                            player_module.player_utils,
                            "probe_media",
                            return_value={
                                "width": 1280,
                                "height": 720,
                                "fps": 30.0,
                                "video_codec": "h264",
                                "audio_codec": "aac",
                                "has_audio": True,
                                "duration": 2.0,
                            },
                        ):
                            player = PlayerWindow(
                                clips / "Clip.mp4",
                                config_path=cfg_path,
                                positions_path=root / "positions.json",
                            )
                        window._players.append(player)
                        self.assertEqual(
                            player.windowTitle(), "My Clippiz — Clip.mp4"
                        )
                        self.assertIn("MY CLIPPIZ", player._brand_label.text())

                        manifest.write_text(
                            __import__("json").dumps(
                                {
                                    "name": "Emerald",
                                    "app_name": "Reloaded Clippiz",
                                    "accent": "#22c55e",
                                    "background": "#03131a",
                                    "icon": "icon.svg",
                                }
                            ),
                            encoding="utf-8",
                        )
                        dialog._reload_theme()
                        self.assertIn("#22c55e", self.app.styleSheet())
                        self.assertEqual(
                            self.app.palette()
                            .color(QPalette.ColorRole.Highlight)
                            .name()
                            .lower(),
                            "#22c55e",
                        )
                        self.assertEqual(window.windowTitle(), "Reloaded Clippiz")
                        self.assertEqual(
                            window._app_title_label.text(), "Reloaded Clippiz"
                        )
                        self.assertEqual(
                            dialog.windowTitle(), "Reloaded Clippiz Settings"
                        )
                        self.assertEqual(
                            dialog._theme_status_label.text(), "Theme: Emerald"
                        )
                        self.assertIn(
                            "Theme reloaded: Emerald",
                            dialog._theme_feedback_label.text(),
                        )
                        self.assertEqual(
                            player.windowTitle(),
                            "Reloaded Clippiz — Clip.mp4",
                        )
                        self.assertIn("RELOADED CLIPPIZ", player._brand_label.text())
                        self.assertIn(
                            "Theme reloaded: Emerald",
                            window.statusBar().currentMessage(),
                        )
                        # ensure reload/ensure did not clobber user theme files.
                        self.assertIn(
                            "Reloaded Clippiz",
                            manifest.read_text(encoding="utf-8"),
                        )
                        self.assertEqual(
                            icon_path.read_text(encoding="utf-8"), icon_svg
                        )
                    finally:
                        if player is not None:
                            player.close()
                        dialog.close()
                        dialog.deleteLater()
                        window._really_quit = True
                        window.close()
                        window.deleteLater()
                        self.app.processEvents()
            finally:
                theme._ACTIVE_PALETTE = None
                theme._ACTIVE_PALETTE_KEY = None
                theme._BACKGROUND_PIXMAP_CACHE = None
                self.app.setStyleSheet(saved_sheet)
                self.app.setPalette(saved_palette)
                self.app.setWindowIcon(saved_icon)


if __name__ == "__main__":
    unittest.main()
