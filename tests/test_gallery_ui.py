"""Clip scanning/thumbnail tests and an Xvfb GUI smoke test.

The GUI smoke test launches the real application under ``xvfb-run`` with an
isolated CLIPPIZ_ROOT, autostart disabled and a unique application id,
opens Settings, applies changes, and verifies config + niri binds + thumbnail
generation.  It is skipped if xvfb-run or ffmpeg is unavailable.
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

from clippiz import config, paths  # noqa: E402
from clippiz import gallery  # noqa: E402

TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from fake_engine import install_fake_gsr  # noqa: E402
from temp_roots import make_test_root  # noqa: E402


def make_test_clip(path: Path, seconds: float = 2.2, size: str = "320x180") -> bool:
    ffmpeg = shutil.which("ffmpeg")
    if not ffmpeg:
        return False
    cmd = [
        ffmpeg,
        "-hide_banner",
        "-loglevel",
        "error",
        "-y",
        "-f",
        "lavfi",
        "-i",
        f"testsrc=duration={seconds}:size={size}:rate=30",
        "-f",
        "lavfi",
        "-i",
        f"sine=frequency=440:duration={seconds}",
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-shortest",
        str(path),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
    return result.returncode == 0 and path.exists() and path.stat().st_size > 0


class GalleryNonGuiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_test_root("gallery_unit_")
        self._old_root = os.environ.get("CLIPPIZ_ROOT")
        self._old_xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["CLIPPIZ_ROOT"] = str(self.root)
        os.environ["XDG_CONFIG_HOME"] = str(self.root / "xdg-config")
        importlib.reload(paths)
        paths.ensure_dirs()

    def tearDown(self) -> None:
        if self._old_root is None:
            os.environ.pop("CLIPPIZ_ROOT", None)
        else:
            os.environ["CLIPPIZ_ROOT"] = self._old_root
        if self._old_xdg is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self._old_xdg
        importlib.reload(paths)
        shutil.rmtree(self.root, ignore_errors=True)

    def test_format_helpers(self) -> None:
        self.assertEqual(gallery.format_duration(0), "0:00")
        self.assertEqual(gallery.format_duration(47), "0:47")
        self.assertEqual(gallery.format_duration(61.6), "1:02")
        self.assertEqual(gallery.format_duration(3661), "1:01:01")
        self.assertEqual(gallery.format_duration(None), "")
        self.assertEqual(gallery.format_size(512), "512 B")
        self.assertEqual(gallery.format_size(1536), "1.5 KB")
        self.assertEqual(gallery.format_size(5 * 1024 * 1024), "5.0 MB")
        self.assertEqual(gallery.format_uptime(42), "0:42")

    def test_scan_clips_filters_sorts_and_ignores_empty(self) -> None:
        clips_dir = paths.CLIPS_DIR
        (clips_dir / "old.mp4").write_bytes(b"a" * 10)
        (clips_dir / "zero.mp4").write_bytes(b"")
        (clips_dir / "note.txt").write_text("nope", encoding="utf-8")
        (clips_dir / "subdir.mp4").mkdir()
        # Make old.mp4 explicitly older and new.MP4 newer.
        os.utime(clips_dir / "old.mp4", (1_700_000_000, 1_700_000_000))
        (clips_dir / "old.mkv").write_bytes(b"m" * 12)
        os.utime(clips_dir / "old.mkv", (1_700_000_100, 1_700_000_100))
        (clips_dir / "new.MP4").write_bytes(b"n" * 20)
        os.utime(clips_dir / "new.MP4", (1_700_000_200, 1_700_000_200))

        clips = gallery.scan_clips()
        self.assertEqual([c.name for c in clips], ["new.MP4", "old.mkv", "old.mp4"])
        self.assertEqual(clips[0].size, 20)

    def test_scan_skips_symlinks_and_delete_refuses_them(self) -> None:
        clips_dir = paths.CLIPS_DIR
        real = clips_dir / "real.mp4"
        real.write_bytes(b"real")
        alias = clips_dir / "alias.mp4"
        alias.symlink_to(real)
        valid_dir = clips_dir / "Valid"
        valid_dir.mkdir()
        valid = valid_dir / "clip.mp4"
        valid.write_bytes(b"valid")
        outside_dir = self.root / "outside-clips"
        outside_dir.mkdir()
        outside = outside_dir / "secret.mp4"
        outside.write_bytes(b"secret")
        linked_category = clips_dir / "Linked"
        linked_category.symlink_to(outside_dir, target_is_directory=True)

        clips = gallery.scan_clips()
        self.assertEqual(sorted(c.name for c in clips), ["clip.mp4", "real.mp4"])
        with self.assertRaises(ValueError):
            gallery.delete_clip_file(alias)
        with self.assertRaises(ValueError):
            gallery.delete_clip_file(outside)
        with self.assertRaises(ValueError):
            gallery.delete_clip_file(linked_category / "secret.mp4")
        self.assertTrue(real.exists())
        self.assertTrue(alias.is_symlink())
        self.assertTrue(outside.exists())
        gallery.delete_clip_file(valid)
        gallery.delete_clip_file(real)
        self.assertFalse(valid.exists())
        self.assertFalse(real.exists())
        self.assertTrue(alias.is_symlink())
        self.assertTrue(outside.exists())

    def test_filter_sort_clips(self) -> None:
        clips_dir = paths.CLIPS_DIR
        now = 1_700_000_000
        for name, size, mtime, in_category in (
            ("Beta.MP4", 30, now + 10, False),
            ("alpha.mkv", 10, now + 20, False),
            ("Gamma.mov", 20, now + 30, True),
        ):
            folder = clips_dir / "Funny" if in_category else clips_dir
            folder.mkdir(parents=True, exist_ok=True)
            path = folder / name
            path.write_bytes(b"x" * size)
            os.utime(path, (mtime, mtime))
        clips = gallery.scan_clips()

        def names(items):
            return [clip.name for clip in items]

        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "", "newest")),
            ["Gamma.mov", "alpha.mkv", "Beta.MP4"],
        )
        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "", "oldest")),
            ["Beta.MP4", "alpha.mkv", "Gamma.mov"],
        )
        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "", "name_asc")),
            ["alpha.mkv", "Beta.MP4", "Gamma.mov"],
        )
        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "", "name_desc")),
            ["Gamma.mov", "Beta.MP4", "alpha.mkv"],
        )
        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "", "largest")),
            ["Beta.MP4", "Gamma.mov", "alpha.mkv"],
        )
        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "", "smallest")),
            ["alpha.mkv", "Gamma.mov", "Beta.MP4"],
        )
        # Search matches clip name or category name, case-insensitively.
        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "ALPHA", "newest")),
            ["alpha.mkv"],
        )
        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "funny", "newest")),
            ["Gamma.mov"],
        )
        self.assertEqual(gallery.filter_sort_clips(clips, "missing", "newest"), [])
        durations = {
            clips[0].cache_key(): 12.5,
            clips[1].cache_key(): 45.0,
            clips[2].cache_key(): 3.0,
        }
        # clips order: Gamma (0), alpha (1), Beta (2) by mtime desc; durations 12.5/45/3.
        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "", "longest", durations)),
            ["alpha.mkv", "Gamma.mov", "Beta.MP4"],
        )
        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "", "shortest", durations)),
            ["Beta.MP4", "Gamma.mov", "alpha.mkv"],
        )
        partial = {clips[0].cache_key(): 4.0}
        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "", "shortest", partial)),
            ["Gamma.mov", "alpha.mkv", "Beta.MP4"],
        )
        self.assertEqual(
            names(gallery.filter_sort_clips(clips, "", "longest", partial)),
            ["Gamma.mov", "alpha.mkv", "Beta.MP4"],
        )

    def test_paths_from_uri_list(self) -> None:
        payload = (
            "# comment\r\n"
            "file:///tmp/my%20clip.mp4\r\n"
            "file://localhost/tmp/second.mkv\r\n"
            "https://example.com/ignore.mp4\r\n"
            "file:///tmp/my%20clip.mp4\r\n"
        )
        self.assertEqual(
            gallery.paths_from_uri_list(payload),
            [Path("/tmp/my clip.mp4"), Path("/tmp/second.mkv")],
        )
        self.assertEqual(gallery.paths_from_uri_list("not a uri"), [])
        self.assertEqual(gallery.paths_from_uri_list("file:///tmp/a\x00b.mp4"), [])

    def test_format_clip_paths_for_clipboard(self) -> None:
        self.assertEqual(
            gallery.format_clip_paths(["/clips/a.mp4", " /clips/b.mp4 ", "/clips/a.mp4", ""]),
            "/clips/a.mp4\n/clips/b.mp4",
        )
        self.assertEqual(gallery.format_clip_paths([]), "")

    def test_recent_clip_filter(self) -> None:
        clips_dir = paths.CLIPS_DIR
        now = 1_800_000_000.0
        for name, age_days in (("fresh.mp4", 1), ("week.mp4", 6.9), ("old.mp4", 8)):
            p = clips_dir / name
            p.write_bytes(b"x")
            stamp = now - age_days * 86400
            os.utime(p, (stamp, stamp))
        clips = gallery.scan_clips()
        recent = gallery.filter_recent_clips(clips, days=7, now=now)
        self.assertEqual(
            [clip.name for clip in recent],
            ["fresh.mp4", "week.mp4"],
        )
        self.assertEqual(gallery.filter_recent_clips(clips, days=0, now=now), [])

    def test_duration_cache_roundtrip_and_safety(self) -> None:
        key = (str(paths.CLIPS_DIR / "clip.mp4"), 1_700_000_000_000_000_000, 1234)
        cache = {key: 12.345, (str(paths.CLIPS_DIR / "bad.mp4"), 0, 1): 1.0}
        self.assertTrue(gallery.save_duration_cache(cache))
        path = paths.CACHE_DIR / gallery.DURATION_CACHE_NAME
        self.assertTrue(path.is_file())
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(gallery.load_duration_cache(), {key: 12.345})
        path.write_text("{broken", encoding="utf-8")
        self.assertEqual(gallery.load_duration_cache(), {})

    def test_thumbnail_cache_name_matches_clip_key(self) -> None:
        from clippiz import clip_meta
        clip = paths.CLIPS_DIR / "one.mp4"
        clip.write_bytes(b"x" * 10)
        item = gallery.scan_clips()[0]
        name = clip_meta.thumbnail_cache_name(item.path, item.mtime_ns, item.size)
        self.assertEqual(gallery.thumbnail_cache_path(item).name, name)
        self.assertTrue(name.endswith(".jpg"))
        self.assertEqual(len(name), 24)

    def test_prune_thumbnail_cache_removes_only_orphans(self) -> None:
        clip = paths.CLIPS_DIR / "one.mp4"
        clip.write_bytes(b"x" * 10)
        clips = gallery.scan_clips()
        self.assertEqual(len(clips), 1)
        thumb_dir = self.root / "thumbs-gc"
        thumb_dir.mkdir()
        valid = gallery.thumbnail_cache_path(clips[0])
        valid_path = thumb_dir / valid.name
        valid_path.write_bytes(b"valid")
        orphan = thumb_dir / "orphan.jpg"
        orphan.write_bytes(b"orphan")
        hidden_tmp = thumb_dir / ".partial.jpg"
        hidden_tmp.write_bytes(b"partial")
        other = thumb_dir / "note.txt"
        other.write_text("keep", encoding="utf-8")
        outside = self.root / "outside.jpg"
        outside.write_bytes(b"outside")
        link = thumb_dir / "link.jpg"
        link.symlink_to(outside)
        removed = gallery.prune_thumbnail_cache(clips, thumb_dir)
        self.assertEqual(removed, [orphan])
        self.assertFalse(orphan.exists())
        self.assertTrue(valid_path.exists())
        self.assertTrue(hidden_tmp.exists())
        self.assertTrue(other.exists())
        self.assertTrue(link.is_symlink())
        self.assertTrue(outside.exists())

    def test_probe_duration_and_thumbnail(self) -> None:
        if not make_test_clip(paths.CLIPS_DIR / "sample.mp4"):
            self.skipTest("ffmpeg/libx264 not available")
        clips = gallery.scan_clips()
        self.assertEqual(len(clips), 1)
        clip = clips[0]
        duration = gallery.probe_duration(clip.path)
        self.assertIsNotNone(duration)
        self.assertGreater(duration, 1.5)
        self.assertLess(duration, 4.0)

        dest = gallery.thumbnail_cache_path(clip)
        self.assertTrue(dest.is_relative_to(paths.THUMB_DIR))
        thumb = gallery.generate_thumbnail(clip.path, dest, duration)
        self.assertEqual(thumb, dest)
        self.assertTrue(dest.exists())
        self.assertEqual(dest.stat().st_mode & 0o777, 0o600)
        data = dest.read_bytes()
        self.assertGreater(len(data), 500)
        self.assertTrue(data[:2] == b"\xff\xd8", "thumbnail should be a JPEG")

        # A broken file must fail gracefully (None), not raise.
        broken = paths.CLIPS_DIR / "broken.mp4"
        broken.write_bytes(b"not really a video")
        self.assertIsNone(gallery.probe_duration(broken))
        self.assertIsNone(
            gallery.generate_thumbnail(broken, paths.THUMB_DIR / "broken.jpg", None)
        )


@unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run is required for GUI smoke tests")
@unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required to create a test clip")
class GalleryGuiSmokeTest(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_test_root("gallery_gui_")
        clips_dir = self.root / "clips"
        clips_dir.mkdir(parents=True, exist_ok=True)
        if not make_test_clip(clips_dir / "Smoke_Test.mp4", size="960x540"):
            shutil.rmtree(self.root, ignore_errors=True)
            self.skipTest("ffmpeg/libx264 not available")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_gui_opens_renders_clip_and_applies_settings(self) -> None:
        script = r"""
