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

    def configure(self, cfg) -> None:
        self.cfg = dict(cfg)

    def refresh(self, cfg, allow_launch=False):
        self.configure(cfg)
        return self.status()

    def start(self, cfg):
        self.configure(cfg)
        self.state = "running"
        self.message = "Replay Buffer is recording"
        return self.status()

    def stop(self, cfg):
        self.configure(cfg)
        self.state = "connected"
        self.message = "OBS connected — Replay Buffer stopped"
        return self.status()

    def save(self, cfg):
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
                window._category_combo.count(), 4
            )  # All, Uncategorized, Favorites, Funny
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
            dialog._engine.setCurrentIndex(dialog._engine.findData("obs"))
            self.assertFalse(dialog._buffer_seconds.isEnabled())
            self.assertFalse(dialog._detect_audio_btn.isEnabled())
            self.assertTrue(dialog._host.isEnabled())
            dialog.deleteLater()
            controller.state = "running"
            window._apply_status(controller.status())
            self.assertEqual(window._capture_btn.text(), "Stop Capture")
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
            window._search_edit.setText("")
            self.assertEqual(window._clip_list.count(), 3)

            # All six sort modes are available and persisted.
            self.assertEqual(window._sort_combo.count(), 6)
            for label, mode in (
                ("Oldest first", "oldest"),
                ("Name A-Z", "name_asc"),
                ("Name Z-A", "name_desc"),
                ("Largest first", "largest"),
                ("Smallest first", "smallest"),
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
            saved_cfg = config.load_config(cfg_path)
            self.assertEqual(saved_cfg["gallery_filter"], "Funny")
            self.assertEqual(saved_cfg["gallery_sort"], "name_asc")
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
            with mock.patch.object(
                main_window_module.QInputDialog,
                "getItem",
                return_value=("Funny", True),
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
            for wanted in (
                "Play",
                "Trim clip…",
                "Copy clip to clipboard",
                "Open in folder",
                "Copy path",
                "Rename…",
                "Remove from favorites",
                "Move to category…",
                "Delete clip",
            ):
                self.assertIn(wanted, labels)

            # Renaming the category remaps favorite keys.
            with mock.patch.object(
                main_window_module.QInputDialog,
                "getText",
                return_value=("Clutch", True),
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

            def save(self, cfg):
                self.save_started.set()
                self.save_release.wait(3.0)
                return super().save(cfg)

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


if __name__ == "__main__":
    unittest.main()
