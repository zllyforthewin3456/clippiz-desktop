from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from clippiz_win import library


class LibraryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clips = self.root / "clips"
        self.clips.mkdir()
        library.clear_metadata_cache()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _clip(self, name: str, folder: Path | None = None, data: bytes = b"video") -> Path:
        target = (folder or self.clips) / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        return target

    def test_scan_filters_and_sorts(self) -> None:
        older = self._clip("older.mp4")
        newer = self._clip("newer.MKV")
        self._clip("notes.txt")
        self._clip("empty.mp4", data=b"")
        category = self.clips / "Funny"
        category.mkdir()
        categorized = self._clip("funny.mov", category)
        now = time.time()
        os.utime(older, (now - 30, now - 30))
        os.utime(newer, (now - 20, now - 20))
        os.utime(categorized, (now - 10, now - 10))

        clips = library.scan_clips(self.clips)
        self.assertEqual(
            [c.path.name for c in clips],
            ["funny.mov", "newer.MKV", "older.mp4"],
        )
        for clip in clips:
            self.assertIn(clip.path.name, {"newer.MKV", "funny.mov", "older.mp4"})
        uncategorized = library.scan_clips(self.clips, "")
        self.assertEqual([c.path.name for c in uncategorized], ["newer.MKV", "older.mp4"])
        self.assertEqual(
            [c.path.name for c in library.scan_clips(self.clips, "Funny")],
            ["funny.mov"],
        )

    def test_categories_operations(self) -> None:
        clip = self._clip("Replay.mp4")
        library.create_category("Funny", self.clips)
        moved = library.move_clip(clip, "Funny", self.clips)
        self.assertEqual(moved, self.clips / "Funny" / "Replay.mp4")
        self.assertTrue(moved.is_file())
        library.rename_category("Funny", "Clutch", self.clips)
        self.assertTrue((self.clips / "Clutch" / "Replay.mp4").is_file())
        library.delete_category("Clutch", self.clips)
        self.assertTrue((self.clips / "Replay.mp4").is_file())
        self.assertFalse((self.clips / "Clutch").exists())

    def test_delete_clip_is_safe(self) -> None:
        clip = self._clip("Replay.mp4")
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"x")
        with self.assertRaises(ValueError):
            library.delete_clip(outside, self.clips)
        self.assertTrue(outside.exists())
        library.delete_clip(clip, self.clips)
        self.assertFalse(clip.exists())

    def test_delete_clip_rejects_symlink_and_symlinked_parent(self) -> None:
        real_dir = self.clips / "Real"
        real_dir.mkdir()
        clip = self._clip("Inside.mp4", real_dir)
        target_link = self.clips / "LinkClip.mp4"
        parent_link = self.clips / "Alias"
        try:
            target_link.symlink_to(clip)
            parent_link.symlink_to(real_dir, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not supported in this environment")
        with self.assertRaises(ValueError):
            library.delete_clip(target_link, self.clips)
        with self.assertRaises(ValueError):
            library.delete_clip(parent_link / "Inside.mp4", self.clips)
        self.assertTrue(clip.is_file())
        library.delete_clip(clip, self.clips)
        self.assertFalse(clip.exists())

    def test_windows_invalid_category_names_are_rejected(self) -> None:
        for bad in (
            "CON",
            "NUL.txt",
            "Bad:Name",
            "Trail.",
            "Ending .",
            "a<b",
            "a>b",
            "a|b",
            "a?b",
            "a*b",
            'a"b',
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    library.create_category(bad, self.clips)
        self.assertEqual(library.list_categories(self.clips), [])
        library.create_category("Valid", self.clips)
        for bad in ("CON", "Bad:Name", "Trail."):
            with self.subTest(rename=bad):
                with self.assertRaises(ValueError):
                    library.rename_category("Valid", bad, self.clips)
        clip = self._clip("BadTarget.mp4")
        with self.assertRaises(ValueError):
            library.move_clip(clip, "Bad|Cat", self.clips)
        self.assertTrue(clip.is_file())
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "secret.mp4").write_bytes(b"secret")
        self.assertEqual(library.scan_clips(self.clips, "../outside"), [])
        self.assertEqual(library.scan_clips(self.clips, ".."), [])

    def test_shared_paths_compat_attributes_follow_windows_overrides(self) -> None:
        from unittest import mock

        from clippiz_win import paths

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            clips = root / "clips"
            with mock.patch.dict(
                os.environ,
                {
                    "CLIPPIZ_WIN_DATA_DIR": str(data),
                    "CLIPPIZ_WIN_CLIPS_DIR": str(clips),
                },
            ):
                self.assertEqual(paths.CONFIG_DIR, paths.data_dir())
                self.assertEqual(paths.CLIPS_DIR, paths.default_clips_dir())
                self.assertEqual(paths.CONFIG_FILE, paths.config_file())
                self.assertEqual(paths.FFMPEG, "ffmpeg")
                self.assertEqual(paths.FFPROBE, "ffprobe")
                self.assertEqual(paths.FFPLAY, "ffplay")
                meta = {"Funny": {"color": "green", "icon": "star"}}
                self.assertTrue(library.save_category_meta(meta))
                self.assertTrue((data / "category_meta.json").is_file())
                self.assertEqual(library.load_category_meta(), meta)

    def test_format_helpers(self) -> None:
        self.assertEqual(library.format_duration(None), "--:--")
        self.assertEqual(library.format_duration(65), "1:05")
        self.assertEqual(library.format_duration(3661), "1:01:01")
        self.assertEqual(library.format_size(0), "0 B")
        self.assertEqual(library.format_size(1024), "1.0 KB")
        self.assertEqual(library.format_size(5 * 1024 * 1024), "5.0 MB")
        self.assertTrue(library.format_date(1_700_000_000))
        self.assertEqual(library.format_fps(25.0), "25")
        self.assertEqual(library.format_fps(29.97), "29.97")
        self.assertEqual(library.format_fps(None), "")
        self.assertEqual(library.format_fps(float("nan")), "")
        self.assertEqual(library.parse_frame_rate("30000/1001"), 30000 / 1001)
        self.assertIsNone(library.parse_frame_rate("0/0"))
        self.assertIsNone(library.parse_frame_rate("not-a-rate"))

    def test_signature_changes_when_clip_added(self) -> None:
        first = library.clips_signature(self.clips)
        self._clip("new.mp4")
        second = library.clips_signature(self.clips)
        self.assertNotEqual(first, second)

    def test_filter_sort_clips_all_modes(self) -> None:
        a = self._clip("Alpha.mp4", data=b"a" * 10)
        b = self._clip("beta.MKV", folder=self.clips / "Funny", data=b"b" * 30)
        c = self._clip("Gamma.mov", data=b"c" * 20)
        now = time.time()
        os.utime(a, (now - 30, now - 30))
        os.utime(b, (now - 10, now - 10))
        os.utime(c, (now - 20, now - 20))
        clips = library.scan_clips(self.clips)

        def names(search: str, mode: str) -> list[str]:
            return [
                clip.name
                for clip in library.filter_sort_clips(clips, search, mode)
            ]

        self.assertEqual(names("", "newest"), ["beta.MKV", "Gamma.mov", "Alpha.mp4"])
        self.assertEqual(names("", "oldest"), ["Alpha.mp4", "Gamma.mov", "beta.MKV"])
        self.assertEqual(names("", "name_asc"), ["Alpha.mp4", "beta.MKV", "Gamma.mov"])
        self.assertEqual(names("", "name_desc"), ["Gamma.mov", "beta.MKV", "Alpha.mp4"])
        self.assertEqual(names("", "largest"), ["beta.MKV", "Gamma.mov", "Alpha.mp4"])
        self.assertEqual(names("", "smallest"), ["Alpha.mp4", "Gamma.mov", "beta.MKV"])
        self.assertEqual(names("funny", "name_asc"), ["beta.MKV"])
        self.assertEqual(names("ALPHA", "newest"), ["Alpha.mp4"])
        self.assertEqual(names("missing", "newest"), [])

    def test_rename_clip_validates_and_never_overwrites(self) -> None:
        clip = self._clip("Replay.mp4")
        existing = self._clip("Taken.mp4")
        renamed = library.rename_clip(clip, "  Clutch  ", self.clips)
        self.assertEqual(renamed, self.clips / "Clutch.mp4")
        self.assertTrue(renamed.is_file())
        self.assertFalse(clip.exists())
        with self.assertRaises(FileExistsError):
            library.rename_clip(renamed, existing.name, self.clips)
        self.assertTrue(renamed.exists())
        self.assertTrue(existing.exists())
        for bad in (
            "",
            "..",
            ".hidden",
            "a/b.mp4",
            "a\\b.mp4",
            "bad\x00.mp4",
            "notes.txt",
            "CON.mp4",
            "name.",
            "x" * 241,
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    library.normalize_clip_filename(bad, "Replay.mp4")
        self.assertEqual(
            library.normalize_clip_filename("Clutch", "Replay.mp4"),
            "Clutch.mp4",
        )
        self.assertEqual(
            library.normalize_clip_filename("Clutch.MKV", "Replay.mp4"),
            "Clutch.MKV",
        )
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"x")
        with self.assertRaises(ValueError):
            library.rename_clip(outside, "Safe.mp4", self.clips)
        self.assertTrue(outside.exists())

    def test_format_recent_sort_and_probe_edge_cases(self) -> None:
        from datetime import datetime
        from unittest import mock

        self.assertEqual(library.format_iso_date(1_700_000_000), library.format_date(1_700_000_000))
        self.assertEqual(library.format_iso_date(1e30), "")
        self.assertEqual(library.format_relative_when(1e30), "")
        now = time.time()
        recent = library.Clip(self.clips / "r.mp4", "", 1, now - 60, 10.0)
        old = library.Clip(self.clips / "o.mp4", "", 1, now - 8 * 86400, 20.0)
        self.assertEqual(
            library.filter_recent_clips([recent, old], days=7, now=now),
            [recent],
        )
        self.assertEqual(
            library.filter_recent_clips([recent], days="bad", now=now),
            [recent],
        )
        unknown = library.Clip(self.clips / "u.mp4", "", 1, now, None)
        bad = library.Clip(self.clips / "b.mp4", "", 1, now - 5, "nan")
        sorted_long = library.filter_sort_clips(
            [unknown, old, bad, recent],
            sort_mode="longest",
            durations={str(recent.path): 10.0},
        )
        self.assertEqual(sorted_long[:2], [old, recent])
        self.assertEqual(sorted_long[-1], bad)
        sorted_short = library.filter_sort_clips(
            [unknown, old, recent],
            sort_mode="shortest",
            durations={str(recent.path): "bad", str(old.path): 3.0},
        )
        self.assertEqual(sorted_short[0], old)
        self.assertEqual(sorted_short[-1], recent)

        # probe_duration error handling and result parsing.
        fake_ffmpeg = self.root / "ffmpeg.exe"
        fake_ffprobe = self.root / "ffprobe.exe"
        fake_ffmpeg.write_bytes(b"")
        fake_ffprobe.write_bytes(b"")
        clip = self._clip("probe.mp4")
        with mock.patch.object(
            library.winutil, "find_ffmpeg_executable", return_value=fake_ffmpeg
        ), mock.patch.object(
            library.winutil, "find_sibling_tool", return_value=None
        ):
            self.assertIsNone(library.probe_duration(clip))
        with mock.patch.object(
            library.winutil, "find_ffmpeg_executable", return_value=fake_ffmpeg
        ), mock.patch.object(
            library.winutil, "find_sibling_tool", return_value=fake_ffprobe
        ):
            for result in (
                SimpleNamespace(returncode=1, stdout="1.0"),
                SimpleNamespace(returncode=0, stdout=""),
                SimpleNamespace(returncode=0, stdout="bad"),
                SimpleNamespace(returncode=0, stdout="-2"),
                SimpleNamespace(returncode=0, stdout="nan"),
                SimpleNamespace(returncode=0, stdout="12.5\n"),
            ):
                with mock.patch.object(
                    library.winutil, "run_hidden", return_value=result
                ):
                    value = library.probe_duration(clip)
                if result.stdout == "12.5\n":
                    self.assertEqual(value, 12.5)
                else:
                    self.assertIsNone(value)
            with mock.patch.object(
                library.winutil, "run_hidden", side_effect=OSError("fail")
            ):
                self.assertIsNone(library.probe_duration(clip))

        # Scan metadata false skips duration probe; thumbnail cache reuses.
        with mock.patch.object(library, "probe_duration", return_value=5.0) as probe:
            scanned = library.scan_clips(self.clips, include_metadata=False)
            self.assertTrue(scanned)
            probe.assert_not_called()
        thumbs = self.root / "thumbs"
        with mock.patch.object(
            library.winutil, "find_ffmpeg_executable", return_value=None
        ):
            self.assertIsNone(library.thumbnail_path(clip, thumbs))
        library.invalidate_clip_cache(clip, thumbs)
        self.assertIsNone(library.thumbnail_path(self.root / "missing.mp4", thumbs))

    def test_organize_saved_clip_and_filename_validation_edges(self) -> None:
        from unittest import mock

        clip = self._clip("Saved.mp4")
        self.assertEqual(
            library.organize_saved_clip(
                clip, self.clips, "game.exe", "Game", enabled=False
            ),
            clip,
        )
        with mock.patch.object(
            library.auto_category,
            "category_name_for_process",
            return_value="GameCat",
        ):
            moved = library.organize_saved_clip(
                clip, self.clips, "game.exe", "Game"
            )
        self.assertEqual(moved, self.clips / "GameCat" / "Saved.mp4")
        self.assertTrue(moved.is_file())
        # Missing source returns untouched.
        self.assertEqual(
            library.organize_saved_clip(
                self.root / "missing.mp4", self.clips, "g.exe", "G"
            ),
            self.root / "missing.mp4",
        )
        self.assertEqual(
            library.organize_saved_clip(
                self.root / "outside.mp4", self.clips, "g.exe", "G"
            ),
            self.root / "outside.mp4",
        )
        self.assertEqual(library.validate_clip_path(moved, self.clips), moved.resolve())
        outside_existing = self.root / "outside.mp4"
        outside_existing.write_bytes(b"outside")
        with self.assertRaises(ValueError):
            library.validate_clip_path(outside_existing, self.clips)
        with self.assertRaises(FileNotFoundError):
            library.validate_clip_path(self.clips / "missing.mp4", self.clips)
        self.assertEqual(
            library.normalize_clip_filename("Clip", "Old.webm"),
            "Clip.webm",
        )
        with self.assertRaises(ValueError):
            library.normalize_clip_filename("CON", "Old.mp4")
        with self.assertRaises(ValueError):
            library.normalize_clip_filename("bad\x01.mp4", "Old.mp4")
        with self.assertRaises(ValueError):
            library.normalize_clip_filename(123, "Old.mp4")
        with self.assertRaises(ValueError):
            library.normalize_clip_filename("<bad>.mp4", "Old.mp4")


if __name__ == "__main__":
    unittest.main()
