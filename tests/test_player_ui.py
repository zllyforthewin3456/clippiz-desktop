"""Tests for the built-in clip player (probe helpers + Xvfb GUI smoke test)."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))
TESTS_TMP = PROJECT / "tests" / "tmp"

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from test_gallery_ui import make_test_clip  # noqa: E402


class PlayerProbeTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="player_probe_", dir=TESTS_TMP))
        self.clip = self.root / "probe.mp4"
        if not make_test_clip(self.clip, seconds=3.0, size="640x360"):
            shutil.rmtree(self.root, ignore_errors=True)
            self.skipTest("ffmpeg/libx264 not available")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_probe_media_and_clock_format(self) -> None:
        from clippiz import player

        info = player.probe_media(self.clip)
        self.assertEqual((info["width"], info["height"]), (640, 360))
        self.assertEqual((info["out_w"], info["out_h"]), (640, 360))
        self.assertTrue(info["has_audio"])
        self.assertGreater(info["duration"], 2.5)
        self.assertLess(info["duration"], 4.0)
        self.assertAlmostEqual(info["fps"], 30.0, delta=0.5)
        self.assertEqual(info["video_codec"], "h264")
        self.assertEqual(info["audio_codec"], "aac")
        media_info = player.format_media_info(info)
        self.assertIn("640×360", media_info)
        self.assertIn("30 fps", media_info)
        self.assertIn("H.264", media_info)
        self.assertIn("AAC", media_info)
        self.assertEqual(player.format_clock(0), "0:00")
        self.assertEqual(player.format_clock(65), "1:05")
        self.assertEqual(player.format_clock(3661), "1:01:01")

    def test_player_preferences_config_validation(self) -> None:
        from clippiz import config

        defaults = config.normalize_config({})
        self.assertEqual(defaults["player_volume"], 100)
        self.assertIs(defaults["player_muted"], False)
        self.assertEqual(defaults["player_width"], config.PLAYER_DEFAULT_WIDTH)
        self.assertEqual(defaults["player_height"], config.PLAYER_DEFAULT_HEIGHT)
        self.assertIs(defaults["player_fullscreen"], False)
        self.assertEqual(defaults["player_speed"], 1.0)
        self.assertIs(defaults["player_loop"], False)
        for key in config.PLAYER_STATE_CONFIG_KEYS:
            self.assertNotIn(key, config.RESTART_KEYS)

        cooked = config.normalize_config(
            {
                "player_volume": 150,
                "player_muted": "yes",
                "player_width": "800",
                "player_height": 99999,
                "player_fullscreen": "1",
                "player_speed": "1.5",
                "player_loop": "yes",
            }
        )
        self.assertEqual(cooked["player_volume"], 100)
        self.assertIs(cooked["player_muted"], True)
        self.assertEqual(cooked["player_width"], 800)
        self.assertEqual(cooked["player_height"], config.PLAYER_MAX_HEIGHT)
        self.assertIs(cooked["player_fullscreen"], True)
        self.assertEqual(cooked["player_speed"], 1.5)
        self.assertIs(cooked["player_loop"], True)

        clamped = config.normalize_config(
            {
                "player_volume": -20,
                "player_muted": "off",
                "player_width": 1,
                "player_height": 1,
                "player_fullscreen": "nope",
                "player_speed": 3.0,
                "player_loop": "off",
            }
        )
        self.assertEqual(clamped["player_volume"], 0)
        self.assertIs(clamped["player_muted"], False)
        self.assertEqual(clamped["player_width"], config.PLAYER_MIN_WIDTH)
        self.assertEqual(clamped["player_height"], config.PLAYER_MIN_HEIGHT)
        self.assertIs(clamped["player_fullscreen"], False)
        self.assertEqual(clamped["player_speed"], 1.0)
        self.assertIs(clamped["player_loop"], False)

        self.assertEqual(config.validate_player_speed(0.25), 0.25)
        self.assertEqual(config.validate_player_speed("2"), 2.0)
        for bad_speed in ("fast", float("nan"), 0.75, 3.0):
            with self.assertRaises(ValueError):
                config.validate_player_speed(bad_speed)

        invalid = config.normalize_config(
            {"player_volume": "loud", "player_muted": None, "player_width": None}
        )
        self.assertEqual(invalid["player_volume"], 100)
        self.assertIs(invalid["player_muted"], False)
        self.assertEqual(invalid["player_width"], config.PLAYER_DEFAULT_WIDTH)

    def test_player_scroll_wheel_adjusts_volume(self) -> None:
        from clippiz import player

        calls = []
        fake = type(
            "Fake",
            (),
            {"_media_error": None, "_change_volume": lambda self, delta: calls.append(delta)},
        )()
        self.assertTrue(player.PlayerWindow._on_scroll(fake, None, 0.0, -1.0))
        self.assertTrue(player.PlayerWindow._on_scroll(fake, None, 0.0, 1.0))
        self.assertFalse(player.PlayerWindow._on_scroll(fake, None, 0.0, 0.0))
        self.assertEqual(calls, [5, -5])

    def test_playback_speed_and_volume_helpers(self) -> None:
        from clippiz import player

        self.assertEqual(player.atempo_filter(0.25), "atempo=0.5,atempo=0.5")
        self.assertEqual(player.atempo_filter(0.5), "atempo=0.5")
        self.assertEqual(player.atempo_filter(1.0), "atempo=1")
        self.assertEqual(player.atempo_filter(1.5), "atempo=1.5")
        self.assertEqual(player.atempo_filter(2.0), "atempo=2")
        self.assertEqual(player.atempo_filter(4.0), "atempo=2,atempo=2")
        labels = [player.format_playback_speed(speed) for speed in player.PLAYBACK_SPEEDS]
        self.assertEqual(labels, ["0.25×", "0.5×", "1×", "1.5×", "2×"])
        current = 1.0
        cycle = [current]
        for _ in range(len(player.PLAYBACK_SPEEDS)):
            current = player.next_playback_speed(current)
            cycle.append(current)
        self.assertEqual(cycle, [1.0, 1.5, 2.0, 0.25, 0.5, 1.0])
        self.assertEqual(
            player.format_media_info(
                {
                    "width": 1920,
                    "height": 1080,
                    "fps": 59.94,
                    "video_codec": "h264",
                    "audio_codec": "opus",
                }
            ),
            "1920×1080 · 59.94 fps · H.264 · Opus",
        )

    def test_resume_positions_are_persisted_privately(self) -> None:
        from clippiz import player_state

        config_dir = self.root / "private-config"
        with mock.patch.object(player_state.paths, "CONFIG_DIR", config_dir):
            self.assertEqual(player_state.load_positions(), {})
            self.assertTrue(player_state.save_position(self.clip, 12.5))
            saved = player_state.load_positions()
            self.assertEqual(saved, {str(self.clip): 12.5})
            store = config_dir / "player_positions.json"
            self.assertTrue(store.is_file())
            self.assertEqual(stat.S_IMODE(store.stat().st_mode), 0o600)
            self.assertEqual(
                json.loads(store.read_text(encoding="utf-8")),
                {str(self.clip): 12.5},
            )
            leftovers = [p.name for p in config_dir.iterdir() if p.name != store.name]
            self.assertEqual(leftovers, [])
            self.assertAlmostEqual(
                player_state.resume_position_for(self.clip, 60.0), 12.5
            )
            self.assertEqual(player_state.resume_position_for(self.clip, 13.5), 0.0)
            self.assertEqual(player_state.resume_position_for(self.clip, 60.0), 12.5)
            self.assertTrue(player_state.save_position(self.clip, 2.0))
            self.assertEqual(player_state.get_position(self.clip), 2.0)
            self.assertTrue(player_state.clear_position(self.clip))
            self.assertEqual(player_state.load_positions(), {})
            store.write_text("{broken", encoding="utf-8")
            self.assertEqual(player_state.load_positions(), {})

    def test_resume_positions_remap_across_rename_move_and_category(self) -> None:
        from clippiz import player_state

        config_dir = self.root / "remap-config"
        old = config_dir / "clips" / "Old" / "clip.mp4"
        renamed = config_dir / "clips" / "Old" / "renamed.mp4"
        moved = config_dir / "clips" / "New" / "renamed.mp4"
        other = config_dir / "clips" / "New" / "other.mp4"
        with mock.patch.object(player_state.paths, "CONFIG_DIR", config_dir):
            self.assertTrue(player_state.save_position(old, 12.0))
            self.assertTrue(player_state.move_position(old, renamed))
            self.assertEqual(player_state.get_position(old), 0.0)
            self.assertEqual(player_state.get_position(renamed), 12.0)
            mapping = {renamed: moved, "missing.mp4": other}
            self.assertEqual(player_state.remap_positions(mapping), 1)
            self.assertEqual(player_state.get_position(renamed), 0.0)
            self.assertEqual(player_state.get_position(moved), 12.0)
            self.assertTrue(
                player_state.save_position(config_dir / "clips" / "Old2" / "extra.mp4", 4.0)
            )
            self.assertEqual(
                player_state.remap_prefix_positions(
                    config_dir / "clips" / "Old2",
                    config_dir / "clips" / "Renamed2",
                ),
                1,
            )
            self.assertEqual(
                player_state.get_position(config_dir / "clips" / "Renamed2" / "extra.mp4"),
                4.0,
            )
            self.assertTrue(player_state.clear_position(moved))
            self.assertEqual(player_state.get_position(moved), 0.0)

    def test_clear_all_resume_positions(self) -> None:
        from clippiz import player_state
        config_dir = self.root / "clear-all"
        with mock.patch.object(player_state.paths, "CONFIG_DIR", config_dir):
            self.assertTrue(player_state.save_position("a.mp4", 2.0))
            self.assertTrue(player_state.save_position("b.mp4", 3.0))
            self.assertEqual(player_state.clear_all_positions(), 2)
            self.assertEqual(player_state.load_positions(), {})
            self.assertEqual(player_state.clear_all_positions(), 0)

    def test_prune_missing_resume_positions(self) -> None:
        from clippiz import player_state

        config_dir = self.root / "prune-config"
        keep = config_dir / "clips" / "keep.mp4"
        gone = config_dir / "clips" / "gone.mp4"
        with mock.patch.object(player_state.paths, "CONFIG_DIR", config_dir):
            self.assertTrue(player_state.save_position(keep, 5.0))
            self.assertTrue(player_state.save_position(gone, 7.0))
            removed = player_state.prune_missing_positions([keep])
            self.assertEqual(removed, [str(gone)])
            self.assertEqual(player_state.load_positions(), {str(keep): 5.0})
            self.assertEqual(player_state.prune_missing_positions([keep]), [])

    def test_resume_position_thresholds(self) -> None:
        from clippiz import player_state

        self.assertEqual(player_state.resume_position(0.5, 60.0), 0.0)
        self.assertEqual(player_state.resume_position(1.0, 60.0), 0.0)
        self.assertEqual(player_state.resume_position(1.1, 60.0), 1.1)
        self.assertEqual(player_state.resume_position(59.0, 60.0), 0.0)
        self.assertEqual(player_state.resume_position(58.0, 60.0), 58.0)
        self.assertEqual(player_state.resume_position(float("nan"), 60.0), 0.0)
        self.assertEqual(player_state.resume_position(5.0, 0.0), 0.0)

    def test_player_hotkey_config_validation(self) -> None:
        from clippiz import config

        defaults = config.normalize_config({})
        self.assertTrue(defaults["player_hotkeys_enabled"])
        for action, expected in config.PLAYER_HOTKEY_DEFAULTS.items():
            self.assertEqual(defaults[f"player_hotkey_{action}"], expected)
        self.assertEqual(defaults["player_hotkey_save_frame"], "C")
        self.assertEqual(defaults["player_hotkey_speed_next"], "S")
        self.assertEqual(defaults["player_hotkey_loop_toggle"], "L")
        self.assertEqual(defaults["player_hotkey_speed_reset"], "1")
        self.assertIn(("speed_reset", "Reset playback speed to 1x"), config.PLAYER_HOTKEY_ACTIONS)
        self.assertEqual(defaults["player_hotkey_volume_up"], "Up")
        self.assertEqual(defaults["player_hotkey_volume_down"], "Down")
        self.assertEqual(defaults["player_hotkey_skip_back_long"], "Page_Up")
        self.assertEqual(defaults["player_hotkey_skip_forward_long"], "Page_Down")
        self.assertEqual(defaults["player_hotkey_frame_back"], "Comma")
        self.assertEqual(defaults["player_hotkey_frame_forward"], "Period")
        self.assertEqual(config.validate_player_hotkey("comma"), "Comma")
        self.assertEqual(config.validate_player_hotkey("period"), "Period")
        self.assertIn(("skip_back_long", "Skip back 60 seconds"), config.PLAYER_HOTKEY_ACTIONS)
        self.assertIn(("skip_forward_long", "Skip forward 60 seconds"), config.PLAYER_HOTKEY_ACTIONS)
        self.assertIn(
            ("save_frame", "Save current frame"),
            config.PLAYER_HOTKEY_ACTIONS,
        )
        self.assertIn(("speed_next", "Cycle playback speed"), config.PLAYER_HOTKEY_ACTIONS)
        self.assertIn(("loop_toggle", "Toggle loop playback"), config.PLAYER_HOTKEY_ACTIONS)
        self.assertEqual(config.validate_player_hotkey("space"), "Space")
        self.assertEqual(config.validate_player_hotkey("left"), "Left")
        self.assertEqual(config.validate_player_hotkey("p"), "P")
        self.assertEqual(config.validate_player_hotkey("f11"), "F11")
        self.assertEqual(config.validate_player_hotkey("Disabled"), "None")
        self.assertEqual(config.validate_player_hotkey(""), "None")
        with self.assertRaises(ValueError):
            config.validate_player_hotkey("NotAKey")
        cooked = config.normalize_config(
            {
                "player_hotkeys_enabled": "no",
                "player_hotkey_play_pause": "P",
                "player_hotkey_skip_back": "None",
                "player_hotkey_skip_forward": "NotAKey",
            }
        )
        self.assertFalse(cooked["player_hotkeys_enabled"])
        self.assertEqual(cooked["player_hotkey_play_pause"], "P")
        self.assertEqual(cooked["player_hotkey_skip_back"], "None")
        self.assertEqual(
            cooked["player_hotkey_skip_forward"],
            config.PLAYER_HOTKEY_DEFAULTS["skip_forward"],
        )
        for key in config.PLAYER_HOTKEY_CONFIG_KEYS:
            self.assertNotIn(key, config.RESTART_KEYS)
        self.assertIn("fps", config.RESTART_KEYS)
        self.assertNotIn("hotkey", config.RESTART_KEYS)

    def test_large_video_is_scaled_to_player_bounds(self) -> None:
        from clippiz import player

        big = self.root / "big.mp4"
        result = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=0.5:size=1920x1080:rate=10",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(big),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        if result.returncode != 0:
            self.skipTest("ffmpeg/libx264 not available")
        info = player.probe_media(big)
        self.assertLessEqual(info["out_w"], 960)
        self.assertLessEqual(info["out_h"], 540)
        self.assertEqual((info["out_w"], info["out_h"]), (960, 540))


@unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run is required for GUI smoke tests")
@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required to create a test clip")
class PlayerGuiTest(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="player_gui_", dir=TESTS_TMP))
        clips_dir = self.root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        if not make_test_clip(clips_dir / "Player_Test.mp4", seconds=4.0, size="640x360"):
            shutil.rmtree(self.root, ignore_errors=True)
            self.skipTest("ffmpeg/libx264 not available")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_gallery_opens_builtin_player_and_controls(self) -> None:
        script = r"""
