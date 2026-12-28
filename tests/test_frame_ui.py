"""Xvfb GUI smoke test for the player's save-frame button."""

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


@unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run is required for GUI smoke tests")
@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required to create a test clip")
class FrameGuiTest(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="frame_gui_", dir=TESTS_TMP))
        clips_dir = self.root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        if not make_test_clip(clips_dir / "Frame_Source.mp4", seconds=2.0, size="320x180"):
            shutil.rmtree(self.root, ignore_errors=True)
            self.skipTest("ffmpeg/libx264 not available")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_player_save_frame_button(self) -> None:
        script = r"""
import os, sys, time, traceback
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
from gi.repository import GLib
from clippiz import gallery, paths

failed = []
app = gallery.ClippizApp()

def fail(msg):
    failed.append(msg)
    print("FAIL:", msg, flush=True)

def after_boot():
    try:
        win = app.window
        assert win is not None, "no gallery window"
        if len(win._clips) != 1:
            fail("expected 1 clip")
            app.quit()
            return False
        win._play_clip(win._clips[0])
        pw = win._player_win
        if pw is None:
            fail("player did not open")
            app.quit()
            return False
        if pw._media_error:
            fail("player media error: %s" % pw._media_error)
        if getattr(pw, "_frame_save_btn", None) is None:
            fail("save-frame button missing")
        pw._frame_save_btn.emit("clicked")
        deadline = time.monotonic() + 15.0

        def poll():
            if pw._saving_frame:
                if time.monotonic() > deadline:
                    fail("frame save timed out")
                    app.quit()
                    return False
                return True
            try:
                frames = sorted(paths.CLIPS_DIR.glob("*-frame-*.jpg"))
                if len(frames) != 1:
                    fail("expected 1 frame image, got %r" % frames)
                else:
                    data = frames[0].read_bytes()
                    if not data.startswith(b"\xff\xd8") or len(data) < 100:
                        fail("saved frame is not a valid JPEG")
                if not failed:
                    print("FRAME_UI_OK", flush=True)
            except Exception:
                traceback.print_exc()
                failed.append("exception")
            pw.close()
            app.quit()
            return False

        GLib.timeout_add(100, poll)
    except Exception:
        traceback.print_exc()
        failed.append("exception")
        app.quit()
    return False

GLib.timeout_add(1900, after_boot)
app.run([sys.argv[0]])
sys.exit(1 if failed else 0)
"""
        env = {
            **os.environ,
            "CLIPPIZ_ROOT": str(self.root),
            "CLIPPIZ_NO_AUTOSTART": "1",
            "CLIPPIZ_NO_TRAY": "1",
            "CLIPPIZ_NO_SOUND": "1",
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
                timeout=45,
                check=False,
            )
        except subprocess.TimeoutExpired:
            self.fail("frame GUI test timed out")
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("FRAME_UI_OK", result.stdout, details)
        frames = list((self.root / "clips").glob("*-frame-*.jpg"))
        self.assertEqual(len(frames), 1)


if __name__ == "__main__":
    unittest.main()
