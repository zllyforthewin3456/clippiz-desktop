"""Tests for the built-in clip player (probe helpers + Xvfb GUI smoke test)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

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
        self.assertEqual(player.format_clock(0), "0:00")
        self.assertEqual(player.format_clock(65), "1:05")
        self.assertEqual(player.format_clock(3661), "1:01:01")

    def test_player_hotkey_config_validation(self) -> None:
        from clippiz import config

        defaults = config.normalize_config({})
        self.assertTrue(defaults["player_hotkeys_enabled"])
        for action, expected in config.PLAYER_HOTKEY_DEFAULTS.items():
            self.assertEqual(defaults[f"player_hotkey_{action}"], expected)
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
from clippiz import config, gallery

failed = {"v": False}
app = gallery.ClippizApp()
state = {}

def fail(msg):
    failed["v"] = True
    print("FAIL:", msg, flush=True)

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
        pw.close()
        GLib.timeout_add(350, finish)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def finish():
    try:
        pw = state["pw"]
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
                ["xvfb-run", "-a", sys.executable, "-u", "-c", script],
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
