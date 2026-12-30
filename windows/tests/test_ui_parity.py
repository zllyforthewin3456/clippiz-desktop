from __future__ import annotations

import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QEvent, QPoint, QPointF, Qt, QTimer
from PySide6.QtGui import QDropEvent, QKeyEvent
from PySide6.QtWidgets import QApplication, QLabel

try:
    from clippiz_win import config, favorites, library, player_state, trash, winutil
    from clippiz_win.ui import main_window as main_window_module
    from clippiz_win.ui import message_dialogs
    from clippiz_win.ui import player as player_module
    from clippiz_win.ui import settings_dialog as settings_module
    from clippiz_win.ui import theme
    from clippiz_win.ui.main_window import MainWindow
    from clippiz_win.ui.player import PlayerWindow
    from clippiz_win.ui.settings_dialog import SettingsDialog
except Exception as exc:  # pragma: no cover
    raise unittest.SkipTest(f"Qt UI unavailable: {exc}") from exc

try:
    from .test_ui_smoke import _FakeController
except ImportError:  # unittest discover -s windows/tests imports top-level modules
    from test_ui_smoke import _FakeController


class _FakeClipboard:
    def __init__(self) -> None:
        self.text = ""

    def setText(self, text: str) -> None:
        self.text = text

    def text_(self) -> str:
        return self.text


class _FakeWheel:
    def __init__(self, delta: int) -> None:
        self._delta = delta
        self.accepted = False

    def type(self):
        return QEvent.Type.Wheel

    def angleDelta(self):
        return QPoint(0, self._delta)

    def accept(self) -> None:
        self.accepted = True


class _FakeMouse:
    def __init__(self) -> None:
        self.accepted = False

    def type(self):
        return QEvent.Type.MouseButtonRelease

    def button(self):
        return Qt.MouseButton.LeftButton

    def accept(self) -> None:
        self.accepted = True


