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
import os, sys, time, traceback
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
from gi.repository import Gdk, GLib, Gtk
from clippiz import categories, favorites, gallery, paths

failed = {"v": False}
menu_check = {"deadline": 0.0}
app = gallery.ClippizApp()

def fail(msg):
    failed["v"] = True
    print("FAIL:", msg, flush=True)

def chip_labels(win):
    labels = []
    child = win._category_chips.get_first_child()
    while child is not None:
        label = getattr(child, "_chip_label", None)
        labels.append(label.get_label() if label is not None else child.get_label())
        child = child.get_next_sibling()
    return labels

def find_chip(win, category):
    child = win._category_chips.get_first_child()
    while child is not None:
        if getattr(child, "_chip_category", None) == category:
            return child
        child = child.get_next_sibling()
    return None

def section_titles(win):
    return {
        category: header._section_title.get_label()
        for category, header in win._section_headers.items()
    }

long_game = "W" * categories.MAX_CATEGORY_NAME

def check_game_menu():
    win = app.window
    labels = {row.get_child().get_label(): row.get_child() for row in win._game_options}
    default = labels["Uncategorized"]
    long_label = labels[long_game]
    if win._game_filter_label.get_layout().is_ellipsized():
        fail("toolbar hides the Games label")
    elif not default.get_mapped() or not long_label.get_mapped():
        if time.monotonic() < menu_check["deadline"]:
            return True
        fail("game menu did not map")
    elif default.get_layout().is_ellipsized():
        fail("game menu hides the Uncategorized label")
    elif long_label.get_layout().get_line_count() < 2:
        if time.monotonic() < menu_check["deadline"]:
            return True
        fail("long game names should wrap in the open menu")
    win._game_popover.popdown()
    return after_boot()