import os, sys, traceback
from pathlib import Path
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
from gi.repository import GLib
from clippiz import gallery, config, paths

failed = {"v": False}
app = gallery.ClippizApp()
state = {}

def fail(msg):
    failed["v"] = True
    print("FAIL:", msg, flush=True)

def after_boot():
    try:
        win = app.window
        assert win is not None, "no window after activate"
        print("clips=%d cards=%d" % (len(win._clips), len(win._cards_by_key)), flush=True)
        if len(win._clips) != 1:
            fail("expected 1 clip, got %d" % len(win._clips))
        if len(win._cards_by_key) != 1:
            fail("expected 1 card, got %d" % len(win._cards_by_key))
        assert win._library_title.get_label() == "Your clips"
        assert win._clip_count_label.get_label() == "1 clip"
        if win._stat_buffer_val.get_label() == "—":
            fail("replay buffer stat card did not update")
        if win._hotkey_hint.get_label() != config.DEFAULTS["hotkey"]:
            fail("recorder rail did not show the save shortcut")
        if win._stat_library_val.get_label() != "1 clip":
            fail("library stat card count wrong: " + win._stat_library_val.get_label())
        if not win._folder_btn.get_visible():
            fail("header clips folder button missing")
        if "latest" not in (win._stat_clip_box.get_tooltip_text() or "").lower():
            fail("latest capture stat card is not marked clickable")
        first_card = next(iter(win._cards_by_key.values()))
        win._refresh_clips(force=True)
        if next(iter(win._cards_by_key.values())) is not first_card:
            fail("gallery refresh did not reuse existing clip cards")
        first_card = next(iter(win._cards_by_key.values()))
        print("card_width=", first_card.card.get_width(), flush=True)
        if first_card.card.get_width() > 340:
            fail("large source thumbnails should fit the compact grid card")
        assert first_card.picture is not None
        assert first_card.badge.get_label() == "0:02 · 30 fps"
        win._view_mode.set_selected(1)
        assert tuple(first_card.thumb_overlay.get_size_request()) == (176, 99)
        win._view_mode.set_selected(0)
        assert win._rail.get_next_sibling() is win._stack.get_parent()
        menu_button = first_card.menu_button
        assert menu_button.get_parent().has_css_class("clip-body")
        assert menu_button.grab_focus(), "card actions should be keyboard focusable"
        assert menu_button.has_focus()
        assert win._context_popover is None, "focus alone should not open the menu"
        menu_button.emit("clicked")
        popover = win._context_popover
        assert popover is not None and popover.get_parent() is menu_button
        assert popover.get_child().get_orientation().value_nick == "vertical"
        assert {"Trim clip…", "Rename…", "Delete…", "Open in folder"} <= {
            item.get_label() for item in popover.get_child()
        }
        popover.popdown()
        # Search filters the grid and shows an empty state; clearing restores it.
        win._search_entry.set_text("no-such-clip")
        win._on_search_changed(win._search_entry)
        if len(win._clips) != 0 or win._stack.get_visible_child_name() != "empty":
            fail("search did not filter the clip grid")
        if win._clip_count_label.get_label() != "0 of 1 clip":
            fail("unexpected filtered count: " + win._clip_count_label.get_label())
        win._search_entry.set_text("smoke")
        win._on_search_changed(win._search_entry)
        if len(win._clips) != 1:
            fail("search did not match the clip by name")
        win._search_entry.set_text("")
        win._on_search_changed(win._search_entry)
        if len(win._clips) != 1:
            fail("clearing search did not restore clips")
        win._search_entry.set_text("temporary")
        win._on_search_changed(win._search_entry)
        win._handle_escape()
        if win._search_entry.get_text() or len(win._clips) != 1:
            fail("Escape did not clear the search")
        # Select-all shortcut action selects visible clips; clear action resets.
        if win.lookup_action("select-all") is None:
            fail("select-all action missing")
        if win.lookup_action("toggle-favorite") is None:
            fail("toggle-favorite action missing")
        if win.lookup_action("copy-paths") is None or win.lookup_action("open-folder") is None:
            fail("copy-paths/open-folder actions missing")
        win._select_all_visible()
        if len(win._selected_paths) != 1 or not win._selection_bar.get_reveal_child():
            fail("select-all-visible did not select clips")
        win._handle_escape()
        if win._selected_paths or win._selection_bar.get_visible():
            fail("clear-selection action did not clear clips")
        # Multi-select toggle, batch favorite, and clear.
        first_card = next(iter(win._cards_by_key.values()))
        first_card.select_check.set_active(True)
        if len(win._selected_paths) != 1:
            fail("clip selection did not register")
        if not win._selection_bar.get_reveal_child():
            fail("selection action bar should be visible")
        win._toggle_selected_favorites()
        if not win._is_favorite(win._clips[0]):
            fail("batch favorite did not favorite the selected clip")
        if "Unfavorite" not in win._fav_sel_btn.get_label():
            fail("batch favorite button did not switch to Unfavorite")
        win._toggle_selected_favorites()
        if win._is_favorite(win._clips[0]):
            fail("batch unfavorite did not remove the star")
        if next(iter(win._cards_by_key.values())) is not first_card:
            fail("favorite toggle should not rebuild the whole card grid")
        if first_card.star_btn.get_label() != "☆":
            fail("in-place favorite update did not reset star label")
        win._copy_selected_paths()
        win._clear_selection()
        if win._selected_paths or first_card.select_check.get_active():
            fail("clearing selection failed")
        if win._selection_bar.get_reveal_child():
            fail("selection action bar should hide after clearing")
        print("status_label=", win._status_label.get_label(), flush=True)
        # Quick wins: favorites, rename, context menu, and persisted view state.
        first_card = next(iter(win._cards_by_key.values()))
        first_card.star_btn.set_active(True)
        if not win._favorites or not (paths.CONFIG_DIR / "favorites.json").is_file():
            fail("favorite toggle did not persist")
        win._select_category("__favorites__")
        if len(win._clips) != 1 or win._active_category != "__favorites__":
            fail("Favorites filter did not show the starred clip")
        win._select_category("__all__")
        ok_rename, err_rename = win._rename_clip(win._all_clips[0], "Renamed_Smoke.mp4")
        if not ok_rename:
            fail("clip rename failed: %s" % err_rename)
        if not (paths.CLIPS_DIR / "Renamed_Smoke.mp4").exists():
            fail("renamed clip file missing")
        if not win._is_favorite(win._all_clips[0]):
            fail("favorite marker was lost on rename")
        card = next(iter(win._cards_by_key.values()))
        win._show_clip_context_menu(win._all_clips[0], card.card)
        if win._context_popover is None:
            fail("clip context menu did not open")
        else:
            win._context_popover.popdown()
        win._sort_dropdown.set_selected(2)  # Name A-Z
        win._search_entry.set_text("renamed")
        win._on_search_changed(win._search_entry)
        if win._sort_mode != "name_asc" or win._search_text != "renamed":
            fail("gallery view state did not update")
        win._save_gallery_state()
        # NO_AUTOSTART must also block the Save Clip button from spawning a daemon.
        win._on_save()
        win._open_settings()
        sw = win._settings_win
        assert sw is not None, "settings window did not open"
        if sw._view_stack.get_pages().get_n_items() != 9:
            fail("settings should have 9 top tabs")
        if sw._view_stack.get_visible_child_name() != "capture":
            fail("settings should open on the Capture tab")
        first_page = sw._view_stack.get_pages().get_item(0)
        if first_page.get_icon_name() != "media-record-symbolic":
            fail("settings tabs should use the dark blue dot symbol")
        if not sw._view_switcher.has_css_class("clippiz-settings-tabs"):
            fail("settings tab switcher style class missing")
        if sw._hotkey_record_btn is None or sw._enable_hotkey_btn is None:
            fail("hotkey record/auto-enable controls missing")
        if sw._storage_cleanup_row is None:
            fail("storage cleanup row missing")
        if sw._clear_positions_row is None:
            fail("clear player positions row missing")
        sw._clear_player_positions()
        if sw._trash_row is None or "Trash" not in (sw._trash_row.get_subtitle() or ""):
            fail("settings trash row missing")
        if sw._logs_row is None or "logs" not in (sw._logs_row.get_subtitle() or ""):
            fail("settings logs row missing")
        if sw._config_row is None or "config" not in (sw._config_row.get_subtitle() or ""):
            fail("settings config row missing")
        if sw._diagnostics_row is None or "Version" not in (sw._diagnostics_row.get_subtitle() or ""):
            fail("settings diagnostics row missing")
        if "Clippiz" not in sw._diagnostics_text():
            fail("diagnostics text missing app name")
        sw._copy_diagnostics()
        sw._restore_trash_all()
        conflict_cfg = Path(os.environ["XDG_CONFIG_HOME"]) / "niri" / "config.kdl"
        conflict_cfg.parent.mkdir(parents=True, exist_ok=True)
        conflict_cfg.write_text(
            "binds {\n    Mod+Shift+S { spawn \"other\"; }\n}\n",
            encoding="utf-8",
        )
        sw._hotkey_row.set_text("Mod+Shift+S")
        if "already bound" not in (sw._hotkey_status_label.get_label() or ""):
            fail("live hotkey conflict warning missing")
        conflict_cfg.unlink()
        if "clip" not in (sw._library_usage_row.get_subtitle() or ""):
            fail("library usage row did not populate")
        upgrades_dir = paths.ROOT / "upgrades"
        upgrades_dir.mkdir(parents=True, exist_ok=True)
        (upgrades_dir / "README.md").write_text("# Test Upgrades\n- demo change\n", encoding="utf-8")
        sw._open_upgrades_dialog()
        if sw._upgrades_dialog is None:
            fail("upgrades dialog did not open")
        else:
            sw._upgrades_dialog.close()
        sw._open_hotkey_recorder()
        if sw._hotkey_dialog is None:
            fail("hotkey recorder dialog did not open")
        else:
            sw._hotkey_dialog.close()
        sw._view_stack.set_visible_child_name("apps")
        if sw._view_stack.get_visible_child_name() != "apps":
            fail("could not switch to the Apps tab")
        sw._open_profile_dialog()
        if sw._profile_dialog is None:
            fail("app profile dialog did not open")
        else:
            sw._profile_dialog.close()
        sw._view_stack.set_visible_child_name("storage")
        if sw._view_stack.get_visible_child_name() != "storage":
            fail("could not switch to the Storage tab")
        state["sw"] = sw
        # Invalid hotkey must be rejected by validation.
        sw._hotkey_row.set_text("Mod+Shift")
        try:
            sw._collect()
            fail("invalid hotkey accepted")
        except ValueError:
            print("invalid hotkey rejected", flush=True)
        # Valid edits across sections.
        sw._hotkey_row.set_text("Ctrl+Alt+F10")
        sw._encoder_row.set_selected(1)  # GPU HEVC
        sw._rate_row.set_selected(0)     # auto quality
        sw._buffer_row.set_value(45)
        sw._fps_row.set_value(30)
        sw._audio_mic_row.set_active(True)
        sw._retention_row.set_value(30)
        sw._max_clips_row.set_value(500)
        sw._free_space_row.set_value(2)
        sw._autostart_row.set_active(True)
        sw._auto_categorize_row.set_active(True)
        sw._name_template_row.set_text("{app} {date}")
        sw._profiles_enabled_row.set_active(True)
        sw._profiles.append(
            config.normalize_app_profile(
                {
                    "name": "Game",
                    "match_app_id": "game*",
                    "category": "Gameplay",
                    "fps": 30,
                }
            )
        )
        sw._rebuild_profile_rows()
        sw._duplicate_profile(0)
        if len(sw._profiles) != 2 or sw._profiles[1].get("name") != "Game copy":
            fail("duplicate profile did not create a named copy")
        if sw._profiles[1].get("match_app_id") != "game*" or sw._profiles[1].get("fps") != 30:
            fail("duplicate profile did not copy settings")
        sw._duplicate_profile(0)
        if sw._profiles[1].get("name") != "Game copy 2":
            fail("duplicate profile naming collision was not handled")
        sw._delete_profile(1)
        sw._delete_profile(1)
        if len(sw._profiles) != 1:
            fail("cleanup of duplicated profiles failed")
        custom_sound = paths.ROOT / "custom_sound.mp3"
        custom_sound.write_bytes(b"ID3 fake mp3 sample")
        if not sw._set_custom_sound_path(str(custom_sound)):
            fail("custom sound path was rejected")
        sw._player_hotkeys_switch.set_active(True)
        sw._player_hotkey_rows["skip_forward"].set_selected(
            sw._player_hotkey_choices.index("X")
        )
        sw._player_hotkey_rows["mute"].set_selected(
            sw._player_hotkey_choices.index("None")
        )
        sw._apply()
    except Exception:
        traceback.print_exc()
        failed["v"] = True
        app.quit()
    return False