import os, sys, traceback
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
from gi.repository import Gdk, GLib
from clippiz import config, gallery, player as player_mod

failed = {"v": False}
app = gallery.ClippizApp()
state = {}

def fail(msg):
    failed["v"] = True
    print("FAIL:", msg, flush=True)

def cfg_value(key):
    return config.load_config().get(key)

def after_boot():
    try:
        win = app.window
        assert win is not None, "no gallery window"
        print("clips=", len(win._clips), flush=True)
        if len(win._clips) != 1:
            fail("expected 1 clip")
            app.quit()
            return False
        win._play_clip(win._clips[0])
        pw = win._player_win
        assert pw is not None, "built-in player did not open"
        state["pw"] = pw
        state["win"] = win
        GLib.timeout_add(700, check_initial)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_initial():
    try:
        pw = state["pw"]
        pos = pw.current_pos()
        print("initial: playing=%s dur=%.2f pos=%.2f frames=%d progress=%.2f" % (
            pw._playing, pw._duration, pos, pw._frame_count, pw._progress.get_fraction()
        ), flush=True)
        if not pw._playing:
            fail("player should autoplay")
        if pw._duration < 3.0:
            fail("player duration missing")
        if pw._picture.get_paintable() is None:
            fail("first frame not rendered")
        if pw._frame_count <= 0:
            fail("frame counter zero")
        if pos < 0.15:
            fail("playback time did not advance")
        if pw._progress.get_fraction() <= 0.0:
            fail("progress did not advance")
        if "/ 0:04" not in pw._time_label.get_label():
            fail("time label wrong: %r" % pw._time_label.get_label())
        info = pw._info_text
        print("info:", info, flush=True)
        for fragment in ("640×360", "30 fps", "H.264", "AAC"):
            if fragment not in info:
                fail("media info missing %r: %r" % (fragment, info))
        if not pw._frame_label.get_label().startswith("Frame"):
            fail("frame readout missing")
        assert not pw._inspector.get_reveal_child()
        pw._details_btn.set_active(True)
        assert pw._inspector.get_reveal_child()
        details = pw._inspector.get_child().get_child().get_child()
        fields = {}
        field = details.get_first_child().get_next_sibling().get_next_sibling()
        while field is not None:
            fields[field.get_first_child().get_label()] = field.get_last_child().get_label()
            field = field.get_next_sibling()
        if fields.get("File path") != str(pw.path) or not fields.get("Average bitrate", "").endswith("kb/s"):
            fail("clip details missing path or bitrate: %r" % fields)
        pw._details_btn.set_active(False)
        assert not pw._inspector.get_reveal_child()
        if pw._speed_btn.get_label() != "1×":
            fail("initial speed label wrong: %r" % pw._speed_btn.get_label())
        if pw._loop_btn.get_active() or pw._loop:
            fail("loop should start off")
        if "Loop" not in (pw._loop_btn.get_tooltip_text() or ""):
            fail("loop tooltip missing")
        if "(L)" not in (pw._loop_btn.get_tooltip_text() or ""):
            fail("loop toggle shortcut missing from tooltip")
        if "(S)" not in (pw._speed_btn.get_tooltip_text() or ""):
            fail("speed cycle shortcut missing from tooltip")
        if "(C)" not in (pw._frame_save_btn.get_tooltip_text() or ""):
            fail("save-frame shortcut missing from tooltip")
        if "file manager" not in (pw._reveal_btn.get_tooltip_text() or "").lower():
            fail("player reveal button missing tooltip")
        if "copy clip path" not in (pw._copy_path_btn.get_tooltip_text() or "").lower():
            fail("player copy-path button missing tooltip")
        if "(Down/Up)" not in (pw._volume_scale.get_tooltip_text() or ""):
            fail("volume shortcuts missing from tooltip")
        if pw._volume_scale.get_value() != 100:
            fail("initial volume should be 100")
        if pw._volume_scale.get_visible() or pw._mute_btn.get_visible():
            fail("audio controls should be hidden when audio is disabled")
        pw._toggle_play()
        state["paused_pos"] = pw.current_pos()
        state["paused_frames"] = pw._frame_count
        GLib.timeout_add(350, check_paused)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_paused():
    try:
        pw = state["pw"]
        print("paused: playing=%s pos=%.2f saved=%.2f center=%s" % (
            pw._playing, pw.current_pos(), state["paused_pos"], pw._center_btn.get_visible()
        ), flush=True)
        if pw._playing:
            fail("player did not pause")
        if abs(pw.current_pos() - state["paused_pos"]) > 0.06:
            fail("position changed while paused")
        if not pw._center_btn.get_visible():
            fail("center play button should show while paused")
        # Volume slider updates and persists to config immediately.
        pw._volume_scale.set_value(42)
        print("volume:", pw._volume, cfg_value("player_volume"), flush=True)
        if pw._volume != 42:
            fail("volume did not update from slider")
        if cfg_value("player_volume") != 42:
            fail("player_volume was not persisted")
        if "42" not in (pw._volume_scale.get_tooltip_text() or ""):
            fail("volume tooltip did not update")
        if not pw._on_key_pressed(None, Gdk.KEY_Down, 0, Gdk.ModifierType(0)):
            fail("volume down shortcut was not handled")
        if pw._volume != 37:
            fail("volume down shortcut did not step volume")
        if not pw._on_key_pressed(None, Gdk.KEY_Up, 0, Gdk.ModifierType(0)):
            fail("volume up shortcut was not handled")
        if pw._volume != 42:
            fail("volume up shortcut did not restore volume")
        # Mute persists too (temporarily allow the audio path; paused so no sound).
        original_audio = player_mod.AUDIO_ENABLED
        player_mod.AUDIO_ENABLED = True
        try:
            pw._toggle_mute()
        finally:
            player_mod.AUDIO_ENABLED = original_audio
        if not pw._muted:
            fail("mute did not toggle on")
        if cfg_value("player_muted") is not True:
            fail("player_muted was not persisted")
        # Frame-by-frame stepping pauses and decodes a preview frame.
        state["step_base_pos"] = pw.current_pos()
        state["step_base_frames"] = pw._frame_count
        state["step_base_progress"] = pw._progress.get_fraction()
        pw._step_frame(1)
        GLib.timeout_add(450, check_frame_forward)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_frame_forward():
    try:
        pw = state["pw"]
        expected = state["step_base_pos"] + 1.0 / pw._fps
        print("frame-fwd: pos=%.3f expected=%.3f frames=%d progress=%.3f" % (
            pw.current_pos(), expected, pw._frame_count, pw._progress.get_fraction()
        ), flush=True)
        if pw._playing:
            fail("frame step should pause playback")
        if abs(pw.current_pos() - expected) > 0.03:
            fail("frame forward did not move one frame")
        if pw._frame_count <= state["step_base_frames"]:
            fail("frame forward did not decode a preview frame")
        if pw._progress.get_fraction() <= state["step_base_progress"]:
            fail("progress did not update after frame step")
        state["step_fwd_pos"] = pw.current_pos()
        state["step_fwd_frames"] = pw._frame_count
        pw._step_frame(-1)
        GLib.timeout_add(450, check_frame_back)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_frame_back():
    try:
        pw = state["pw"]
        expected = state["step_fwd_pos"] - 1.0 / pw._fps
        print("frame-back: pos=%.3f expected=%.3f frames=%d" % (
            pw.current_pos(), expected, pw._frame_count
        ), flush=True)
        if abs(pw.current_pos() - expected) > 0.03:
            fail("frame back did not move back one frame")
        if pw._frame_count <= state["step_fwd_frames"]:
            fail("frame back did not decode a preview frame")
        pw._skip(-10.0)
        GLib.timeout_add(500, check_skip_back)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_skip_back():
    try:
        pw = state["pw"]
        print("skip-back: pos=%.2f frames=%d" % (pw.current_pos(), pw._frame_count), flush=True)
        if pw.current_pos() > 0.15:
            fail("skip back should clamp to 0")
        if pw._picture.get_paintable() is None:
            fail("no frame after skip back")
        pw._seek_to(1.0)
        GLib.timeout_add(500, check_seek)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_seek():
    try:
        pw = state["pw"]
        print("seek-1s: pos=%.2f frames=%d progress=%.2f" % (
            pw.current_pos(), pw._frame_count, pw._progress.get_fraction()
        ), flush=True)
        if abs(pw.current_pos() - 1.0) > 0.12:
            fail("seek to 1s failed")
        if pw._frame_count <= state["paused_frames"]:
            fail("new frame was not decoded after seek")
        # Cycle playback speed with the button (paused: preview stays at 1.0s).
        speed_pos = pw.current_pos()
        labels = [pw._speed_btn.get_label()]
        for _ in range(len(player_mod.PLAYBACK_SPEEDS)):
            pw._speed_btn.emit("clicked")
            labels.append(pw._speed_btn.get_label())
        print("speeds:", labels, flush=True)
        if labels != ["1×", "1.5×", "2×", "0.25×", "0.5×", "1×"]:
            fail("speed cycle labels wrong: %r" % (labels,))
        if cfg_value("player_speed") != 1.0:
            fail("player_speed was not persisted: %r" % cfg_value("player_speed"))
        if "1×" not in (pw._speed_btn.get_tooltip_text() or ""):
            fail("speed tooltip missing current speed")
        if abs(pw.current_pos() - speed_pos) > 0.06:
            fail("speed change while paused moved position")
        if pw._playing:
            fail("speed change while paused should stay paused")
        # Simulate the right-arrow/forward key handler.
        handled = pw._on_key_pressed(None, Gdk.KEY_Right, 0, Gdk.ModifierType(0))
        if not handled:
            fail("Right arrow was not handled")
        GLib.timeout_add(450, check_key_forward)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_key_forward():
    try:
        pw = state["pw"]
        print("key-forward: pos=%.2f dur=%.2f" % (pw.current_pos(), pw._duration), flush=True)
        if pw.current_pos() < pw._duration - 0.3:
            fail("forward key did not move toward end")
        # Hotkeys can be remapped or disabled through Settings/config.
        custom = config.load_config()
        custom["player_hotkey_skip_back"] = "None"
        custom["player_hotkey_play_pause"] = "P"
        custom["player_hotkey_skip_forward"] = "X"
        pw.reload_hotkeys(custom)
        if "X" not in pw._forward_btn.get_tooltip_text():
            fail("remapped hotkey not reflected in tooltip")
        if pw._on_key_pressed(None, Gdk.KEY_space, 0, Gdk.ModifierType(0)):
            fail("old Space shortcut still handled after remap")
        if not pw._on_key_pressed(None, Gdk.KEY_x, 0, Gdk.ModifierType(0)):
            fail("new X shortcut was not handled")
        disabled = config.load_config()
        disabled["player_hotkeys_enabled"] = False
        pw.reload_hotkeys(disabled)
        if pw._on_key_pressed(None, Gdk.KEY_x, 0, Gdk.ModifierType(0)):
            fail("hotkey was handled while player shortcuts were disabled")
        if "X" in pw._forward_btn.get_tooltip_text():
            fail("disabled hotkey still shown in tooltip")
        pw.reload_hotkeys(config.DEFAULTS)
        pw._loop_btn.set_active(True)
        if not (pw._loop_btn.get_active() and pw._loop):
            fail("loop toggle did not turn on")
        if "on" not in (pw._loop_btn.get_tooltip_text() or "").lower():
            fail("loop tooltip did not reflect on state")
        if cfg_value("player_loop") is not True:
            fail("player_loop was not persisted")
        # Jump back to 2s, resume playback, verify progress advances again.
        pw._seek_to(2.0)
        pw._toggle_play()
        GLib.timeout_add(650, check_resume)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_resume():
    try:
        pw = state["pw"]
        print("resumed: playing=%s pos=%.2f frames=%d" % (
            pw._playing, pw.current_pos(), pw._frame_count
        ), flush=True)
        if not pw._playing:
            fail("player did not resume")
        if pw.current_pos() < 2.25:
            fail("playback did not advance after resume")
        # Changing speed while playing restarts streams at the same media time.
        before_speed = pw.current_pos()
        pw._speed_btn.emit("clicked")
        print("speed-live:", pw._speed_btn.get_label(), pw._playing, pw.current_pos(), flush=True)
        if pw._speed_btn.get_label() != "1.5×":
            fail("live speed change label wrong")
        if not pw._playing:
            fail("speed change while playing should keep playing")
        if pw.current_pos() < before_speed - 0.08:
            fail("speed change while playing jumped position")
        state["speed_live_pos"] = pw.current_pos()
        GLib.timeout_add(350, check_speed_live)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_speed_live():
    try:
        pw = state["pw"]
        pos = pw.current_pos()
        print("speed-live-after: playing=%s pos=%.2f from=%.2f" % (
            pw._playing, pos, state["speed_live_pos"]
        ), flush=True)
        if not pw._playing:
            fail("player stopped after speed change")
        if pos <= state["speed_live_pos"] + 0.25:
            fail("playback did not advance faster at 1.5x")
        pw._set_speed(1.0)
        if pw._speed_btn.get_label() != "1×":
            fail("could not reset speed to 1x")
        if not pw._playing:
            fail("reset speed stopped playback")
        # Loop on: reaching the end restarts from the beginning.
        pw._seek_to(pw._duration - 0.35, keep_playing=True)
        state["loop_frames"] = pw._frame_count
        GLib.timeout_add(1300, check_loop_restart)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_loop_restart():
    try:
        pw = state["pw"]
        pos = pw.current_pos()
        print("loop-restart: playing=%s pos=%.2f frames=%d" % (
            pw._playing, pos, pw._frame_count
        ), flush=True)
        if not pw._playing:
            fail("loop should keep playing after reaching end")
        if pos > 2.2:
            fail("loop did not restart from beginning: pos=%.2f" % pos)
        if pw._frame_count <= state["loop_frames"]:
            fail("loop restart did not render new frames")
        # Loop off: reaching the end stops as before and fills progress.
        pw._loop_btn.set_active(False)
        if pw._loop:
            fail("loop toggle did not turn off")
        pw._seek_to(pw._duration - 0.25, keep_playing=True)
        GLib.timeout_add(1000, check_end_no_loop)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_end_no_loop():
    try:
        pw = state["pw"]
        print("end-no-loop: playing=%s pos=%.2f progress=%.2f" % (
            pw._playing, pw.current_pos(), pw._progress.get_fraction()
        ), flush=True)
        if pw._playing:
            fail("player should stop at the end when loop is off")
        if pw.current_pos() < pw._duration - 0.05:
            fail("end position should be at duration")
        if pw._progress.get_fraction() < 0.99:
            fail("progress should be full at end")
        # Prepare a resumable position, then save size/fullscreen state.
        pw._seek_to(1.8, keep_playing=False)
        pw._toggle_fullscreen()
        if not pw._fullscreen:
            fail("fullscreen toggle did not turn on")
        if cfg_value("player_fullscreen") is not True:
            fail("player_fullscreen was not persisted on toggle")
        saved_size = (cfg_value("player_width"), cfg_value("player_height"))
        print("saved-size:", saved_size, "alloc:", pw.get_width(), pw.get_height(), flush=True)
        if saved_size[0] < config.PLAYER_MIN_WIDTH or saved_size[1] < config.PLAYER_MIN_HEIGHT:
            fail("saved player size out of bounds: %r" % (saved_size,))
        state["saved_size"] = saved_size
        pw.close()
        GLib.timeout_add(350, reopen_player)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def reopen_player():
    try:
        pw = state["pw"]
        win = state["win"]
        if win._player_win is not None:
            fail("gallery still references closed player")
        if pw._video_proc is not None:
            fail("video process not cleaned up")
        if pw._audio_proc is not None:
            fail("audio process not cleaned up")
        persisted = config.load_config()
        print("persisted:", {k: persisted.get(k) for k in (
            "player_volume", "player_muted", "player_width", "player_height",
            "player_fullscreen"
        )}, flush=True)
        if persisted.get("player_volume") != 42:
            fail("volume not persisted across player close")
        if persisted.get("player_muted") is not True:
            fail("mute not persisted across player close")
        if persisted.get("player_fullscreen") is not True:
            fail("fullscreen not persisted on close")
        state["saved_size"] = (
            persisted.get("player_width"), persisted.get("player_height")
        )
        win._play_clip(win._clips[0])
        pw2 = win._player_win
        assert pw2 is not None, "player did not reopen"
        state["pw2"] = pw2
        state["resume_open_pos"] = pw2.current_pos()
        print("reopened: pos=%.2f vol=%s muted=%s fs=%s size=%r" % (
            pw2.current_pos(), pw2._volume, pw2._muted, pw2._fullscreen,
            tuple(pw2.get_default_size())
        ), flush=True)
        if abs(state["resume_open_pos"] - 1.8) > 0.2:
            fail("resume position not restored: %.2f" % state["resume_open_pos"])
        if pw2._volume != 42:
            fail("volume not restored: %r" % pw2._volume)
        if abs(pw2._volume_scale.get_value() - 42) > 0.1:
            fail("volume slider not restored")
        if not pw2._muted:
            fail("muted state not restored")
        if not pw2._fullscreen:
            fail("fullscreen state not restored")
        if tuple(pw2.get_default_size()) != state["saved_size"]:
            fail("window size not restored: %r != %r" % (
                tuple(pw2.get_default_size()), state["saved_size"]
            ))
        GLib.timeout_add(450, check_reopened)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_reopened():
    try:
        pw2 = state["pw2"]
        print("reopened-check: playing=%s pos=%.2f frames=%d fullscreened=%s" % (
            pw2._playing, pw2.current_pos(), pw2._frame_count,
            pw2.get_property("fullscreened")
        ), flush=True)
        if not pw2._playing:
            fail("reopened player should autoplay")
        if pw2.current_pos() < 1.85:
            fail("reopened playback did not continue from resume point")
        if pw2._frame_count <= 0:
            fail("reopened player rendered no frames")
        if not pw2._fullscreen or not pw2._fullscreen_restored:
            fail("fullscreen was not restored on open")
        if "640×360" not in pw2._info_text:
            fail("info label missing after reopen")
        pw2._toggle_fullscreen()
        if pw2._fullscreen:
            fail("fullscreen toggle did not turn off")
        if cfg_value("player_fullscreen") is not False:
            fail("fullscreen off state was not persisted")
        if (cfg_value("player_width"), cfg_value("player_height")) != state["saved_size"]:
            fail("leaving fullscreen overwrote windowed size")
        pw2.close()
        GLib.timeout_add(350, finish)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def finish():
    try:
        pw = state["pw2"]
        win = state["win"]
        if win._player_win is not None:
            fail("gallery still references closed player")
        if pw._video_proc is not None:
            fail("video process not cleaned up")
        if pw._audio_proc is not None:
            fail("audio process not cleaned up")
        print("closed cleanly", flush=True)
        if failed["v"]:
            app.quit()
            return False
        print("PLAYER_SMOKE_OK", flush=True)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
    app.quit()
    return False

