from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from clippiz_win import auto_category, library, winutil


class AutoCategoryNamingTests(unittest.TestCase):
    def test_game_and_app_names(self) -> None:
        cases = [
            ("VALORANT-Win64-Shipping.exe", "Valorant", "Valorant"),
            ("Valorant.exe", "Valorant", "Valorant"),
            (r"C:\Games\Valorant.exe", "Valorant", "Valorant"),
            ("javaw.exe", "Minecraft* 1.21", "Minecraft 1.21"),
            ("steam_app_570", "Dota 2", "Dota 2"),
            ("chrome.exe", "GitHub - Google Chrome", "GitHub - Google Chrome"),
            ("", "Valorant", "Valorant"),
            ("CON.exe", "", "CON App"),
            ("../../evil.exe", "", "evil"),
            ("", "../../Valorant", "Valorant"),
            ("", "", ""),
            (None, None, ""),
        ]
        for process, title, expected in cases:
            with self.subTest(process=process, title=title):
                self.assertEqual(
                    auto_category.category_name_for_process(process, title),
                    expected,
                )

    def test_names_are_windows_safe_and_bounded(self) -> None:
        name = auto_category.category_name_for_process(
            "game.exe", 'A/B\\C:D*E?F"G<H>I|J' + "x" * 100
        )
        self.assertLessEqual(len(name), auto_category.MAX_CATEGORY_NAME)
        for bad in '<>:"/\\|?*':
            self.assertNotIn(bad, name)
        self.assertFalse(name.startswith("."))
        self.assertFalse(name.endswith("."))


class AutoCategoryLibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clips = self.root / "clips"
        self.clips.mkdir()
        library.clear_metadata_cache()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _clip(self, name: str, data: bytes = b"video") -> Path:
        path = self.clips / name
        path.write_bytes(data)
        return path

    def test_organize_creates_game_category(self) -> None:
        clip = self._clip("Replay.mp4")
        result = library.organize_saved_clip(
            clip, self.clips, "VALORANT-Win64-Shipping.exe", "Valorant"
        )
        self.assertEqual(result, self.clips / "Valorant" / "Replay.mp4")
        self.assertTrue(result.is_file())
        self.assertFalse(clip.exists())
        self.assertIn("Valorant", library.list_categories(self.clips))

        second = self._clip("Replay.mp4", data=b"other")
        moved = library.organize_saved_clip(
            second, self.clips, "javaw.exe", "Minecraft* 1.21"
        )
        self.assertEqual(moved, self.clips / "Minecraft 1.21" / "Replay.mp4")
        third = self._clip("Replay.mp4", data=b"third")
        collision = library.organize_saved_clip(
            third, self.clips, "javaw.exe", "Minecraft* 1.21"
        )
        self.assertEqual(
            collision, self.clips / "Minecraft 1.21" / "Replay (2).mp4"
        )

    def test_disabled_missing_context_and_outside_file_are_untouched(self) -> None:
        clip = self._clip("Replay.mp4")
        result = library.organize_saved_clip(
            clip, self.clips, "Valorant.exe", "Valorant", enabled=False
        )
        self.assertEqual(result, clip)
        self.assertTrue(clip.exists())

        no_context = library.organize_saved_clip(clip, self.clips, "", "")
        self.assertEqual(no_context, clip)
        self.assertTrue(clip.exists())

        outside = self.root / "outside.mp4"
        outside.write_bytes(b"x")
        result = library.organize_saved_clip(
            outside, self.clips, "Valorant.exe", "Valorant"
        )
        self.assertEqual(result, outside)
        self.assertTrue(outside.exists())
        self.assertFalse((self.clips / "Valorant").exists())

        link = self.clips / "link.mp4"
        try:
            link.symlink_to(outside)
        except OSError:
            return
        result = library.organize_saved_clip(
            link, self.clips, "Valorant.exe", "Valorant"
        )
        self.assertEqual(result, link)
        self.assertTrue(link.is_symlink())


class ForegroundTrackerTests(unittest.TestCase):
    def test_tracks_last_real_game_and_ignores_self_and_shell(self) -> None:
        current = {"window": None}

        def query():
            return current["window"]

        tracker = winutil.ForegroundTracker(query=query, self_pid=100)
        self.assertIsNone(tracker.poll())

        tracker.observe(winutil.ForegroundWindow(100, "Clippiz.exe", "Clippiz"))
        tracker.observe(winutil.ForegroundWindow(200, "explorer.exe", "Desktop"))
        self.assertIsNone(tracker.last)

        game = winutil.ForegroundWindow(
            300, "VALORANT-Win64-Shipping.exe", "Valorant"
        )
        tracker.observe(game)
        self.assertEqual(tracker.last, game)

        # Opening Clippiz or the shell does not overwrite the remembered game.
        tracker.observe(winutil.ForegroundWindow(100, "Clippiz.exe", "Clippiz"))
        tracker.observe(winutil.ForegroundWindow(200, "explorer.exe", "Desktop"))
        self.assertEqual(tracker.last, game)

        current["window"] = winutil.ForegroundWindow(400, "javaw.exe", "Minecraft")
        self.assertEqual(tracker.poll().process_name, "javaw.exe")
        self.assertEqual(tracker.last.title, "Minecraft")

        def broken():
            raise OSError("desktop unavailable")

        failing = winutil.ForegroundTracker(query=broken, self_pid=100)
        failing.observe(game)
        self.assertEqual(failing.poll(), game)
        self.assertEqual(failing.last, game)

    def test_foreground_query_has_non_windows_fallback(self) -> None:
        if not winutil.IS_WINDOWS:
            self.assertIsNone(winutil.foreground_window())


if __name__ == "__main__":
    unittest.main()