def check_done():
    try:
        cfg = config.load_config()
        assert cfg["hotkey"] == "Ctrl+Alt+F10", cfg["hotkey"]
        assert cfg["encoder"] == "gpu" and cfg["codec"] == "hevc", (cfg["encoder"], cfg["codec"])
        assert cfg["rate_mode"] == "auto", cfg["rate_mode"]
        assert cfg["buffer_seconds"] == 45, cfg["buffer_seconds"]
        assert cfg["fps"] == 30, cfg["fps"]
        assert cfg["audio_mic"] is True
        assert cfg["save_sound"] == "custom", cfg["save_sound"]
        assert cfg["save_sound_file"] == str((paths.ROOT / "custom_sound.mp3").resolve()), cfg["save_sound_file"]
        assert cfg["player_hotkeys_enabled"] is True
        assert cfg["player_hotkey_skip_forward"] == "X", cfg["player_hotkey_skip_forward"]
        assert cfg["player_hotkey_mute"] == "None", cfg["player_hotkey_mute"]
        assert cfg["player_hotkey_play_pause"] == "Space"
        assert cfg["retention_days"] == 30, cfg["retention_days"]
        assert cfg["max_clips"] == 500, cfg["max_clips"]
        assert cfg["min_free_space_gb"] == 2, cfg["min_free_space_gb"]
        assert cfg["auto_categorize"] is True, cfg["auto_categorize"]
        assert cfg["clip_name_template"] == "{app} {date}", cfg["clip_name_template"]
        assert cfg["app_profiles_enabled"] is True
        assert len(cfg["app_profiles"]) == 1, cfg["app_profiles"]
        assert cfg["app_profiles"][0]["name"] == "Game", cfg["app_profiles"][0]
        assert cfg["app_profiles"][0]["fps"] == 30, cfg["app_profiles"][0]
        binds = paths.NIRI_BINDS_FILE.read_text(encoding="utf-8")
        assert "Ctrl+Alt+F10 {" in binds, binds
        assert str(paths.ENTRYPOINT) in binds, binds
        win = app.window
        assert win._settings_win is None, "settings window should close after apply"
        # F5: Save Clip under CLIPPIZ_NO_AUTOSTART did not start a daemon.
        assert not (paths.RUN_DIR / "daemon.sock").exists(), "daemon socket was created"
        assert win._status is None, "status should still be offline"
        assert not win._saving, "save should have failed fast"
        # Config-dependent UI refreshed.
        assert "Ctrl+Alt+F10" in win._save_btn.get_tooltip_text(), win._save_btn.get_tooltip_text()
        thumbs = list(paths.THUMB_DIR.glob("*.jpg"))
        assert thumbs, "no thumbnail generated"
        print("thumbnails=%d" % len(thumbs), flush=True)
        if failed["v"]:
            app.quit()
            return False
        print("GUI_SMOKE_OK", flush=True)
    except Exception:
        traceback.print_exc()
        failed["v"] = True
    app.quit()
    return False