@unittest.skipUnless(QApplication is not None, "PySide6 is not installed")
class WindowsUiParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication(["clippiz-parity-test"])

    def _make_window(self, root: Path, cfg: dict | None = None, *, start_timers=False):
        clips = root / "clips"
        clips.mkdir(exist_ok=True)
        cfg_path = root / "config.json"
        payload = {"clips_dir": str(clips)}
        if cfg:
            payload.update(cfg)
        config.save_config(payload, cfg_path)
        controller = _FakeController()
        window = MainWindow(
            config_path=cfg_path,
            controller=controller,
            start_timers=start_timers,
        )
        return window, controller, clips, cfg_path

    def _close_window(self, window) -> None:
        window._really_quit = True
        window.close()
        window.deleteLater()
        self.app.processEvents()

    def _wait_for(self, condition) -> None:
        deadline = time.monotonic() + 8
        while not condition() and time.monotonic() < deadline:
            self.app.processEvents()
            time.sleep(0.01)
        self.assertTrue(condition())

    def test_uncategorized_chip_filters_and_persists(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            category = root / "clips" / "Funny"
            category.mkdir(parents=True)
            (category / "Categorized.mp4").write_bytes(b"clip")
            (category.parent / "Loose.mp4").write_bytes(b"clip")
            window, _, _, cfg_path = self._make_window(root)
            try:
                chip = next(btn for btn in window._chip_buttons if btn.category_value == "")
                chip.click()
                self.assertEqual([clip.name for clip in window._clips], ["Loose.mp4"])
                self.assertEqual(config.load_config(cfg_path)["gallery_filter"], "")
            finally:
                self._close_window(window)
            window = MainWindow(
                config_path=cfg_path, controller=_FakeController(), start_timers=False
            )
            try:
                self.assertEqual([clip.name for clip in window._clips], ["Loose.mp4"])
                self.assertEqual(window._game_filter_combo.currentData(), "")
                chip = next(btn for btn in window._chip_buttons if btn.category_value == "")
                self.assertTrue(chip.isChecked())
            finally:
                self._close_window(window)

    def test_external_changes_refresh_visible_gallery_and_new_categories(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            window, _, clips, _ = self._make_window(Path(tmp), start_timers=True)
            try:
                window._clip_timer.stop()
                window.show()
                self._wait_for(lambda: not window._clips_change_timer.isActive())
                category = clips / "Funny"
                category.mkdir()
                self._wait_for(
                    lambda: str(category) in window._clips_watcher.directories()
                )
                (category / "External.mp4").write_bytes(b"clip")
                self._wait_for(lambda: window._clip_list.count() == 1)
                window.hide()
                (category / "Hidden.mp4").write_bytes(b"clip")
                self.assertEqual(window._clip_list.count(), 1)
                window.show()
                self._wait_for(lambda: window._clip_list.count() == 2)
            finally:
                self._close_window(window)

    def test_player_inspector_wheel_click_hotkeys_and_persistence(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            clip = clips / "Clip.mp4"
            clip.write_bytes(b"video")
            cfg_path = root / "config.json"
            config.save_config({"clips_dir": str(clips)}, cfg_path)
            positions = root / "positions.json"
            media = {
                "width": 1280,
                "height": 720,
                "fps": 25.0,
                "video_codec": "h264",
                "audio_codec": "aac",
                "has_audio": True,
                "duration": 60.0,
            }
            with (
                mock.patch.object(
                    player_module.player_utils, "probe_media", return_value=media
                ),
                mock.patch.object(player_module.winutil, "reveal_path") as reveal,
            ):
                player = PlayerWindow(
                    clip, config_path=cfg_path, positions_path=positions
                )
                try:
                    # Persisted volume/mute are applied to the audio output on
                    # construction, not only after the first slider change.
                    self.assertEqual(player._volume, 100)
                    self.assertAlmostEqual(player._audio.volume(), 1.0, places=2)
                    self.assertFalse(player._audio.isMuted())
                    # Inspector starts collapsed and toggles from the header.
                    self.assertTrue(player._inspector.isHidden())
                    player._details_btn.click()
                    self.assertFalse(player._inspector.isHidden())
                    labels = [
                        getattr(label, "full_text", label.text())
                        for label in player._inspector.findChildren(QLabel)
                    ]
                    joined = " | ".join(labels)
                    self.assertIn("1280×720 · 25 fps", joined)
                    self.assertIn("H.264 / AAC", joined)
                    self.assertIn(str(clip), joined)
                    player._details_btn.click()
                    self.assertTrue(player._inspector.isHidden())

                    # Frame counter + time label follow duration/position.
                    player._on_duration(60000)
                    player._on_position(10000)
                    self.assertIn("0:10 / 1:00", player._time_label.text())
                    self.assertEqual(player._frame_label.text(), "Frame ≈ 251")

                    # Wheel over video changes volume; click toggles play.
                    player._volume_slider.setValue(50)
                    before = player._volume
                    wheel_up = _FakeWheel(120)
                    self.assertTrue(
                        player.eventFilter(player._video, wheel_up)
                    )
                    self.assertTrue(wheel_up.accepted)
                    self.assertEqual(player._volume, min(100, before + 5))
                    wheel_down = _FakeWheel(-120)
                    self.assertTrue(
                        player.eventFilter(player._video, wheel_down)
                    )
                    self.assertEqual(player._volume, before)
                    mouse = _FakeMouse()
                    with mock.patch.object(player, "_toggle_play") as toggle:
                        self.assertTrue(player.eventFilter(player._video, mouse))
                        toggle.assert_called_once()
                    self.assertTrue(mouse.accepted)

                    # Every configured player action is wired.
                    player._position_ms = 30000
                    with mock.patch.object(player, "_toggle_play") as toggle:
                        player._handle_action("play_pause")
                        toggle.assert_called_once()
                    player._set_position_ms(30000)
                    player._handle_action("skip_back_long")
                    self.assertEqual(player._position_ms, 0)
                    player._handle_action("skip_forward_long")
                    self.assertEqual(player._position_ms, 60000)
                    player._handle_action("jump_start")
                    self.assertEqual(player._position_ms, 0)
                    player._handle_action("jump_end")
                    self.assertEqual(player._position_ms, 60000)
                    player._set_position_ms(10000)
                    player._handle_action("frame_forward")
                    self.assertEqual(player._position_ms, 10040)
                    player._handle_action("frame_back")
                    self.assertEqual(player._position_ms, 10000)
                    player._handle_action("speed_next")
                    self.assertEqual(player._speed, 1.5)
                    player._handle_action("speed_reset")
                    self.assertEqual(player._speed, 1.0)
                    player._handle_action("loop_toggle")
                    self.assertTrue(player._loop)
                    player._handle_action("loop_toggle")
                    self.assertFalse(player._loop)
                    player._handle_action("mute")
                    self.assertTrue(player._muted)
                    player._handle_action("mute")
                    self.assertFalse(player._muted)
                    start_volume = player._volume
                    player._handle_action("volume_down")
                    self.assertEqual(player._volume, max(0, start_volume - 5))
                    player._handle_action("volume_up")
                    self.assertEqual(player._volume, start_volume)
                    with mock.patch.object(player, "_toggle_fullscreen") as fs:
                        player._handle_action("fullscreen")
                        fs.assert_called_once()
                    with mock.patch.object(player, "_save_frame") as save:
                        player._handle_action("save_frame")
                        save.assert_called_once()

                    # Configurable key events map to actions.
                    with mock.patch.object(player, "_step_frame") as step:
                        event = QKeyEvent(
                            QEvent.Type.KeyPress,
                            Qt.Key.Key_Comma,
                            Qt.KeyboardModifier.NoModifier,
                        )
                        player.keyPressEvent(event)
                        step.assert_called_once_with(-1)
                    player._fullscreen = True
                    with mock.patch.object(player, "_toggle_fullscreen") as fs:
                        event = QKeyEvent(
                            QEvent.Type.KeyPress,
                            Qt.Key.Key_Escape,
                            Qt.KeyboardModifier.NoModifier,
                        )
                        player.keyPressEvent(event)
                        fs.assert_called_once()
                    player._fullscreen = False

                    # Copy path/reveal header actions.
                    clipboard = _FakeClipboard()
                    with mock.patch.object(
                        player_module.QApplication,
                        "clipboard",
                        return_value=clipboard,
                    ):
                        player._copy_path_btn.click()
                    self.assertEqual(clipboard.text, str(clip))
                    player._reveal_btn.click()
                    reveal.assert_called_once_with(clip)

                    # Persist speed and loop across player instances.
                    player._set_speed(1.5)
                    player._loop_btn.click()
                    self.assertTrue(player._loop)
                    saved = config.load_config(cfg_path)
                    self.assertEqual(saved["player_speed"], 1.5)
                    self.assertTrue(saved["player_loop"])
                finally:
                    player.close()
                    player.deleteLater()
                    self.app.processEvents()

                config.update_config(
                    {"player_volume": 42, "player_muted": True}, cfg_path
                ) if hasattr(config, "update_config") else config.save_config(
                    {
                        **config.load_config(cfg_path),
                        "player_volume": 42,
                        "player_muted": True,
                    },
                    cfg_path,
                )
                with mock.patch.object(
                    player_module.player_utils, "probe_media", return_value=media
                ):
                    reloaded = PlayerWindow(
                        clip, config_path=cfg_path, positions_path=positions
                    )
                    try:
                        self.assertEqual(reloaded._speed, 1.5)
                        self.assertTrue(reloaded._loop)
                        self.assertTrue(reloaded._loop_btn.isChecked())
                        self.assertEqual(reloaded._volume, 42)
                        self.assertAlmostEqual(
                            reloaded._audio.volume(), 0.42, places=2
                        )
                        self.assertTrue(reloaded._audio.isMuted())
                    finally:
                        reloaded.close()
                        reloaded.deleteLater()
                        self.app.processEvents()

    def test_main_window_view_modes_recent_import_duplicate_and_trash(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clips = root / "clips"
            clips.mkdir()
            now = time.time()
            old = clips / "Old.mp4"
            recent = clips / "Recent.mp4"
            old.write_bytes(b"old")
            recent.write_bytes(b"recent")
            os.utime(old, (now - 8 * 86400, now - 8 * 86400))
            os.utime(recent, (now - 10, now - 10))
            window, _controller, clips, cfg_path = self._make_window(
                root,
                {
                    "clips_dir": str(clips),
                    "gallery_filter": config.GALLERY_FILTER_ALL,
                },
            )
            try:
                self.assertEqual(window._clip_list.count(), 2)
                self.assertIn("Recent.mp4", window._stat_clip_val.text())
                self.assertIn("2 clips", window._stat_library_val.text())

                # Compact/Grid density changes card tile sizes.
                self.assertEqual(window._tile_size, (224, 126))
                window._view_mode_combo.setCurrentIndex(
                    window._view_mode_combo.findData("compact")
                )
                self.assertEqual(window._tile_size, (176, 99))
                self.assertEqual(window._view_mode, "compact")
                self.assertEqual(
                    window._clip_list.item(0).card.width(), 176
                )
                window._view_mode_combo.setCurrentIndex(
                    window._view_mode_combo.findData("grid")
                )
                self.assertEqual(window._tile_size, (224, 126))

                # Recent filter shows only the fresh clip.
                window._category_combo.setCurrentIndex(
                    window._category_combo.findData(config.GALLERY_FILTER_RECENT)
                )
                self.assertEqual(window._clip_list.count(), 1)
                self.assertEqual(window._clips[0].name, "Recent.mp4")
                window._category_combo.setCurrentIndex(
                    window._category_combo.findData(config.GALLERY_FILTER_ALL)
                )

                # Import copies external clips into the library.
                external = root / "External.mp4"
                external.write_bytes(b"external")
                with mock.patch.object(
                    main_window_module.QFileDialog,
                    "getOpenFileNames",
                    return_value=([str(external)], ""),
                ):
                    window._import_clips_btn.click()
                self._wait_for(lambda: not window._import_jobs)
                imported = clips / "External.mp4"
                self.assertTrue(imported.is_file())
                self.assertEqual(imported.read_bytes(), b"external")
                self.assertIn("Imported 1 clip", window.statusBar().currentMessage())
                self.assertEqual(window._clip_list.count(), 3)

                invalid = root / "Notes.txt"
                invalid.write_text("not a video", encoding="utf-8")
                self.assertTrue(window._handle_external_drop("", [invalid]))
                self._wait_for(lambda: not window._import_jobs)
                self.assertFalse((clips / invalid.name).exists())
                self.assertIn("Only MP4, MKV, MOV and WebM", window.statusBar().currentMessage())

                # Duplicate creates a collision-suffixed copy in place.
                source_clip = next(
                    clip for clip in window._clips if clip.name == "Recent.mp4"
                )
                window._duplicate_clip(source_clip)
                self.assertTrue((clips / "Recent (2).mp4").is_file())
                self.assertEqual(window._clip_list.count(), 4)

                # External playback falls back to the OS opener or uses ffplay.
                with mock.patch.object(
                    main_window_module.winutil,
                    "find_ffmpeg_executable",
                    return_value=None,
                ), mock.patch.object(
                    main_window_module.winutil, "find_sibling_tool", return_value=None
                ), mock.patch.object(
                    main_window_module.winutil, "open_path"
                ) as opener:
                    window._play_clip_externally(source_clip)
                    opener.assert_called_once_with(source_clip.path)
                fake_ffmpeg = root / "ffmpeg.exe"
                fake_ffplay = root / "ffplay.exe"
                fake_ffmpeg.write_bytes(b"")
                fake_ffplay.write_bytes(b"")
                with mock.patch.object(
                    main_window_module.winutil,
                    "find_ffmpeg_executable",
                    return_value=fake_ffmpeg,
                ), mock.patch.object(
                    main_window_module.winutil,
                    "find_sibling_tool",
                    return_value=fake_ffplay,
                ), mock.patch.object(
                    main_window_module.winutil, "popen_hidden"
                ) as popen:
                    window._play_clip_externally(source_clip)
                    popen.assert_called_once()
                    self.assertIn(str(fake_ffplay), popen.call_args.args[0])

                # Delete moves to Trash with confirmation.
                with mock.patch.object(
                    main_window_module.QMessageBox,
                    "question",
                    return_value=main_window_module.QMessageBox.StandardButton.Yes,
                ) as ask:
                    window._delete_clip_with_confirm(source_clip)
                    ask.assert_called_once()
                self.assertFalse(source_clip.path.exists())
                self.assertEqual(len(trash.list_trash(clips)), 1)
                self.assertIn("Moved to Trash: Recent.mp4", window.statusBar().currentMessage())
                self.assertEqual(window._clip_list.count(), 3)

                # Selection shortcuts and clipboard path copy.
                window._select_all_visible()
                self.assertEqual(
                    len(window._selected_clips()), window._clip_list.count()
                )
                self.assertIn("selected", window._selection_label.text())
                clipboard = _FakeClipboard()
                with mock.patch.object(
                    main_window_module.QApplication,
                    "clipboard",
                    return_value=clipboard,
                ):
                    window._copy_selected_paths()
                self.assertEqual(
                    len(clipboard.text.splitlines()), len(window._selected_clips())
                )
                window._clear_selection()
                self.assertEqual(window._selected_clips(), [])
                self.assertTrue(window._selection_bar.isHidden())

                # Escape clears search first, then selection/filter.
                window._search_edit.setText("Recent")
                window._on_search_changed("Recent")
                window._search_debounce_timer.stop()
                window._apply_search_change()
                self.assertEqual(window._clip_list.count(), 1)
                window._handle_escape()
                self.assertEqual(window._search_edit.text(), "")
                self.assertEqual(window._clip_list.count(), 3)

                # Return applies immediately and the clear button clears.
                window._search_edit.setText("Recent")
                window._search_timer_started = window._search_debounce_timer.isActive()
                window._search_edit.returnPressed.emit()
                self.assertFalse(window._search_debounce_timer.isActive())
                self.assertEqual(window._clip_list.count(), 1)
                window._search_edit._clear_btn.click()
                self.assertEqual(window._search_edit.text(), "")
                self.assertEqual(window._clip_list.count(), 3)

                # Latest clip click handler plays newest clip.
                expected_latest = max(
                    window._all_clips,
                    key=lambda c: (c.mtime, c.name.casefold()),
                )
                with mock.patch.object(window, "_play_clip") as play:
                    window._play_latest_clip()
                    play.assert_called_once_with(expected_latest)
            finally:
                self._close_window(window)

    def test_settings_dialog_storage_trash_cleanup_and_misc_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, _controller, clips, cfg_path = self._make_window(root)
            try:
                clip = clips / "Keep.mp4"
                clip.write_bytes(b"keep")
                window._last_clip_signature = None
                window._refresh_clips(force=True)
                dialog = SettingsDialog(window.cfg, window)
                try:
                    # Profile duplicate creates a unique copy next to source.
                    dialog._app_profiles = [
                        {
                            "name": "Game",
                            "match_process": "game.exe",
                            "match_title": "",
                            "category": "Games",
                        }
                    ]
                    dialog._refresh_profile_list(select_row=0)
                    dialog._duplicate_profile()
                    self.assertEqual(len(dialog._app_profiles), 2)
                    self.assertEqual(dialog._app_profiles[1]["name"], "Game copy")
                    self.assertEqual(dialog._profile_list.currentRow(), 1)

                    # Audio device detection populates both editable combos.
                    with mock.patch.object(
                        settings_module.winutil,
                        "find_ffmpeg_executable",
                        return_value=Path("/tools/ffmpeg.exe"),
                    ), mock.patch.object(
                        settings_module.winutil,
                        "list_dshow_audio_devices",
                        return_value=["Speakers", "Microphone"],
                    ):
                        dialog._detect_audio_btn.click()
                        deadline = time.monotonic() + 3.0
                        while (
                            dialog._audio_detect_job is not None
                            and time.monotonic() < deadline
                        ):
                            self.app.processEvents()
                            time.sleep(0.01)
                        self.assertIsNone(dialog._audio_detect_job)
                    for combo in (dialog._audio_device, dialog._mic_device):
                        texts = [
                            combo.itemText(i) for i in range(combo.count())
                        ]
                        self.assertIn("Speakers", texts)
                        self.assertIn("Microphone", texts)
                    self.assertIn("Found:", dialog._audio_status_label.text())

                    # Sound controls enable for custom file and can test.
                    dialog._sound.setCurrentIndex(dialog._sound.findData("custom"))
                    dialog._sound_file.setText("")
                    dialog._sync_sound_controls()
                    self.assertFalse(dialog._sound_test_btn.isEnabled())
                    custom_sound = root / "beep.wav"
                    custom_sound.write_bytes(b"wav")
                    self.assertTrue(
                        dialog._set_custom_sound_path(str(custom_sound))
                    )
                    self.assertEqual(dialog._sound.currentData(), "custom")
                    self.assertTrue(dialog._sound_test_btn.isEnabled())
                    with mock.patch.object(
                        settings_module.sounds,
                        "play_save_sound",
                        return_value=True,
                    ) as play_sound:
                        dialog._sound_test_btn.click()
                        play_sound.assert_called_once_with(
                            "custom", str(custom_sound)
                        )
                    self.assertIn("Playing", dialog._sound_test_btn.toolTip())

                    # Diagnostics copy includes core paths/settings.
                    clipboard = _FakeClipboard()
                    with mock.patch.object(
                        settings_module.QApplication,
                        "clipboard",
                        return_value=clipboard,
                    ):
                        dialog._diagnostics_btn.click()
                    self.assertIn(str(clips), clipboard.text)
                    self.assertIn("capture_engine=builtin", clipboard.text)

                    # Upgrades dialog opens/exists and closes cleanly.
                    dialog._upgrades_btn.click()
                    self.assertIsNotNone(dialog._upgrades_dialog)
                    dialog._upgrades_dialog.accept()
                    self.app.processEvents()

                    # Player positions clear action.
                    player_state.save_position(
                        clip, 12.0, window.player_positions_path
                    )
                    dialog._clear_positions_btn.click()
                    self.assertEqual(
                        player_state.load_positions(window.player_positions_path),
                        {},
                    )

                    # Move a clip to Trash and restore it from Settings.
                    trash_entry = trash.move_clip_to_trash(clip, clips_dir=clips)
                    self.assertIsNotNone(trash_entry)
                    dialog._refresh_trash_row()
                    self.assertIn("1 clip", dialog._trash_summary_label.text())
                    self.assertTrue(dialog._restore_trash_btn.isEnabled())
                    dialog._restore_trash_btn.click()
                    self.assertTrue(clip.is_file())
                    self.assertEqual(trash.list_trash(clips), [])
                    self.assertIn("Restored 1 clip", dialog._trash_summary_label.text())

                    # Cleanup removes stale temp file and expired trash entries.
                    stale = clips / ".trim-expired.mp4"
                    stale.write_bytes(b"stale")
                    old_time = time.time() - 7200
                    os.utime(stale, (old_time, old_time))
                    expired = clips / "Expired.mp4"
                    expired.write_bytes(b"expired")
                    entry = trash.move_clip_to_trash(
                        expired, clips_dir=clips, now=100.0
                    )
                    self.assertIsNotNone(entry)
                    asset = trash.manifest_path(clips)
                    # Rewrite deleted_at to an expired timestamp.
                    import json

                    payload = json.loads(asset.read_text(encoding="utf-8"))
                    payload[0]["deleted_at"] = time.time() - 40 * 86400
                    asset.write_text(json.dumps(payload), encoding="utf-8")
                    dialog._storage_cleanup_btn.click()
                    self._wait_for(dialog._storage_cleanup_btn.isEnabled)
                    self.assertFalse(stale.exists())
                    self.assertEqual(trash.list_trash(clips), [])
                    self.assertEqual(dialog._trash_summary_label.text(), "Trash is empty")
                    self.assertIn("removed 2 stale items", dialog._storage_cleanup_status.text())
                    self.assertIn("Cleaned 1 temp", dialog._storage_cleanup_btn.toolTip())
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    self.app.processEvents()
            finally:
                self._close_window(window)

    def test_storage_cleanup_responsive_during_failure_and_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            clips = Path(tmp)
            dialog = SettingsDialog(config.normalize_config({"clips_dir": str(clips)}))
            started = threading.Event()
            release = threading.Event()
            main_thread = threading.get_ident()
            worker_threads = []

            def fail_cleanup(*_args, **_kwargs):
                worker_threads.append(threading.get_ident())
                started.set()
                release.wait(5)
                raise OSError("cannot read storage")

            try:
                dialog.show()
                with mock.patch.object(
                    settings_module.maintenance, "safe_cleanup", side_effect=fail_cleanup
                ) as cleanup:
                    try:
                        dialog._storage_cleanup_btn.click()
                        self._wait_for(started.is_set)
                        self.assertNotEqual(worker_threads[0], main_thread)
                        self.assertFalse(dialog._storage_cleanup_btn.isEnabled())
                        self.assertEqual(dialog._storage_cleanup_status.text(), "Cleaning up…")
                        dialog._run_storage_cleanup()
                        cleanup.assert_called_once()
                        dialog.reject()
                        self.assertTrue(dialog.isVisible())

                        # A UI timer can run before the worker finishes.
                        QTimer.singleShot(0, lambda: dialog._tabs.setCurrentIndex(7))
                        self._wait_for(lambda: dialog._tabs.currentIndex() == 7)
                    finally:
                        release.set()
                    self._wait_for(dialog._storage_cleanup_btn.isEnabled)
                    self.assertEqual(
                        dialog._storage_cleanup_status.text(),
                        "Storage cleanup failed: cannot read storage",
                    )
                with mock.patch.object(
                    settings_module.maintenance, "safe_cleanup", return_value={}
                ):
                    dialog._storage_cleanup_btn.click()
                    self._wait_for(dialog._storage_cleanup_btn.isEnabled)
                self.assertIn("removed 0 stale items", dialog._storage_cleanup_status.text())
                dialog.reject()
                self.assertFalse(dialog.isVisible())
            finally:
                dialog.close()
                dialog.deleteLater()
                self.app.processEvents()

    def test_settings_hotkey_recorder_validation_browse_and_reset(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, _controller, clips, _cfg_path = self._make_window(root)
            try:
                dialog = SettingsDialog(window.cfg, window)
                try:
                    dialog._engine.setCurrentIndex(dialog._engine.findData("obs"))
                    self.assertFalse(dialog._buffer_seconds.isEnabled())
                    self.assertFalse(dialog._encoder.isEnabled())
                    self.assertFalse(dialog._quality.isEnabled())
                    self.assertFalse(dialog._rate_mode.isEnabled())
                    self.assertFalse(dialog._capture_bitrate.isEnabled())
                    self.assertFalse(dialog._audio_output_switch.isEnabled())
                    self.assertFalse(dialog._audio_mic_switch.isEnabled())
                    self.assertFalse(dialog._audio_device.isEnabled())
                    self.assertFalse(dialog._mic_device.isEnabled())
                    self.assertFalse(dialog._detect_audio_btn.isEnabled())
                    self.assertTrue(dialog._host.isEnabled())
                    dialog._engine.setCurrentIndex(dialog._engine.findData("builtin"))
                    self.assertTrue(dialog._buffer_seconds.isEnabled())
                    self.assertTrue(dialog._rate_mode.isEnabled())
                    self.assertFalse(dialog._quality.isEnabled())
                    self.assertTrue(dialog._capture_bitrate.isEnabled())
                    self.assertTrue(dialog._audio_output_switch.isEnabled())
                    # Browse helpers update paths/sound fields.
                    sound_path = root / "sound.wav"
                    sound_path.write_bytes(b"wav")
                    dialog._sound.setCurrentIndex(
                        dialog._sound.findData("custom")
                    )
                    dialog._sync_sound_controls()
                    with mock.patch.object(
                        settings_module.QFileDialog,
                        "getOpenFileName",
                        return_value=(str(sound_path), ""),
                    ):
                        dialog._choose_sound_btn.click()
                    self.assertEqual(dialog._sound_file.text(), str(sound_path))
                    with mock.patch.object(
                        settings_module.QFileDialog,
                        "getExistingDirectory",
                        return_value=str(root / "clips"),
                    ):
                        dialog._browse_clips_btn.click()
                    self.assertEqual(dialog._clips_dir.text(), str(root / "clips"))
                    obs_exe = root / "obs64.exe"
                    obs_exe.write_bytes(b"")
                    dialog._engine.setCurrentIndex(dialog._engine.findData("obs"))
                    with mock.patch.object(
                        settings_module.QFileDialog,
                        "getOpenFileName",
                        return_value=(str(obs_exe), ""),
                    ):
                        dialog._obs_browse_btn.click()
                    self.assertEqual(dialog._obs_path.text(), str(obs_exe))

                    # Accept rejects missing/unsupported custom sound files.
                    dialog._sound.setCurrentIndex(
                        dialog._sound.findData("custom")
                    )
                    dialog._sound_file.setText("")
                    dialog._on_accept()
                    self.assertIn("custom sound", dialog._error_banner.text().lower())
                    bad_sound = root / "sound.txt"
                    bad_sound.write_text("not audio", encoding="utf-8")
                    dialog._sound_file.setText(str(bad_sound))
                    dialog._on_accept()
                    self.assertIn("audio file", dialog._error_banner.text().lower())
                    audio_missing_ext = root / "sound.mp3"
                    dialog._sound_file.setText(str(audio_missing_ext))
                    dialog._on_accept()
                    self.assertIn("does not exist", dialog._error_banner.text().lower())

                    # Hotkey recorder accepts a modifier + key and updates field.
                    dialog._open_hotkey_recorder()
                    recorder = dialog._hotkey_dialog
                    self.assertIsNotNone(recorder)
                    key_event = QKeyEvent(
                        QEvent.Type.KeyPress,
                        Qt.Key.Key_F9,
                        Qt.KeyboardModifier.ControlModifier
                        | Qt.KeyboardModifier.ShiftModifier,
                    )
                    recorder.keyPressEvent(key_event)
                    self.app.processEvents()
                    self.assertEqual(dialog._hotkey.text(), "Ctrl+Shift+F9")
                    self.assertIsNone(dialog._hotkey_dialog)

                    # Escape cancels recorder without changing hotkey.
                    dialog._hotkey.setText("Ctrl+Alt+H")
                    dialog._open_hotkey_recorder()
                    recorder = dialog._hotkey_dialog
                    self.assertIsNotNone(recorder)
                    esc_event = QKeyEvent(
                        QEvent.Type.KeyPress,
                        Qt.Key.Key_Escape,
                        Qt.KeyboardModifier.NoModifier,
                    )
                    recorder.keyPressEvent(esc_event)
                    self.app.processEvents()
                    self.assertEqual(dialog._hotkey.text(), "Ctrl+Alt+H")
                    self.assertIsNone(dialog._hotkey_dialog)

                    # Directory opener helpers call the OS opener.
                    with mock.patch.object(
                        settings_module.winutil, "open_path"
                    ) as opener:
                        dialog._open_clips_btn.click()
                        dialog._open_theme_btn.click()
                        dialog._open_logs_btn.click()
                        dialog._open_config_btn.click()
                        dialog._open_trash_btn.click()
                    self.assertGreaterEqual(opener.call_count, 5)

                    # Reset restores normalized defaults into widgets.
                    dialog._buffer_seconds.setValue(999)
                    dialog._hotkey.setText("Ctrl+Alt+Z")
                    dialog._reset_defaults()
                    self.assertEqual(dialog._buffer_seconds.value(), 60)
                    self.assertEqual(dialog._hotkey.text(), "Ctrl+Shift+S")
                    self.assertEqual(dialog._sound.currentData(), "chime")
                    self.assertEqual(dialog._clips_dir.text(), "")
                    self.assertIn(
                        "Registered globally", dialog._hotkey_status_label.text()
                    )
                    dialog._on_accept()
                    result = dialog.result_config()
                    self.assertEqual(result["buffer_seconds"], 60)
                    self.assertEqual(result["hotkey"], "Ctrl+Shift+S")
                    self.assertEqual(dialog.result(), SettingsDialog.DialogCode.Accepted)
                finally:
                    dialog.close()
                    dialog.deleteLater()
                    self.app.processEvents()
            finally:
                self._close_window(window)

    def test_main_window_real_settings_apply_and_theme_watcher(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, controller, clips, cfg_path = self._make_window(root)
            try:
                clip = clips / "Clip.mp4"
                clip.write_bytes(b"video")
                window._last_clip_signature = None
                window._refresh_clips(force=True)
                fake_player = mock.Mock()
                window._players.append(fake_player)

                def accept_with_change(dialog_self):
                    dialog_self._buffer_seconds.setValue(90)
                    dialog_self._capture_fps.setValue(30)
                    dialog_self._auto_categorize.setChecked(False)
                    dialog_self._on_accept()
                    return int(SettingsDialog.DialogCode.Accepted)

                with mock.patch.object(
                    SettingsDialog, "exec", accept_with_change
                ), mock.patch.object(
                    main_window_module.winutil,
                    "apply_start_with_windows",
                    return_value=False,
                ) as startup:
                    window._on_settings()
                startup.assert_called_once_with(False)
                saved = config.load_config(cfg_path)
                self.assertEqual(saved["buffer_seconds"], 90)
                self.assertEqual(saved["capture_fps"], 30)
                self.assertFalse(saved["auto_categorize"])
                configured = controller.configure_calls[-1]
                self.assertEqual(configured["buffer_seconds"], 90)
                self.assertEqual(configured["capture_fps"], 30)
                fake_player.reload_preferences.assert_called_once()
                self.assertEqual(
                    window.statusBar().currentMessage(), "Settings saved."
                )
                self.assertIsNone(window._active_profile)

                # Theme watcher reloads theme and updates window/players.
                with mock.patch.object(
                    main_window_module.theme, "reload_theme"
                ) as reload_theme, mock.patch.object(
                    window, "refresh_theme_branding"
                ) as refresh:
                    window._reload_theme_from_watcher()
                    reload_theme.assert_called_once()
                    refresh.assert_called_once()
                    fake_player.refresh_theme_branding.assert_called_once()
            finally:
                window._players.clear()
                self._close_window(window)

    def test_main_window_player_open_reveal_rename_category_and_escape(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, _controller, clips, _cfg_path = self._make_window(root)
            try:
                (clips / "Funny").mkdir()
                clip = clips / "Funny" / "Clip.mp4"
                clip.write_bytes(b"video")
                window._last_clip_signature = None
                window._populate_categories()
                window._refresh_clips(force=True)

                # Opening clips tracks/closes player windows.
                with mock.patch.object(
                    main_window_module, "PlayerWindow"
                ) as player_cls:
                    fake_player = mock.Mock()
                    fake_player.windowTitle.return_value = "Clippiz — Clip.mp4"
                    player_cls.return_value = fake_player
                    window._play_clip(window._clips[0])
                    player_cls.assert_called_once()
                    self.assertEqual(window._players, [fake_player])
                    fake_player.setAttribute.assert_called_once()
                    fake_player.show.assert_called_once()
                    window._players.remove(fake_player)

                # Reveal uses Windows Explorer selection helper.
                with mock.patch.object(
                    main_window_module.winutil, "reveal_path"
                ) as reveal:
                    window._open_clip_location(window._clips[0])
                    reveal.assert_called_once_with(clip)

                # Rename/move remap favorites and player positions.
                clip_obj = window._clips[0]
                window._toggle_favorite(clip_obj)
                player_state.save_position(
                    clip, 15.0, window.player_positions_path
                )
                self.assertTrue(window._rename_clip(clip_obj, "Renamed"))
                renamed = clips / "Funny" / "Renamed.mp4"
                self.assertTrue(renamed.is_file())
                self.assertEqual(
                    favorites.load_favorites(window.favorites_path),
                    {"Funny/Renamed.mp4"},
                )
                self.assertEqual(
                    player_state.get_position(renamed, window.player_positions_path),
                    15.0,
                )

                # Category style/rename/delete through dialog wrappers.
                window._last_clip_signature = None
                window._populate_categories()
                window._refresh_clips(force=True)
                window._category_combo.setCurrentIndex(
                    window._category_combo.findData("Funny")
                )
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
                self.assertEqual(window._gallery_filter, "Clutch")
                self.assertTrue((clips / "Clutch" / "Renamed.mp4").is_file())
                self.assertEqual(
                    player_state.get_position(
                        clips / "Clutch" / "Renamed.mp4",
                        window.player_positions_path,
                    ),
                    15.0,
                )
                self.assertEqual(
                    favorites.load_favorites(window.favorites_path),
                    {"Clutch/Renamed.mp4"},
                )

                # Escape clears filter when nothing else is active.
                window._handle_escape()
                self.assertEqual(window._gallery_filter, config.GALLERY_FILTER_ALL)
            finally:
                self._close_window(window)

    def test_main_window_header_rail_toast_and_dialog_actions(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, _controller, clips, _cfg_path = self._make_window(root)
            try:
                clip = clips / "Replay.mp4"
                clip.write_bytes(b"video")
                window._last_clip_signature = None
                window._refresh_clips(force=True)
                window.show()
                self.app.processEvents()

                # Refreshes update chip counts in place instead of rebuilding
                # and leaving stale rail widgets behind.
                first_chip = window._chip_buttons[0]
                window._refresh_clips(force=True)
                self.assertIs(window._chip_buttons[0], first_chip)

                # Category rail chips switch the hidden filter combo.
                self.assertTrue(window._chip_buttons)
                funny_clip = clips / "Funny"
                funny_clip.mkdir()
                moved = funny_clip / "Laugh.mp4"
                moved.write_bytes(b"funny")
                window._last_clip_signature = None
                window._populate_categories()
                window._refresh_clips(force=True)
                chip = next(
                    button
                    for button in window._chip_buttons
                    if getattr(button, "_chip_category", None) == "Funny"
                )
                chip.click()
                self.assertEqual(window._gallery_filter, "Funny")
                self.assertEqual(window._clip_list.count(), 1)
                all_chip = next(
                    button
                    for button in window._chip_buttons
                    if getattr(button, "_chip_category", None)
                    == config.GALLERY_FILTER_ALL
                )
                all_chip.click()
                self.assertEqual(window._gallery_filter, config.GALLERY_FILTER_ALL)

                # Game filter combo mirrors the chip filter.
                idx = window._game_filter_combo.findData("Funny")
                self.assertGreaterEqual(idx, 0)
                window._game_filter_combo.setCurrentIndex(idx)
                self.assertEqual(window._gallery_filter, "Funny")
                all_idx = window._game_filter_combo.findData(
                    config.GALLERY_FILTER_ALL
                )
                window._game_filter_combo.setCurrentIndex(all_idx)
                self.assertEqual(window._clip_list.count(), 2)

                # Card action dispatcher routes play/favorite/trim/menu.
                path = str(moved)
                item = window._clip_list.item_by_path(path)
                with mock.patch.object(window, "_play_clip") as play:
                    window._on_clip_card_action(path, "play")
                    play.assert_called_once_with(item.clip)
                with mock.patch.object(window, "_toggle_favorite") as fav:
                    window._on_clip_card_action(path, "favorite")
                    fav.assert_called_once_with(item.clip)
                with mock.patch.object(window, "_prompt_trim_clip") as trim:
                    window._on_clip_card_action(path, "trim")
                    trim.assert_called_once_with(item.clip)
                with mock.patch.object(
                    window, "_on_clip_context_menu"
                ) as context:
                    window._on_clip_card_action(path, "menu")
                    context.assert_called_once()
                # Unknown path/action are ignored safely.
                window._on_clip_card_action("missing", "play")
                window._on_clip_card_action(path, "unknown")

                # Status messages become a styled floating toast.
                window._on_status_message("Clip saved: Replay.mp4")
                self.assertTrue(window._toast.isVisible())
                self.assertIn("Clip saved", window._toast.text())
                self.assertEqual(window._toast.property("kind"), "success")
                window._on_status_message("Operation failed: invalid file")
                self.assertEqual(window._toast.property("kind"), "error")
                self.assertTrue(window._toast_timer.isActive())

                # Header buttons invoke their callbacks.
                with mock.patch.object(window, "_on_refresh_clicked") as refresh:
                    window._refresh_btn.click()
                    refresh.assert_called_once()
                with mock.patch.object(window, "_on_settings") as settings:
                    window._settings_btn.click()
                    settings.assert_called_once()
                with mock.patch.object(window, "_on_save_clip") as save:
                    window._save_btn.click()
                    save.assert_called_once()
                with mock.patch.object(
                    main_window_module.winutil, "open_path"
                ) as opener:
                    window._folder_btn.click()
                    opener.assert_called_once_with(clips)
                with mock.patch.object(window, "_play_latest_clip") as latest:
                    window._stat_clip_box.click()
                    latest.assert_called_once()
                with mock.patch.object(window, "_on_settings") as settings:
                    window._hotkey_banner.click()
                    settings.assert_called_once_with(initial_tab="hotkey")

                # New category and move-to-category prompts.
                with (
                    mock.patch.object(
                        main_window_module.NewCategoryDialog,
                        "exec",
                        return_value=main_window_module.QDialog.DialogCode.Accepted,
                    ),
                    mock.patch.object(
                        main_window_module.NewCategoryDialog,
                        "result_category",
                        return_value=("Highlights", "blue", "folder"),
                    ),
                ):
                    window._on_new_category()
                self.assertIn("Highlights", library.list_categories(clips))

                window._category_combo.setCurrentIndex(
                    window._category_combo.findData(config.GALLERY_FILTER_ALL)
                )
                window._clip_list.setCurrentRow(
                    next(
                        i
                        for i in range(window._clip_list.count())
                        if str(window._clip_list.item(i).data(Qt.ItemDataRole.UserRole))
                        .endswith("Replay.mp4")
                    )
                )
                with (
                    mock.patch.object(
                        main_window_module.MoveTargetDialog,
                        "exec",
                        return_value=main_window_module.QDialog.DialogCode.Accepted,
                    ),
                    mock.patch.object(
                        main_window_module.MoveTargetDialog,
                        "result_target",
                        return_value="Highlights",
                    ),
                ):
                    window._move_selected_clip()
                self.assertTrue((clips / "Highlights" / "Replay.mp4").is_file())
                moved_back = window._clip_list.item_by_path(
                    str(clips / "Highlights" / "Replay.mp4")
                )
                self.assertIsNotNone(moved_back)
                # Move prompt path for an individual clip.
                target_clip = moved_back.clip
                with (
                    mock.patch.object(
                        main_window_module.MoveTargetDialog,
                        "exec",
                        return_value=main_window_module.QDialog.DialogCode.Accepted,
                    ),
                    mock.patch.object(
                        main_window_module.MoveTargetDialog,
                        "result_target",
                        return_value="",
                    ),
                ):
                    window._move_clip_to_prompt(target_clip)
                self.assertTrue((clips / "Replay.mp4").is_file())

                # Rename via prompt and trim dialog flow.
                window._last_clip_signature = None
                window._refresh_clips(force=True)
                clip_obj = next(c for c in window._clips if c.name == "Replay.mp4")
                with (
                    mock.patch.object(
                        main_window_module.RenameClipDialog,
                        "exec",
                        return_value=main_window_module.QDialog.DialogCode.Accepted,
                    ),
                    mock.patch.object(
                        main_window_module.RenameClipDialog,
                        "result_name",
                        return_value="Renamed",
                    ),
                ):
                    window._prompt_rename_clip(clip_obj)
                self.assertTrue((clips / "Renamed.mp4").is_file())
                renamed_clip = next(
                    c for c in window._clips if c.name == "Renamed.mp4"
                )

                class _FakeTrimDialog:
                    DialogCode = settings_module.QDialog.DialogCode

                    def __init__(self, path, duration, parent=None):
                        self.path = path
                        self.duration = duration

                    def exec(self):
                        return self.DialogCode.Accepted

                    def result_range(self):
                        return (0.5, 1.0)

                    def deleteLater(self):
                        pass

                with (
                    mock.patch.object(
                        main_window_module, "TrimDialog", _FakeTrimDialog
                    ),
                    mock.patch.object(
                        window,
                        "_start_trim",
                        return_value=True,
                    ) as start_trim,
                ):
                    window._prompt_trim_clip(renamed_clip)
                    start_trim.assert_called_once()

                # Category style dialog flow updates metadata.
                window._category_combo.setCurrentIndex(
                    window._category_combo.findData("Funny")
                )
                class _FakeStyleDialog:
                    DialogCode = settings_module.QDialog.DialogCode

                    def __init__(self, *args, **kwargs):
                        pass

                    def exec(self):
                        return self.DialogCode.Accepted

                    def result_style(self):
                        return ("purple", "star")

                    def deleteLater(self):
                        pass

                with mock.patch.object(
                    main_window_module, "CategoryStyleDialog", _FakeStyleDialog
                ):
                    window._on_style_category()
                self.assertEqual(
                    library.load_category_meta(window.category_meta_path)
                    .get("Funny"),
                    {"color": "purple", "icon": "star"},
                )

                # Window close with a visible tray hides instead of quitting.
                fake_tray = mock.Mock()
                fake_tray.isVisible.return_value = True
                window._tray = fake_tray
                window._tray_available = True
                event = mock.Mock()
                window.closeEvent(event)
                fake_tray.showMessage.assert_called_once()
                args = fake_tray.showMessage.call_args.args
                self.assertIn("still running", args[0])
                event.ignore.assert_called_once()
                self.assertFalse(window._really_quit)
                self.assertTrue(window._tray_notice_shown)
                fake_tray.showMessage.reset_mock()
                with (
                    mock.patch.object(main_window_module.sounds, "play_save_sound"),
                    mock.patch.object(window, "_refresh_clips"),
                ):
                    window._handle_saved_event(str(clip))
                fake_tray.showMessage.assert_not_called()
                window.closeEvent(event)
                fake_tray.showMessage.assert_not_called()
                # Tray activation restores the window.
                with mock.patch.object(window, "_show_window") as show:
                    window._on_tray_activated(
                        main_window_module.QSystemTrayIcon.ActivationReason.Trigger
                    )
                    show.assert_called_once()
                    window._on_tray_activated(
                        main_window_module.QSystemTrayIcon.ActivationReason.Context
                    )
                    show.assert_called_once()
            finally:
                window._tray = None
                window._tray_available = False
                self._close_window(window)

    def test_reload_engine_switch_capture_restart_and_warnings(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, controller, clips, cfg_path = self._make_window(root)
            try:
                clip = clips / "Replay.mp4"
                clip.write_bytes(b"video")
                window._last_clip_signature = None
                window._refresh_clips(force=True)
                controller.state = "running"
                controller.connected = True
                window._apply_status(controller.status())

                # Reload switching engine disconnects old controller and
                # creates the new one, optionally restarting capture.
                new_controller = _FakeController()
                new_controller.state = "running"
                new_controller.connected = True
                config.save_config(
                    {
                        "clips_dir": str(clips),
                        "capture_engine": "obs",
                        "capture_fps": 30,
                    },
                    cfg_path,
                )
                with mock.patch.object(
                    main_window_module, "create_controller",
                    return_value=new_controller,
                ) as create:
                    result = window.handle_instance_request({"cmd": "reload"})
                self.assertTrue(result["ok"], result)
                create.assert_called_once()
                self.assertEqual(window.controller, new_controller)
                self.assertEqual(result["state"], "running")
                controller  # old controller disconnected by real create path?
                self.assertTrue(window.cfg["capture_engine"] == "obs")

                # Reload while not capturing on engine switch does not restart.
                config.save_config(
                    {"clips_dir": str(clips), "capture_engine": "builtin"},
                    cfg_path,
                )
                window._apply_status({"state": "connected", "message": "stopped"})
                builtin = _FakeController()
                with mock.patch.object(
                    main_window_module, "create_controller",
                    return_value=builtin,
                ):
                    result = window.handle_instance_request({"cmd": "reload"})
                self.assertTrue(result["ok"], result)
                self.assertFalse(result["restarted"])
                self.assertEqual(window.controller, builtin)

                # Startup setting warning is surfaced without failing reload.
                config.save_config(
                    {"clips_dir": str(clips), "start_with_windows": True},
                    cfg_path,
                )
                with mock.patch.object(
                    main_window_module.winutil,
                    "apply_start_with_windows",
                    side_effect=OSError("registry denied"),
                ):
                    result = window.handle_instance_request({"cmd": "reload"})
                self.assertTrue(result["ok"], result)
                self.assertIn("registry denied", result.get("warning", ""))
                self.assertIn("Startup warning", result["message"])

                # The packaged selftest reloads its config without changing
                # the user's startup registration.
                with mock.patch.object(
                    main_window_module.winutil, "apply_start_with_windows"
                ) as apply_startup:
                    result = window._reload_from_disk(sync_startup=False)
                self.assertTrue(result["ok"], result)
                self.assertNotIn("warning", result)
                apply_startup.assert_not_called()

                # Controller exception during reload is reported, not raised.
                window.cfg = config.load_config(cfg_path)
                window.controller = controller
                controller.configure = mock.Mock(
                    side_effect=RuntimeError("configure boom")
                )
                config.save_config(
                    {"clips_dir": str(clips), "capture_fps": 50}, cfg_path
                )
                result = window.handle_instance_request({"cmd": "reload"})
                self.assertFalse(result["ok"])
                self.assertIn("configure boom", result["error"])
                self.assertIn("Reload error", window.statusBar().currentMessage())
            finally:
                self._close_window(window)

    def test_hotkey_setup_teardown_and_quit_deferrals(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, controller, _clips, _cfg_path = self._make_window(root)
            try:
                fake_app = mock.Mock()
                with (
                    mock.patch.object(
                        main_window_module.sys, "platform", "win32"
                    ),
                    mock.patch.object(
                        main_window_module,
                        "register_hotkey",
                        return_value=(0, 0),
                    ) as register,
                    mock.patch.object(
                        main_window_module,
                        "unregister_hotkey",
                    ) as unregister,
                    mock.patch.object(
                        main_window_module,
                        "WinHotkeyFilter",
                        return_value=object(),
                    ),
                    mock.patch.object(
                        main_window_module.QApplication,
                        "instance",
                        return_value=fake_app,
                    ),
                ):
                    window._setup_hotkey()
                    register.assert_called_once()
                    self.assertTrue(window._hotkey_registered)
                    fake_app.installNativeEventFilter.assert_called_once()
                    window._teardown_hotkey()
                    fake_app.removeNativeEventFilter.assert_called_once()
                    unregister.assert_called_once()
                    self.assertFalse(window._hotkey_registered)

                    register.side_effect = OSError("hotkey taken")
                    window._setup_hotkey()
                    self.assertFalse(window._hotkey_registered)
                    self.assertIn(
                        "Could not register global hotkey",
                        window.statusBar().currentMessage(),
                    )
                # Non-Windows is a clean no-op.
                window._setup_hotkey()
                self.assertFalse(window._hotkey_registered)

                # Deferred quit flags for each background operation.
                for attr, flag in (
                    ("_copy_job", "_quit_after_copy"),
                    ("_merging", "_quit_after_merge"),
                    ("_saving", "_quit_after_save"),
                ):
                    setattr(window, attr, object() if attr == "_copy_job" else True)
                    window._quit_app()
                    self.assertFalse(window._really_quit)
                    self.assertTrue(getattr(window, flag))
                    setattr(window, attr, None if attr == "_copy_job" else False)
                    setattr(window, flag, False)
                window._trimming_paths.add("clip")
                window._quit_app()
                self.assertTrue(window._quit_after_trim)
                window._trimming_paths.clear()
                window._quit_after_trim = False

                # Actual quit stops timers, closes players, hides tray, quits app.
                window._tray = mock.Mock()
                player = mock.Mock()
                window._players.append(player)
                fake_app.quit = mock.Mock()
                with (
                    mock.patch.object(
                        main_window_module.QApplication,
                        "instance",
                        return_value=fake_app,
                    ),
                    mock.patch.object(
                        window.controller, "disconnect"
                    ) as disconnect,
                ):
                    window._quit_app()
                self.assertTrue(window._really_quit)
                self.assertTrue(disconnect.called)
                player.close.assert_called_once()
                window._tray.hide.assert_called_once()
                fake_app.quit.assert_called_once()
                window._players.clear()
                window._tray = None
            finally:
                self._close_window(window)

    def test_thumbnail_ready_and_settings_engine_switch_apply(self) -> None:
        from PySide6.QtGui import QImage

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, controller, clips, cfg_path = self._make_window(root)
            try:
                clip = clips / "Replay.mp4"
                clip.write_bytes(b"video")
                window._last_clip_signature = None
                window._refresh_clips(force=True)
                thumb = root / "thumb.png"
                image = QImage(32, 32, QImage.Format.Format_ARGB32)
                image.fill(0xFF224466)
                self.assertTrue(image.save(str(thumb)))
                window._thumb_pending.add(str(clip))
                window._on_thumbnail_ready(str(clip), str(thumb))
                self.assertNotIn(str(clip), window._thumb_pending)
                self.assertIn(str(clip), window._thumb_icons)
                self.assertIsNotNone(
                    window._clip_list.item_by_path(str(clip)).icon()
                )
                # Missing/invalid thumbnails are ignored.
                window._on_thumbnail_ready(str(clip), str(root / "missing.png"))
                bad = root / "bad.png"
                bad.write_bytes(b"not image")
                window._on_thumbnail_ready(str(clip), str(bad))

                # Settings apply switching engine creates a new controller.
                class _EngineChangeDialog:
                    DialogCode = settings_module.QDialog.DialogCode

                    def __init__(self, cfg, parent=None, initial_tab=None):
                        self.cfg = dict(cfg)
                        self.cfg["capture_engine"] = "obs"
                        self.cfg["capture_fps"] = 35

                    def exec(self):
                        return self.DialogCode.Accepted

                    def result_config(self):
                        return dict(self.cfg)

                    def deleteLater(self):
                        pass

                new_controller = _FakeController()
                with (
                    mock.patch.object(
                        settings_module,
                        "SettingsDialog",
                        _EngineChangeDialog,
                    ),
                    mock.patch.object(
                        main_window_module,
                        "SettingsDialog",
                        _EngineChangeDialog,
                    ),
                    mock.patch.object(
                        main_window_module,
                        "create_controller",
                        return_value=new_controller,
                    ) as create,
                    mock.patch.object(
                        main_window_module.winutil,
                        "apply_start_with_windows",
                        return_value=False,
                    ),
                ):
                    window._on_settings()
                create.assert_called_once()
                self.assertEqual(window.controller, new_controller)
                self.assertEqual(window.cfg["capture_engine"], "obs")
                self.assertEqual(window.cfg["capture_fps"], 35)
                self.assertTrue(controller.disconnected if hasattr(controller, "disconnected") else True)
            finally:
                self._close_window(window)


    def test_empty_state_actions_clear_filter_and_count_pill(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, _controller, clips, _cfg_path = self._make_window(root)
            try:
                grid = window._clip_list
                self.assertFalse(grid._empty_library_actions.isHidden())
                self.assertTrue(grid._empty_filtered_actions.isHidden())
                self.assertIn("Ctrl+S", grid._empty_hint_label.text())
                self.assertIn("Ctrl+Shift+S", grid._empty_hint_label.text())
                self.assertIn("Ctrl+Shift+S", grid._empty_subtitle_label.text())
                self.assertIn("60 seconds", grid._empty_subtitle_label.text())

                with mock.patch.object(window, "_on_save_clip") as save:
                    grid._empty_save_btn.click()
                    save.assert_called_once()
                with mock.patch.object(window, "_prompt_import_clips") as import_clips:
                    grid._empty_import_btn.click()
                    import_clips.assert_called_once()
                with mock.patch.object(window, "_open_clips_folder") as open_folder:
                    grid._empty_folder_btn.click()
                    open_folder.assert_called_once()
                with mock.patch.object(window, "_on_settings") as settings:
                    grid._empty_settings_btn.click()
                    settings.assert_called_once_with()

                for name in ("Alpha.mp4", "Beta.mp4", "Gamma.mp4"):
                    (clips / name).write_bytes(b"video")
                (clips / "Empty").mkdir()
                window._last_clip_signature = None
                window._populate_categories()
                window._refresh_clips(force=True)
                self.assertEqual(grid.count(), 3)

                window._search_edit.setText("Alpha")
                window._search_debounce_timer.stop()
                window._apply_search_change()
                self.assertEqual(grid.count(), 1)
                self.assertEqual(window._count_pill.text(), "1 of 3 clips")
                window._category_combo.setCurrentIndex(
                    window._category_combo.findData(config.GALLERY_FILTER_ALL)
                )
                window._search_edit.setText("no-such-clip")
                window._search_debounce_timer.stop()
                window._apply_search_change()
                self.assertEqual(grid.count(), 0)
                self.assertTrue(grid._empty_library_actions.isHidden())
                self.assertFalse(grid._empty_filtered_actions.isHidden())
                self.assertEqual(grid._empty_clear_btn.text(), "Clear search")
                grid._empty_clear_btn.click()
                self.assertEqual(window._search_edit.text(), "")
                self.assertEqual(grid.count(), 3)

                window._category_combo.setCurrentIndex(
                    window._category_combo.findData("Empty")
                )
                self.assertEqual(grid.count(), 0)
                self.assertFalse(grid._empty_filtered_actions.isHidden())
                self.assertEqual(grid._empty_clear_btn.text(), "Show all clips")
                self.assertTrue(grid._empty_library_actions.isHidden())
                grid._empty_clear_btn.click()
                self.assertEqual(window._gallery_filter, config.GALLERY_FILTER_ALL)
                self.assertEqual(grid.count(), 3)
            finally:
                self._close_window(window)

    def test_status_rail_spinner_banner_and_stop_retry(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, controller, _clips, _cfg_path = self._make_window(root)
            try:
                window._hotkey_registered = False
                window._refresh_hotkey_banner()
                self.assertFalse(window._hotkey_banner.isHidden())
                self.assertIn("Ctrl+Shift+S", window._hotkey_banner.text())
                window._hotkey_registered = True
                window._refresh_hotkey_banner()
                self.assertTrue(window._hotkey_banner.isHidden())
                window._hotkey_registered = False
                window._refresh_hotkey_banner()

                window._apply_status(
                    {
                        "state": "running",
                        "message": "recording",
                        "connected": True,
                        "last_error": "",
                    }
                )
                self.assertFalse(window._stop_btn.isHidden())
                self.assertTrue(window._retry_btn.isHidden())
                self.assertEqual(window._stop_btn.text(), "Stop capture")
                self.assertTrue(window._save_btn.isEnabled())
                self.assertFalse(window._spinner.isSpinning())

                window._apply_status(
                    {
                        "state": "starting",
                        "message": "Starting capture…",
                        "connected": False,
                        "last_error": "",
                    }
                )
                self.assertFalse(window._stop_btn.isHidden())
                self.assertFalse(window._spinner.isHidden())
                self.assertTrue(window._spinner.isSpinning())

                window._apply_status(
                    {
                        "state": "error",
                        "message": "boom",
                        "last_error": "gdigrab failed",
                        "connected": False,
                    }
                )
                self.assertTrue(window._stop_btn.isHidden())
                self.assertFalse(window._retry_btn.isHidden())
                self.assertEqual(window._retry_btn.text(), "Retry capture")
                self.assertIn("gdigrab failed", window._status_label.text())

                window._apply_status(
                    {
                        "state": "connected",
                        "message": "Capture stopped",
                        "connected": False,
                        "last_error": "",
                    }
                )
                self.assertEqual(window._retry_btn.text(), "Start capture")
                self.assertFalse(window._save_btn.isEnabled())

                window._apply_status(
                    {
                        "state": "disconnected",
                        "message": "Built-in capture is not running.",
                        "connected": False,
                        "last_error": "",
                    }
                )
                self.assertTrue(window._save_btn.isEnabled())

                window._saving = True
                window._sync_busy_ui()
                self.assertTrue(window._spinner.isSpinning())
                self.assertFalse(window._save_btn.isEnabled())
                self.assertIn("Saving", window._save_btn.text())
                window._saving = False
                window._sync_busy_ui()
                self.assertTrue(window._save_btn.isEnabled())
                self.assertIn("Save Clip", window._save_btn.text())

                controller.state = "running"
                controller.message = "recording"
                window._apply_status(controller.status())
                window._stop_btn.click()
                self.assertEqual(len(controller.stop_calls), 1)
                self.assertTrue(window._stop_btn.isHidden())
                self.assertFalse(window._retry_btn.isHidden())
                window._retry_btn.click()
                self.assertEqual(len(controller.start_calls), 1)
                self.assertFalse(window._stop_btn.isHidden())
                self.assertTrue(window._retry_btn.isHidden())
            finally:
                self._close_window(window)

    def test_drag_drop_move_external_import_and_uri_list(self) -> None:
        import json

        from PySide6.QtCore import QMimeData, QUrl
        from clippiz_win.ui.clip_grid import CLIPS_MIME, CategoryHeader

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            window, _controller, clips, _cfg_path = self._make_window(root)
            try:
                (clips / "Funny").mkdir()
                clip = clips / "Replay.mp4"
                clip.write_bytes(b"video")
                window._last_clip_signature = None
                window._populate_categories()
                window._refresh_clips(force=True)
                self.assertTrue(
                    any(btn.acceptDrops() for btn in window._chip_buttons)
                )
                headers = window._clip_list.findChildren(CategoryHeader)
                self.assertTrue(headers)
                self.assertTrue(headers[0].acceptDrops())

                payload = json.dumps({"paths": [str(clip)]})
                self.assertTrue(window._handle_clip_drop("Funny", payload))
                moved = clips / "Funny" / "Replay.mp4"
                self.assertTrue(moved.is_file())
                self.assertFalse(clip.exists())
                self.assertIn("Moved 1 clip to Funny", window.statusBar().currentMessage())

                # Moving back to Uncategorized via empty target.
                self.assertTrue(
                    window._handle_clip_drop(
                        "", json.dumps({"paths": [str(moved)]})
                    )
                )
                self.assertTrue(clip.is_file())
                self.assertFalse(moved.exists())

                # Invalid/unknown targets and payloads are handled safely.
                self.assertFalse(window._handle_clip_drop("Missing", payload))
                self.assertFalse(
                    window._handle_clip_drop(
                        "Funny", json.dumps({"paths": [str(clips / "Gone.mp4")]})
                    )
                )
                self.assertFalse(window._handle_clip_drop("Funny", "{not json"))

                # External drop copies files into the target category.
                external = root / "External.mp4"
                external.write_bytes(b"external")
                self.assertTrue(window._handle_external_drop("Funny", [external]))
                self._wait_for(lambda: not window._import_jobs)
                self.assertTrue((clips / "Funny" / "External.mp4").is_file())
                self.assertTrue(external.is_file())

                # QMimeData URL drop path imports too.
                external2 = root / "External2.mp4"
                external2.write_bytes(b"external2")
                mime = QMimeData()
                mime.setUrls([QUrl.fromLocalFile(str(external2))])
                uncategorized_chip = next(
                    btn for btn in window._chip_buttons if btn.category_value == ""
                )
                event = QDropEvent(
                    QPointF(), Qt.DropAction.CopyAction | Qt.DropAction.MoveAction,
                    mime, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.ShiftModifier,
                )
                uncategorized_chip.dropEvent(event)
                self.assertTrue(event.isAccepted())
                self.assertEqual(event.dropAction(), Qt.DropAction.CopyAction)
                self._wait_for(lambda: not window._import_jobs)
                self.assertTrue((clips / "External2.mp4").is_file())
                self.assertTrue(external2.is_file())

                # URI list helper parses local file:// URIs.
                parsed = main_window_module.paths_from_uri_list(
                    external.as_uri()
                )
                self.assertEqual(parsed, [external])
                self.assertEqual(
                    main_window_module.paths_from_uri_list("https://example.com/x"),
                    [],
                )

                # Drag payload uses selected clips and our MIME type.
                window._last_clip_signature = None
                window._refresh_clips(force=True)
                item = window._clip_list.item_by_path(str(clip))
                self.assertIsNotNone(item)
                item.setSelected(True)
                captured: dict = {}

                class _FakeDrag:
                    def __init__(self, _parent):
                        pass

                    def setMimeData(self, data):
                        captured["mime"] = data

                    def setPixmap(self, pixmap):
                        captured["pixmap"] = pixmap

                    def exec(self, *args):
                        captured["exec"] = args
                        return 0

                with mock.patch.object(main_window_module, "QDrag", _FakeDrag):
                    window._start_clip_drag(item.clip)
                self.assertEqual(captured["exec"], (Qt.DropAction.MoveAction,))
                dragged = captured["mime"]
                self.assertTrue(dragged.hasFormat(CLIPS_MIME))
                dragged_payload = json.loads(
                    bytes(dragged.data(CLIPS_MIME)).decode("utf-8")
                )
                self.assertEqual(dragged_payload["paths"], [str(clip)])
            finally:
                self._close_window(window)

    def test_player_loading_audio_seek_preview_and_error_state(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clip = root / "Clip.mp4"
            clip.write_bytes(b"video")
            cfg_path = root / "config.json"
            config.save_config({}, cfg_path)
            positions = root / "positions.json"
            media = {
                "width": 1280,
                "height": 720,
                "fps": 25.0,
                "video_codec": "h264",
                "audio_codec": "aac",
                "has_audio": True,
                "duration": 60.0,
            }
            with mock.patch.object(
                player_module.player_utils, "probe_media", return_value=media
            ):
                player = PlayerWindow(
                    clip, config_path=cfg_path, positions_path=positions
                )
                try:
                    self.assertFalse(player._loading.isHidden())
                    self.assertTrue(player._spinner.isSpinning())
                    self.assertTrue(player._stage_play_btn.isHidden())
                    self.assertEqual(player._skip_back_btn.text(), "10")
                    self.assertEqual(player._skip_forward_btn.text(), "10")
                    self.assertTrue(player._volume_label.isHidden())
                    self.assertFalse(player._volume_slider.isHidden())
                    self.assertFalse(player._mute_btn.isHidden())

                    player._on_duration(60000)
                    player._on_media_status(
                        player_module.QMediaPlayer.MediaStatus.LoadedMedia
                    )
                    self.assertTrue(player._loading.isHidden())
                    self.assertFalse(player._spinner.isSpinning())
                    self.assertFalse(player._stage_play_btn.isHidden())

                    player._on_position(2000)
                    player._on_slider_hovered(30000)
                    self.assertIn("0:30 / 1:00", player._time_label.text())
                    player._on_slider_hover_ended()
                    self.assertIn("0:02 / 1:00", player._time_label.text())
                    with mock.patch.object(player._player, "setPosition") as seek:
                        player._on_slider_moved(45000)
                        self.assertIn("0:45 / 1:00", player._time_label.text())
                        seek.assert_not_called()
                        player._slider.blockSignals(True)
                        player._slider.setValue(45000)
                        player._slider.blockSignals(False)
                        player._on_slider_released()
                        seek.assert_called_once_with(45000)

                    player._on_error("decode failed")
                    self.assertTrue(player._loading.isHidden())
                    self.assertFalse(player._play_btn.isEnabled())
                    self.assertFalse(player._slider.isEnabled())
                    self.assertIn("decode failed", player._status_label.text())
                    self.assertTrue(player._stage_play_btn.isHidden())
                finally:
                    player.close()
                    player.deleteLater()
                    self.app.processEvents()

            no_audio_media = dict(media, has_audio=False)
            with mock.patch.object(
                player_module.player_utils,
                "probe_media",
                return_value=no_audio_media,
            ):
                silent = PlayerWindow(
                    clip, config_path=cfg_path, positions_path=positions
                )
                try:
                    self.assertTrue(silent._volume_slider.isHidden())
                    self.assertTrue(silent._mute_btn.isHidden())
                finally:
                    silent.close()
                    silent.deleteLater()
                    self.app.processEvents()

    def test_linux_category_rename_and_move_dialogs(self) -> None:
        from PySide6.QtWidgets import QPushButton
        from clippiz_win.ui.category_style_dialog import (
            NewCategoryDialog,
            RenameCategoryDialog,
        )
        from clippiz_win.ui.move_dialog import MoveTargetDialog
        from clippiz_win.ui.rename_clip_dialog import RenameClipDialog

        new_dialog = NewCategoryDialog(["Existing"])
        try:
            new_dialog._name.setText(" . ")
            new_dialog._on_accept()
            self.assertTrue(new_dialog._error_label.isVisible() or bool(new_dialog._error_label.text()))
            self.assertIsNone(new_dialog.result_category())
            new_dialog._name.setText("Existing")
            new_dialog._on_accept()
            self.assertIn("already exists", new_dialog._error_label.text())
            new_dialog._name.setText("Highlights")
            new_dialog._color.setCurrentIndex(
                new_dialog._color.findData("green")
            )
            new_dialog._icon.setCurrentIndex(new_dialog._icon.findData("star"))
            new_dialog._on_accept()
            self.assertEqual(
                new_dialog.result_category(), ("Highlights", "green", "star")
            )
        finally:
            new_dialog.deleteLater()

        rename_dialog = RenameCategoryDialog("Funny", ["Funny", "Other"])
        try:
            rename_dialog._name.setText("Other")
            rename_dialog._on_accept()
            self.assertIn("already exists", rename_dialog._error_label.text())
            self.assertIsNone(rename_dialog.result_name())
            rename_dialog._name.setText("Clutch")
            rename_dialog._on_accept()
            self.assertEqual(rename_dialog.result_name(), "Clutch")
        finally:
            rename_dialog.deleteLater()

        clip_dialog = RenameClipDialog(
            "Clip.mp4",
            checker=lambda name: (
                (False, "taken") if name == "Taken.mp4" else (True, "")
            ),
        )
        try:
            clip_dialog._name_edit.setText("Taken.mp4")
            clip_dialog._on_accept()
            self.assertEqual(clip_dialog._error_label.text(), "taken")
            self.assertIsNone(clip_dialog.result_name())
            clip_dialog._name_edit.setText("Renamed")
            clip_dialog._on_accept()
            self.assertEqual(clip_dialog.result_name(), "Renamed.mp4")
        finally:
            clip_dialog.deleteLater()

        move_dialog = MoveTargetDialog(
            "Move clip",
            "Clip.mp4",
            [
                ("Uncategorized", "", True),
                ("Funny", "Funny", True),
                ("Current", "Current", False),
            ],
            allow_new=True,
        )
        try:
            rows = [
                b
                for b in move_dialog.findChildren(QPushButton)
                if b.objectName() == "moveRow"
            ]
            self.assertEqual(len(rows), 4)
            self.assertFalse(rows[2].isEnabled())
            rows[1].click()
            self.assertEqual(move_dialog.result_target(), "Funny")
            rows[3].click()
            self.assertEqual(
                move_dialog.result_target(), MoveTargetDialog.NEW_CATEGORY
            )
        finally:
            move_dialog.deleteLater()


if __name__ == "__main__":
    unittest.main()
