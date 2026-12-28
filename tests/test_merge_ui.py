"""Xvfb GUI smoke test for merging selected clips."""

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
@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required to create test clips")
class MergeGuiTest(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="merge_gui_", dir=TESTS_TMP))
        clips_dir = self.root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        ok_a = make_test_clip(clips_dir / "Merge_A.mp4", seconds=0.7, size="160x90")
        ok_b = make_test_clip(clips_dir / "Merge_B.mp4", seconds=0.6, size="160x90")
        if not (ok_a and ok_b):
            shutil.rmtree(self.root, ignore_errors=True)
            self.skipTest("ffmpeg/libx264 not available")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_merge_selected_clips(self) -> None:
        script = r"""
import os, sys, time, traceback
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
from gi.repository import GLib
from clippiz import gallery, merge, paths

failed = []
app = gallery.ClippizApp()

def fail(msg):
    failed.append(msg)
    print("FAIL:", msg, flush=True)

def after_boot():
    try:
        win = app.window
        assert win is not None, "no gallery window"
        if len(win._all_clips) != 2:
            fail("expected 2 clips, got %d" % len(win._all_clips))
            app.quit()
            return False
        if win._merge_sel_btn.get_sensitive():
            fail("merge button should be disabled with no selection")
        for clip in win._all_clips:
            win._set_clip_selected(clip, True)
        if not win._merge_sel_btn.get_sensitive():
            fail("merge button should be enabled with two selected clips")
        win._merge_selected()
        if not win._merge_active:
            fail("merge did not start")
            app.quit()
            return False
        deadline = time.monotonic() + 40.0

        def poll():
            if win._merge_active:
                if time.monotonic() > deadline:
                    fail("merge timed out")
                    app.quit()
                    return False
                return True
            try:
                merged = sorted(paths.CLIPS_DIR.glob("*-merged.mp4"))
                if len(merged) != 1:
                    fail("expected 1 merged clip, got %r" % merged)
                else:
                    info = merge.probe_clip(merged[0])
                    if not (0.7 < info["duration"] < 1.9):
                        fail("unexpected merged duration: %r" % info)
                    if (info["width"], info["height"]) != (160, 90):
                        fail("unexpected merged dimensions: %r" % info)
                if len(win._all_clips) != 3:
                    fail("gallery did not refresh to 3 clips")
                if not failed:
                    print("MERGE_UI_OK", flush=True)
            except Exception:
                traceback.print_exc()
                failed.append("exception")
            app.quit()
            return False

        GLib.timeout_add(150, poll)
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
                timeout=60,
                check=False,
            )
        except subprocess.TimeoutExpired:
            self.fail("merge GUI test timed out")
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("MERGE_UI_OK", result.stdout, details)
        merged = list((self.root / "clips").glob("*-merged.mp4"))
        self.assertEqual(len(merged), 1)


if __name__ == "__main__":
    unittest.main()