def open_game_menu():
    win = app.window
    win.set_default_size(700, 500)
    categories.create_category(long_game, paths.CLIPS_DIR)
    win._refresh_clips(force=True)
    menu_check["deadline"] = time.monotonic() + 3.0
    win._game_filter.popup()
    GLib.timeout_add(100, check_game_menu)
    return False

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
        if section_titles(win).get("") != "Uncategorized":
            fail("initial clips should be in an Uncategorized section")
        if win._section_headers.get("") is None:
            fail("Uncategorized section header missing")

        categories.create_category("Funny", paths.CLIPS_DIR)
        win._refresh_clips(force=True)
        labels = chip_labels(win)
        print("after create chips:", labels, flush=True)
        if not any(l.startswith("Funny") for l in labels):
            fail("created category chip not shown")
        if "Funny" not in win._categories:
            fail("created category not detected")

        # Category color/icon style persists and appears on section header + badge.
        ok_style, err_style = win._save_category_style("Funny", "green", "game")
        if not ok_style:
            fail("category style failed: %s" % err_style)
        win._refresh_clips(force=True)
        if win._category_meta.get("Funny", {}).get("color") != "green":
            fail("category style not loaded into gallery")

        # The actions menu includes Share, which copies MP4 file URIs.
        first_card = next(iter(win._cards_by_key.values()))
        first_card.menu_button.emit("clicked")
        menu = win._context_popover
        assert menu is not None
        if not any(item.get_label().startswith("Share") for item in menu.get_child()):
            fail("share action missing from clip menu")
        menu.popdown()
        if not win._copy_mp4_to_clipboard(win._clips[0].path):
            fail("could not copy MP4 to clipboard")
        formats = Gdk.Display.get_default().get_clipboard().get_formats()
        if not formats.contain_mime_type("text/uri-list"):
            fail("clipboard is missing text/uri-list")
        if not formats.contain_mime_type("x-special/gnome-copied-files"):
            fail("clipboard is missing GNOME copied-files MIME data")
        if not win._copy_mp4_to_clipboard([win._clips[0].path, win._clips[0].path]):
            fail("could not copy multiple MP4 payloads to clipboard")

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
        elif not card.category_badge.has_css_class("cat-bg-green"):
            fail("category badge style class missing")
        funny_header = win._section_headers.get("Funny")
        if funny_header is None:
            fail("Funny category section header missing")
        else:
            if funny_header._section_title.get_label() != "Funny":
                fail("Funny section title wrong")
            if not funny_header._section_icon.has_css_class("cat-fg-green"):
                fail("category section icon style class missing")

        # The toolbar game filter selects the same category as the rail.
        option = next(
            row for row in win._game_options if row.get_child().get_label() == "Funny"
        )
        option.emit("clicked")
        if win._active_category != "Funny" or win._game_filter_label.get_label() != "Funny":
            fail("toolbar game filter did not select the category")
        # Style dialog opens for the selected category.
        win._prompt_style_category()
        style_dialog = win._dialog_win
        if style_dialog is None or style_dialog.get_title() != "Category style":
            fail("category style dialog did not open")
        else:
            style_dialog.close()
        win._select_category(gallery.ALL_CATEGORY)

        # Drag-and-drop payload and drop handler move the clip to a chip.
        categories.create_category("DropTarget", paths.CLIPS_DIR)
        win._refresh_clips(force=True)
        dropped_clip = win._all_clips[0]
        payload = win._clip_drag_payload(dropped_clip)
        try:
            import json
            parsed_payload = json.loads(payload)
        except Exception as exc:
            fail("invalid drag payload: %s" % exc)
            parsed_payload = {}
        if parsed_payload.get("paths") != [str(dropped_clip.path)]:
            fail("drag payload did not contain the clip path")
        if not win._handle_clip_drop("DropTarget", payload):
            fail("drop handler rejected a valid internal drop")
        if not win._all_clips or win._all_clips[0].category != "DropTarget":
            fail("dropped clip was not moved to the target category")
        if win._all_clips[0].path.parent.name != "DropTarget":
            fail("dropped clip not on disk in target folder")
        if win._handle_clip_drop("DropTarget", "not json"):
            fail("drop handler accepted malformed payload")
        if win._handle_clip_drop("../escape", payload):
            fail("drop handler accepted an unknown category")
        # Drop target controller is attached to each category section header.
        drop_header = win._section_headers.get("DropTarget")
        if drop_header is None:
            fail("DropTarget section header missing")
        else:
            controllers = drop_header.observe_controllers()
            found_drop = False
            n_controllers = controllers.get_n_items()
            for idx in range(n_controllers):
                if isinstance(controllers.get_item(idx), Gtk.DropTarget):
                    found_drop = True
                    break
            if not found_drop:
                fail("category section header is missing a drop target")
        if not win._move_clip_to(win._all_clips[0], "Funny"):
            fail("could not move clip back to Funny after drop test")
        funny_chip = find_chip(win, "Funny")
        if funny_chip is None:
            fail("Funny category chip missing")
        else:
            funny_chip.emit("clicked")
            if win._active_category != "Funny":
                fail("clicking Funny chip did not activate filter")
            if len(win._clips) != 1 or win._clips[0].category != "Funny":
                fail("Funny chip did not show only Funny clips")
            if set(win._section_headers) != {"Funny"}:
                fail("Funny filter should show only the Funny section")
            all_chip = find_chip(win, gallery.ALL_CATEGORY)
            if all_chip is None:
                fail("All clips chip missing")
            else:
                all_chip.emit("clicked")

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

        # Rename/delete/style buttons only appear for a selected category.
        if (
            win._rename_category_btn.get_visible()
            or win._delete_category_btn.get_visible()
            or win._style_category_btn.get_visible()
        ):
            fail("category action buttons should be hidden for All/Uncategorized")
        categories.create_category("Temp", paths.CLIPS_DIR)
        win._refresh_clips(force=True)
        clip3 = win._all_clips[0]
        win._move_clip_to(clip3, "Temp")
        win._select_category("Temp")
        if not (
            win._rename_category_btn.get_visible()
            and win._delete_category_btn.get_visible()
            and win._style_category_btn.get_visible()
        ):
            fail("rename/delete/style buttons should show for a category")
        ok_temp_style, err_temp_style = win._save_category_style(
            "Temp", "purple", "star"
        )
        if not ok_temp_style:
            fail("could not style Temp: %s" % err_temp_style)

        ok, err = win._rename_category("Temp", "Renamed")
        if not ok:
            fail("rename category failed: %s" % err)
        if win._active_category != "Renamed":
            fail("active category not updated after rename: %r" % win._active_category)
        if not win._all_clips or win._all_clips[0].category != "Renamed":
            fail("clips not moved with renamed category")
        if (paths.CLIPS_DIR / "Temp").exists() or not (paths.CLIPS_DIR / "Renamed").is_dir():
            fail("category folder not renamed on disk")
        renamed_meta = categories.load_category_meta()
        if renamed_meta.get("Renamed", {}).get("color") != "purple":
            fail("category style was not preserved on rename: %r" % renamed_meta)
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
        if "Renamed" in categories.load_category_meta():
            fail("category style was not removed on delete")
        if win._active_category != gallery.ALL_CATEGORY:
            fail("active category should reset to All after delete")
        if not win._all_clips or win._all_clips[0].category != "":
            fail("clip should be moved to Uncategorized after category delete")
        if win._all_clips[0].path.parent != paths.CLIPS_DIR:
            fail("clip from deleted category should be in clips root")
        if (
            win._rename_category_btn.get_visible()
            or win._delete_category_btn.get_visible()
            or win._style_category_btn.get_visible()
        ):
            fail("category action buttons should hide after delete")
        # Deleting a category whose clip collides with a root filename maps
        # the favorite to the renamed moved clip, not the unrelated root clip.
        categories.create_category("FavCat", paths.CLIPS_DIR)
        win._refresh_clips(force=True)
        source_clip = next(c for c in win._all_clips if c.name == "Category_Test.mp4")
        if not win._move_clip_to(source_clip, "FavCat"):
            fail("could not set up favorite remap category")
        win._select_category(gallery.ALL_CATEGORY)
        moved_fav = next((c for c in win._all_clips if c.category == "FavCat"), None)
        if moved_fav is None:
            fail("favorite remap clip missing in category")
        else:
            win._set_clip_favorite(moved_fav, True)
            root_collision = paths.CLIPS_DIR / "Category_Test.mp4"
            root_collision.write_bytes(b"existing-root-clip")
            ok, err = win._delete_category("FavCat")
            if not ok:
                fail("favorite remap category delete failed: %s" % err)
            expected_key = favorites.clip_key(paths.CLIPS_DIR / "Category_Test (2).mp4")
            if expected_key not in win._favorites:
                fail("favorite was not remapped to moved (2) clip: %r" % win._favorites)
            if favorites.clip_key(root_collision) in win._favorites:
                fail("favorite wrongly remapped to unrelated root clip")
        print("final chips:", chip_labels(win), flush=True)
        if not failed["v"]:
            print("LIBRARY_UI_OK", flush=True)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
    app.quit()
    return False

GLib.timeout_add(1900, open_game_menu)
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