def on_activate(_app):
    # GalleryWindow is created by ClippizApp.do_activate; timeouts are
    # scheduled from the idle loop below.
    pass

GLib.timeout_add(1900, after_boot)
GLib.timeout_add(4700, check_done)
app.connect("activate", on_activate)
app.run([sys.argv[0]])
sys.exit(1 if failed["v"] else 0)
"""
        env = {
            **os.environ,
            "CLIPPIZ_ROOT": str(self.root),
            "CLIPPIZ_NO_AUTOSTART": "1",
            "CLIPPIZ_NON_UNIQUE": "1",
            "XDG_CONFIG_HOME": str(self.root / "xdg-config"),
            "XDG_CURRENT_DESKTOP": "niri",
            "XDG_SESSION_TYPE": "wayland",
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
            self.fail("GUI smoke test timed out")
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("GUI_SMOKE_OK", result.stdout, details)

        saved = json.loads((self.root / "config" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(saved["hotkey"], "Ctrl+Alt+F10")
        self.assertEqual(saved["codec"], "hevc")
        self.assertEqual(saved["rate_mode"], "auto")
        self.assertEqual(saved["save_sound"], "custom")
        self.assertEqual(
            saved["save_sound_file"], str((self.root / "custom_sound.mp3").resolve())
        )
        self.assertEqual(saved["retention_days"], 30)
        self.assertEqual(saved["max_clips"], 500)
        self.assertEqual(saved["min_free_space_gb"], 2)
        self.assertTrue(saved["autostart_tray"])
        self.assertEqual(saved["gallery_search"], "renamed")
        self.assertEqual(saved["gallery_sort"], "name_asc")
        self.assertEqual(saved["gallery_filter"], "__all__")
        autostart_file = self.root / "xdg-config" / "autostart" / "clippiz-arch-desktops.desktop"
        self.assertTrue(autostart_file.is_file())
        self.assertIn("--minimized", autostart_file.read_text(encoding="utf-8"))
        self.assertTrue((self.root / "config" / "favorites.json").is_file())
        self.assertTrue((self.root / "clips" / "Renamed_Smoke.mp4").is_file())
        self.assertTrue(saved["player_hotkeys_enabled"])
        self.assertEqual(saved["player_hotkey_skip_forward"], "X")
        self.assertEqual(saved["player_hotkey_mute"], "None")
        binds = (self.root / "integrations" / "niri-binds.kdl").read_text(encoding="utf-8")
        self.assertIn("Ctrl+Alt+F10 {", binds)
        self.assertTrue(list((self.root / "cache" / "thumbs").glob("*.jpg")))


@unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run is required for GUI smoke tests")
class GalleryOnlineGuiTest(unittest.TestCase):
    """GUI + real daemon + fake gsr engine in one isolated root."""

    def setUp(self) -> None:
        self.root = make_test_root("gallery_online_")
        self.stub_bin = self.root / "stub-bin"
        self.stub_bin.mkdir()
        os.symlink(sys.executable, self.stub_bin / "python3")
        notify = self.stub_bin / "notify-send"
        notify.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        notify.chmod(0o755)
        install_fake_gsr(self.root)
        # Keep these online GUI tests deterministic: disable auto-categories
        # so the test clip stays in clips/ and does not depend on whatever
        # real desktop window happens to be focused on the host.
        cfg = dict(config.DEFAULTS)
        cfg["auto_categorize"] = False
        config_dir = self.root / "config"
        config_dir.mkdir(parents=True, exist_ok=True)
        (config_dir / "config.json").write_text(
            json.dumps(cfg, indent=2), encoding="utf-8"
        )
        self.env = {
            **os.environ,
            "CLIPPIZ_ROOT": str(self.root),
            "CLIPPIZ_NO_AUTOSTART": "1",
            "CLIPPIZ_NO_TRAY": "1",
            "CLIPPIZ_NO_SOUND": "1",
            "CLIPPIZ_NON_UNIQUE": "1",
            "XDG_CONFIG_HOME": str(self.root / "xdg-config"),
            "XDG_CURRENT_DESKTOP": "niri",
            "XDG_SESSION_TYPE": "wayland",
            "XDG_CACHE_HOME": str(self.root / "xdg-cache"),
            "GSETTINGS_BACKEND": "memory",
            "GDK_BACKEND": "x11",
            "GSK_RENDERER": "cairo",
            "PATH": str(self.stub_bin) + os.pathsep + os.environ.get("PATH", ""),
            "FAKE_GSR_ARGS_LOG": str(self.root / "gsr-args.log"),
            "FAKE_GSR_REQUEST_LOG": str(self.root / "gsr-requests.log"),
        }

    def tearDown(self) -> None:
        try:
            subprocess.run(
                [str(PROJECT / "clippiz"), "stop-daemon"],
                cwd=str(PROJECT),
                env=self.env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)

    def _cli(self, *args: str, timeout: float = 30.0) -> subprocess.CompletedProcess:
        return subprocess.run(
            [str(PROJECT / "clippiz"), *args],
            cwd=str(PROJECT),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def test_gui_online_save_hotkey_and_capture_restart(self) -> None:
        start = self._cli("start-daemon", "--json")
        self.assertEqual(start.returncode, 0, start.stderr)
        deadline = time.monotonic() + 12.0
        state = None
        while time.monotonic() < deadline:
            res = self._cli("status", "--json", timeout=10.0)
            try:
                state = json.loads(res.stdout)
            except ValueError:
                state = None
            if isinstance(state, dict) and state.get("state") == "running":
                break
            time.sleep(0.2)
        self.assertIsInstance(state, dict, "no JSON status")
        self.assertEqual(state.get("state"), "running", f"daemon state: {state}")
        pid1 = state.get("gsr_pid")
        self.assertTrue(pid1)

        script = r"""
