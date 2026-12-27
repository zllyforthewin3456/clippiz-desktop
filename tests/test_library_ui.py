"""Xvfb GUI smoke test for clip categories and moving clips."""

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
class LibraryGuiTest(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="library_gui_", dir=TESTS_TMP))
        clips_dir = self.root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        if not make_test_clip(clips_dir / "Category_Test.mp4", size="640x360"):
            shutil.rmtree(self.root, ignore_errors=True)
            self.skipTest("ffmpeg/libx264 not available")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_categories_chips_move_and_dialogs(self) -> None:
        script = r"""
import os, sys, traceback
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
from gi.repository import GLib
from clippiz import categories, gallery, paths

failed = {"v": False}
app = gallery.ClippizApp()

def fail(msg):
    failed["v"] = True
    print("FAIL:", msg, flush=True)

def chip_labels(win):
    labels = []
    child = win._category_chips.get_first_child()
    while child is not None:
        labels.append(child.get_label())
        child = child.get_next_sibling()
    return labels

def after_boot():
    try:
        win = app.window
        assert win is not None, "no gallery window"
        labels = chip_labels(win)
        print("initial chips:", labels, flush=True)
        if not any(l.startswith("All clips") for l in labels):
            fail("missing All clips chip")
        if not any(l.startswith("Uncategorized") for l in labels):
            fail("missing Uncategorized chip")

        categories.create_category("Funny", paths.CLIPS_DIR)
        win._refresh_clips(force=True)
        labels = chip_labels(win)
        print("after create chips:", labels, flush=True)
        if not any(l.startswith("Funny") for l in labels):
            fail("created category chip not shown")
        if "Funny" not in win._categories:
            fail("created category not detected")

        clip = win._clips[0]
        if not win._move_clip_to(clip, "Funny"):
            fail("move clip to category failed")
        if not win._all_clips or win._all_clips[0].category != "Funny":
            fail("moved clip category not updated")
        moved_path = win._all_clips[0].path
        if moved_path.parent.name != "Funny":
            fail("moved clip not inside category folder")
        card = next(iter(win._cards_by_key.values()))
        if card.category_badge is None or card.category_badge.get_label() != "Funny":
            fail("category badge missing on card")

        win._select_category("Funny")
        if len(win._clips) != 1 or win._clips[0].category != "Funny":
            fail("Funny filter did not show clip")
        win._select_category("")
        if len(win._clips) != 0:
            fail("Uncategorized filter should be empty")
        if win._stack.get_visible_child_name() != "empty":
            fail("empty page not shown for empty category")
        win._select_category(gallery.ALL_CATEGORY)
        if len(win._clips) != 1:
            fail("All clips filter did not restore clip")

        clip2 = win._clips[0]
        win._prompt_move_clip(clip2)
        move_dialog = win._dialog_win
        if move_dialog is None or move_dialog.get_title() != "Move clip":
            fail("move dialog did not open")
        else:
            move_dialog.close()
        win._prompt_new_category()
        new_dialog = win._dialog_win
        if new_dialog is None or new_dialog.get_title() != "New category":
            fail("new category dialog did not open")
        else:
            new_dialog.close()

        if not win._move_clip_to(clip2, ""):
            fail("move clip back to Uncategorized failed")
        if win._all_clips[0].category != "":
            fail("clip should be uncategorized again")
        if win._all_clips[0].path.parent != paths.CLIPS_DIR:
            fail("clip should be back in clips root")

        # Rename/delete buttons only appear for a selected category.
        if win._rename_category_btn.get_visible() or win._delete_category_btn.get_visible():
            fail("rename/delete buttons should be hidden for All/Uncategorized")
        categories.create_category("Temp", paths.CLIPS_DIR)
        win._refresh_clips(force=True)
        clip3 = win._all_clips[0]
        win._move_clip_to(clip3, "Temp")
        win._select_category("Temp")
        if not (win._rename_category_btn.get_visible() and win._delete_category_btn.get_visible()):
            fail("rename/delete buttons should show for a category")

        ok, err = win._rename_category("Temp", "Renamed")
        if not ok:
            fail("rename category failed: %s" % err)
        if win._active_category != "Renamed":
            fail("active category not updated after rename: %r" % win._active_category)
        if not win._all_clips or win._all_clips[0].category != "Renamed":
            fail("clips not moved with renamed category")
        if (paths.CLIPS_DIR / "Temp").exists() or not (paths.CLIPS_DIR / "Renamed").is_dir():
            fail("category folder not renamed on disk")
        win._prompt_rename_category()
        rename_dialog = win._dialog_win
        if rename_dialog is None or rename_dialog.get_title() != "Rename category":
            fail("rename dialog did not open")
        else:
            rename_dialog.close()

        ok, err = win._delete_category("Renamed")
        if not ok:
            fail("delete category failed: %s" % err)
        if (paths.CLIPS_DIR / "Renamed").exists():
            fail("deleted category folder still exists")
        if win._active_category != gallery.ALL_CATEGORY:
            fail("active category should reset to All after delete")
        if not win._all_clips or win._all_clips[0].category != "":
            fail("clip should be moved to Uncategorized after category delete")
        if win._all_clips[0].path.parent != paths.CLIPS_DIR:
            fail("clip from deleted category should be in clips root")
        if win._rename_category_btn.get_visible() or win._delete_category_btn.get_visible():
            fail("rename/delete buttons should hide after delete")
        print("final chips:", chip_labels(win), flush=True)
        if not failed["v"]:
            print("LIBRARY_UI_OK", flush=True)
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
                timeout=40,
                check=False,
            )
        except subprocess.TimeoutExpired:
            self.fail("library GUI test timed out")
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("LIBRARY_UI_OK", result.stdout, details)
        self.assertTrue((self.root / "clips" / "Funny").is_dir())


if __name__ == "__main__":
    unittest.main()
