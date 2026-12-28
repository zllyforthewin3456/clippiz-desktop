from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - optional local dependency
    QApplication = None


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
            self.assertEqual(window._category_combo.count(), 3)  # All, Uncategorized, Funny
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


if __name__ == "__main__":
    unittest.main()