import os, sys, time, traceback
from pathlib import Path
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
from gi.repository import GLib
from clippiz import gallery, config

app = gallery.ClippizApp()
root = Path(os.environ["CLIPPIZ_ROOT"])
phase = {"name": "wait_running", "start": time.monotonic()}
failed = []

def fail(msg):
    failed.append(msg)
    print("FAIL:", msg, flush=True)
    app.quit()

def tick():
    try:
        if time.monotonic() - phase["start"] > 35:
            fail("timeout in phase " + phase["name"])
            return False
        win = app.window
        if win is None:
            return True
        name = phase["name"]
        if name == "wait_running":
            if "Capturing" in win._status_label.get_label() and win._dot.has_css_class("running"):
                print("running_status=", win._status_label.get_label(), flush=True)
                win._on_save()
                phase["name"] = "wait_save"
                phase["start"] = time.monotonic()
            return True
        if name == "wait_save":
            clips = sorted((root / "clips").glob("*.mp4"))
            if clips and len(win._clips) >= 1 and not win._saving:
                print("saved_clip=", clips[-1].name, flush=True)
                win._open_settings()
                sw = win._settings_win
                if sw is None:
                    fail("settings did not open")
                    return False
                phase["sw"] = sw
                sw._hotkey_row.set_text("Alt+F8")
                sw._apply()
                phase["name"] = "wait_hotkey_apply"
                phase["start"] = time.monotonic()
            return True
        if name == "wait_hotkey_apply":
            sw = phase["sw"]
            if sw._closed and win._settings_win is None and not sw._applying:
                cfg = config.load_config()
                if cfg["hotkey"] != "Alt+F8":
                    fail("hotkey not saved: %r" % cfg["hotkey"])
                    return False
                phase["name"] = "wait_hint"
                phase["start"] = time.monotonic()
            return True
        if name == "wait_hint":
            if "Alt+F8" in win._hotkey_hint.get_label() and "Capturing" in win._status_label.get_label():
                win._open_settings()
                sw = win._settings_win
                phase["sw2"] = sw
                sw._buffer_row.set_value(45)
                sw._apply()
                phase["name"] = "wait_restart_apply"
                phase["start"] = time.monotonic()
            return True
        if name == "wait_restart_apply":
            sw = phase["sw2"]
            if sw._closed and win._settings_win is None and not sw._applying:
                cfg = config.load_config()
                if cfg["buffer_seconds"] != 45:
                    fail("buffer not saved: %r" % cfg["buffer_seconds"])
                    return False
                phase["name"] = "wait_capture_restart"
                phase["start"] = time.monotonic()
            return True
        if name == "wait_capture_restart":
            label = win._status_label.get_label()
            if "Capturing" in label and "45s buffer" in label:
                print("restarted_status=", label, flush=True)
                # F6: external config change + daemon reload should refresh the
                # gallery config and its fps/tooltip display.
                from clippiz import client
                cfg = config.load_config()
                cfg["fps"] = 30
                config.save_config(cfg)
                client.request("reload", timeout=25.0)
                phase.update(name="wait_external_reload", start=time.monotonic())
            return True
        if name == "wait_external_reload":
            label = win._status_label.get_label()
            tooltip = win._save_btn.get_tooltip_text() or ""
            if (
                "Capturing" in label
                and "30 fps" in label
                and win._cfg.get("fps") == 30
                and "45 seconds" in tooltip
            ):
                print("reloaded_status=", label, flush=True)
                win._on_stop_capture()
                phase.update(name="wait_stopped", start=time.monotonic())
            return True
        if name == "wait_stopped":
            status = win._status or {}
            if (
                status.get("state") == "stopped"
                and not win._stopping
                and "Capture stopped" in win._status_label.get_label()
                and win._retry_btn.get_visible()
                and win._retry_btn.get_label() == "Start capture"
                and not win._stop_btn.get_visible()
                and win._dot.has_css_class("stopped")
            ):
                print("stopped_status=", win._status_label.get_label(), flush=True)
                win._on_retry()
                phase.update(name="wait_resumed", start=time.monotonic())
            return True
        if name == "wait_resumed":
            status = win._status or {}
            if (
                status.get("state") == "running"
                and "Capturing" in win._status_label.get_label()
                and win._stop_btn.get_visible()
            ):
                print("resumed_status=", win._status_label.get_label(), flush=True)
                print("thumbs=%d" % len(list(root.glob("cache/thumbs/*.jpg"))), flush=True)
                print("GUI_ONLINE_OK", flush=True)
                app.quit()
                return False
            return True
    except Exception:
        traceback.print_exc()
        fail("exception")
        return False
    return True

