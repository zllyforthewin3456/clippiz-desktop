"""Xvfb GUI smoke test for folder-based app theme personalization."""

from __future__ import annotations

import json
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
class ThemeGuiTest(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="theme_gui_", dir=TESTS_TMP))
        (self.root / "clips").mkdir(parents=True)
        if not make_test_clip(self.root / "clips" / "Clip.mp4", seconds=0.8, size="320x180"):
            shutil.rmtree(self.root, ignore_errors=True)
            self.skipTest("ffmpeg/libx264 not available")
        theme_dir = self.root / "theme"
        theme_dir.mkdir()
        (theme_dir / "icon.svg").write_text(
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
            '<rect width="64" height="64" fill="#ff6b35"/></svg>',
            encoding="utf-8",
        )
        (theme_dir / "theme.json").write_text(
            json.dumps(
                {
                    "name": "Sunset",
                    "app_name": "My Clippiz",
                    "accent": "#d97706",
                    "icon": "icon.svg",
                }
            ),
            encoding="utf-8",
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_theme_folder_applies_and_reloads_live(self) -> None:
        script = r"""
import json, os, sys, traceback
from pathlib import Path
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
from gi.repository import GLib
from clippiz import gallery, paths, theme

failed = []
app = gallery.ClippizApp()

def fail(msg):
    failed.append(msg)
    print("FAIL:", msg, flush=True)

def after_boot():
    try:
        win = app.window
        assert win is not None, "no gallery window"
        palette = theme.active_theme()
        if palette["accent"] != "#d97706":
            fail("custom accent not loaded: %r" % palette)
        if palette["app_name"] != "My Clippiz":
            fail("custom app name not loaded")
        if Path(palette["icon_path"]).name != "icon.svg":
            fail("custom icon not loaded: %r" % palette["icon_path"])
        if win.get_title() != "My Clippiz":
            fail("window title not branded: %r" % win.get_title())
        if win._header_title_label.get_label() != "My Clippiz":
            fail("header title not branded")
        # Open settings, verify Theme row, then modify theme.json and reload live.
        win._open_settings()
        sw = win._settings_win
        if sw is None:
            fail("settings did not open")
        else:
            if "Sunset" not in (sw._theme_row.get_subtitle() or ""):
                fail("theme row does not show active theme name")
            theme_file = paths.THEME_DIR / "theme.json"
            data = json.loads(theme_file.read_text(encoding="utf-8"))
            data["name"] = "Forest"
            data["app_name"] = "Green Clips"
            data["accent"] = "#16a34a"
            theme_file.write_text(json.dumps(data), encoding="utf-8")
            sw._reload_theme()
            if theme.active_theme()["accent"] != "#16a34a":
                fail("reload did not pick up new accent")
            if "Forest" not in (sw._theme_row.get_subtitle() or ""):
                fail("theme row subtitle not refreshed")
            if win._header_title_label.get_label() != "Green Clips":
                fail("gallery header not refreshed after reload")
            # Now modify the theme file again and rely on the file monitor.
            data["name"] = "Midnight"
            data["app_name"] = "Night Clips"
            data["accent"] = "#7c3aed"
            theme_file.write_text(json.dumps(data), encoding="utf-8")
            GLib.timeout_add(800, check_auto_reload, win, sw)
            return False
        if not failed:
            print("THEME_UI_OK", flush=True)
    except Exception:
        traceback.print_exc()
        failed.append("exception")
    app.quit()
    return False

def check_auto_reload(win, sw):
    try:
        if theme.active_theme()["accent"] != "#7c3aed":
            fail("theme monitor did not reload accent automatically")
        if win.get_title() != "Night Clips":
            fail("gallery title did not update from theme monitor: %r" % win.get_title())
        if "Midnight" not in (sw._theme_row.get_subtitle() or ""):
            fail("settings theme row did not update from theme monitor")
        sw.close()
        if not failed:
            print("THEME_UI_OK", flush=True)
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
            self.fail("theme GUI test timed out")
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("THEME_UI_OK", result.stdout, details)


if __name__ == "__main__":
    unittest.main()