GLib.timeout_add(1900, after_boot)
app.run([sys.argv[0]])
sys.exit(1 if failed["v"] else 0)
"""
        env = {
            **os.environ,
            "CLIPPIZ_ROOT": str(self.root),
            "CLIPPIZ_NO_AUTOSTART": "1",
            "CLIPPIZ_NON_UNIQUE": "1",
            "CLIPPIZ_PLAYER_AUDIO": "0",
            "XDG_CONFIG_HOME": str(self.root / "xdg-config"),
            "XDG_CACHE_HOME": str(self.root / "xdg-cache"),
            "GSETTINGS_BACKEND": "memory",
            "GDK_BACKEND": "x11",
            "GSK_RENDERER": "cairo",
        }
        try:
            result = subprocess.run(
                [
                    "xvfb-run",
                    "-a",
                    "-s",
                    "-screen 0 1280x1024x24",
                    sys.executable,
                    "-u",
                    "-c",
                    script,
                ],
                cwd=str(PROJECT),
                env=env,
                capture_output=True,
                text=True,
                timeout=40,
                check=False,
            )
        except subprocess.TimeoutExpired:
            self.fail("player GUI test timed out")
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("PLAYER_SMOKE_OK", result.stdout, details)
        for line in result.stdout.splitlines():
            if line.startswith("FAIL:"):
                self.fail(details)
