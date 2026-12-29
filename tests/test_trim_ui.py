"""Xvfb GUI smoke test for trimming clips."""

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
class TrimGuiTest(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="trim_gui_", dir=TESTS_TMP))
        clips_dir = self.root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        if not make_test_clip(clips_dir / "Trim_Source.mp4", size="320x180"):
            shutil.rmtree(self.root, ignore_errors=True)
            self.skipTest("ffmpeg/libx264 not available")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_trim_dialog_and_async_trim(self) -> None:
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
        if len(win._all_clips) != 1:
            fail("expected 1 clip before trim")
            app.quit()
            return False
        clip = win._all_clips[0]
        card = next(iter(win._cards_by_key.values()))
        card.menu_button.emit("clicked")
        menu = win._context_popover
        assert menu is not None
        trim_item = next(item for item in menu.get_child() if item.get_label() == "Trim clip…")
        trim_item.emit("clicked")
        dialog = win._dialog_win
        if dialog is None or dialog.get_title() != "Trim clip":
            fail("trim dialog did not open")
        else:
            dialog.close()

        ok_bad, err_bad = win._start_trim_clip(clip, 1.5, 1.2, 2.2)
        if ok_bad or not err_bad:
            fail("invalid trim range was accepted")

        ok, err = win._start_trim_clip(clip, 0.2, 1.2, 2.2)
        if not ok:
            fail("valid trim did not start: %s" % err)
            app.quit()
            return False
        deadline = time.monotonic() + 30.0

        def poll():
            if win._trimming_paths:
                if time.monotonic() > deadline:
                    fail("trim timed out")
                    app.quit()
                    return False
                return True
            try:
                win._refresh_clips(force=True)
                trimmed = sorted(paths.CLIPS_DIR.glob("*-trimmed.mp4"))
                if len(trimmed) != 1:
                    fail("expected 1 trimmed clip, got %r" % trimmed)
                elif len(win._all_clips) != 2:
                    fail("gallery did not refresh with trimmed clip")
                else:
                    duration = gallery.probe_duration(trimmed[0])
                    if duration is None or not (0.6 < duration < 1.6):
                        fail("unexpected trimmed duration: %r" % duration)
                if not (paths.CLIPS_DIR / "Trim_Source.mp4").is_file():
                    fail("original clip was removed")
                if not failed:
                    print("TRIM_UI_OK", flush=True)
            except Exception:
                traceback.print_exc()
                failed.append("exception")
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
            self.fail("trim GUI test timed out")
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("TRIM_UI_OK", result.stdout, details)
        self.assertTrue((self.root / "clips" / "Trim_Source-trimmed.mp4").is_file())


if __name__ == "__main__":
    unittest.main()