GLib.timeout_add(200, tick)
app.run([sys.argv[0]])
sys.exit(1 if failed else 0)
"""
        try:
            result = subprocess.run(
                ["xvfb-run", "-a", sys.executable, "-u", "-c", script],
                cwd=str(PROJECT),
                env=self.env,
                capture_output=True,
                text=True,
                timeout=55,
                check=False,
            )
        except subprocess.TimeoutExpired:
            self.fail("online GUI smoke test timed out")
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("GUI_ONLINE_OK", result.stdout, details)

        clips = sorted((self.root / "clips").glob("*.mp4"))
        self.assertTrue(clips, "GUI save did not create a clip")
        reqs = [
            json.loads(line)
            for line in (self.root / "gsr-requests.log").read_text(encoding="utf-8").splitlines()
        ]
        self.assertTrue(any(r.get("name") == "save-replay" for r in reqs), reqs)
        cfg = json.loads((self.root / "config" / "config.json").read_text(encoding="utf-8"))
        self.assertEqual(cfg["hotkey"], "Alt+F8")
        self.assertEqual(cfg["buffer_seconds"], 45)
        binds = (self.root / "integrations" / "niri-binds.kdl").read_text(encoding="utf-8")
        self.assertIn("Alt+F8 {", binds)

        launches = [
            json.loads(line)
            for line in (self.root / "gsr-args.log").read_text(encoding="utf-8").splitlines()
        ]
        self.assertGreaterEqual(len(launches), 3, launches)
        self.assertIn("-r 45", " ".join(launches[-1]))
        status = self._cli("status", "--json", timeout=10.0)
        final = json.loads(status.stdout)
        self.assertEqual(final.get("state"), "running", final)
        self.assertNotEqual(final.get("gsr_pid"), pid1, "capture should restart for buffer change")
        self.assertEqual(final.get("hotkey"), "Alt+F8")

    def test_gallery_open_does_not_start_recording_until_requested(self) -> None:
        env = {**self.env}
        env.pop("CLIPPIZ_NO_AUTOSTART", None)
        env.pop("NIRI_SOCKET", None)
        env.update(XDG_CURRENT_DESKTOP="XFCE", XDG_SESSION_TYPE="x11")
        script = r"""
import os, sys, time, traceback
from pathlib import Path
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
from gi.repository import GLib
from clippiz import gallery
root = Path(os.environ["CLIPPIZ_ROOT"])
app = gallery.ClippizApp()
failed = []
phase = {"name": "wait_stopped", "start": time.monotonic()}

def fail(msg):
    failed.append(msg)
    print("FAIL:", msg, flush=True)
    app.quit()

def tick():
    try:
        if time.monotonic() - phase["start"] > 25:
            fail("timeout in phase " + phase["name"])
            return False
        win = app.window
        if win is None:
            return True
        status = win._status or {}
        if phase["name"] == "wait_stopped":
            if (
                status.get("state") == "stopped"
                and "Capture stopped" in win._status_label.get_label()
                and win._retry_btn.get_visible()
                and win._retry_btn.get_label() == "Start capture"
                and not win._stop_btn.get_visible()
            ):
                if (root / "gsr-args.log").exists():
                    fail("recorder process was spawned merely by opening the gallery")
                    return False
                assert not win._hotkey_banner.get_visible()
                assert win._hotkey_hint.get_label() == "Ctrl+S"
                tooltip = win._save_btn.get_tooltip_text() or ""
                assert "hotkey: Ctrl+S" not in tooltip
                assert "Ctrl+S in this window" in tooltip
                win._open_settings()
                settings = win._settings_win
                assert settings is not None
                assert not settings._mode_row.get_visible()
                assert not settings._hotkey_record_btn.get_mapped()
                assert settings._source_items[0] == ("auto", "Automatic (First monitor)")
                assert "Portal picker" not in (settings._kms_row.get_subtitle() or "")
                settings.close()
                print("stopped_on_open=", win._status_label.get_label(), flush=True)
                win._on_retry()
                phase.update(name="wait_started", start=time.monotonic())
            return True
        if phase["name"] == "wait_started":
            if (
                status.get("state") == "running"
                and "Capturing" in win._status_label.get_label()
                and (root / "gsr-args.log").exists()
            ):
                assert status["capture_source"] == "screen", status
                assert not (root / "integrations" / "niri-binds.kdl").exists()
                print("started_after_click=", win._status_label.get_label(), flush=True)
                print("NO_AUTORECORD_OK", flush=True)
                app.quit()
                return False
            return True
    except Exception:
        traceback.print_exc()
        fail("exception")
        return False
    return True

GLib.timeout_add(150, tick)
app.run([sys.argv[0]])
sys.exit(1 if failed else 0)
"""
        try:
            result = subprocess.run(
                ["xvfb-run", "-a", sys.executable, "-u", "-c", script],
                cwd=str(PROJECT),
                env=env,
                capture_output=True,
                text=True,
                timeout=50,
                check=False,
            )
        except subprocess.TimeoutExpired:
            self.fail("no-autorecord GUI test timed out")
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("NO_AUTORECORD_OK", result.stdout, details)
        self.assertIn("stopped_on_open=", result.stdout, details)
        self.assertIn("started_after_click=", result.stdout, details)
        launches = (self.root / "gsr-args.log").read_text(encoding="utf-8").splitlines()
        self.assertEqual(len(launches), 1, launches)


if __name__ == "__main__":
    unittest.main()
