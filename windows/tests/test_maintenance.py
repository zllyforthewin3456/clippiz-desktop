from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from clippiz_win import maintenance


class MaintenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clips = self.root / "clips"
        self.clips.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _clip(self, rel: str, age_days: float, now: float, data: bytes = b"x" * 20) -> Path:
        path = self.clips / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        stamp = now - age_days * 86400
        os.utime(path, (stamp, stamp))
        return path

    def test_retention_days_removes_old_clips_but_not_other_files(self) -> None:
        now = time.time()
        old_root = self._clip("old.mp4", 10, now)
        old_cat = self._clip("Funny/old_cat.mkv", 8, now)
        keep_root = self._clip("keep.mov", 2, now)
        keep_cat = self._clip("Funny/keep.webm", 1, now)
        note = self._clip("notes.txt", 30, now)
        deep = self._clip("Funny/Sub/deep.mp4", 30, now)

        removed = maintenance.enforce_retention(
            {"retention_days": 5, "max_clips": 0}, self.clips, now=now
        )
        self.assertEqual(set(removed), {old_root, old_cat})
        self.assertFalse(old_root.exists())
        self.assertFalse(old_cat.exists())
        self.assertTrue(keep_root.exists())
        self.assertTrue(keep_cat.exists())
        self.assertTrue(note.exists())
        self.assertTrue(deep.exists())

    def test_max_clips_keeps_newest(self) -> None:
        now = time.time()
        oldest = self._clip("a.mp4", 30, now)
        older = self._clip("b.mp4", 20, now)
        middle = self._clip("c.mp4", 10, now)
        newest = self._clip("Funny/d.mp4", 1, now)
        removed = maintenance.enforce_retention(
            {"retention_days": 0, "max_clips": 2}, self.clips, now=now
        )
        self.assertEqual(set(removed), {oldest, older})
        self.assertTrue(middle.exists())
        self.assertTrue(newest.exists())

    def test_retention_disabled_keeps_everything(self) -> None:
        now = time.time()
        old = self._clip("old.mp4", 365, now)
        for cfg in (
            {"retention_days": 0, "max_clips": 0},
            {"retention_days": -5, "max_clips": -1},
        ):
            self.assertEqual(
                maintenance.enforce_retention(cfg, self.clips, now=now), []
            )
            self.assertTrue(old.exists())

    def test_symlinks_are_not_followed_or_deleted(self) -> None:
        now = time.time()
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"outside")
        link = self.clips / "link.mp4"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not available")
        removed = maintenance.enforce_retention(
            {"retention_days": 1, "max_clips": 1}, self.clips, now=now
        )
        self.assertEqual(removed, [])
        self.assertTrue(outside.exists())
        self.assertTrue(link.is_symlink())

    def test_disk_space_warning(self) -> None:
        usage = SimpleNamespace(
            total=100 * 1024**3,
            used=95 * 1024**3,
            free=5 * 1024**3,
        )
        with mock.patch.object(maintenance, "disk_space", return_value=usage):
            warning = maintenance.disk_space_warning(
                {"min_free_space_gb": 10}, self.clips
            )
            self.assertIsNotNone(warning)
            self.assertIn("Low disk space", warning)
            self.assertIn("5.0 GB", warning)
            self.assertIsNone(
                maintenance.disk_space_warning(
                    {"min_free_space_gb": 5}, self.clips
                )
            )
            self.assertIsNone(
                maintenance.disk_space_warning(
                    {"min_free_space_gb": 0}, self.clips
                )
            )
        with mock.patch.object(maintenance, "disk_space", return_value=None):
            self.assertIsNone(
                maintenance.disk_space_warning(
                    {"min_free_space_gb": 10}, self.clips
                )
            )

    def test_preview_retention_and_library_usage(self) -> None:
        now = time.time()
        old = self._clip("old.mp4", 10, now, data=b"a" * 100)
        keep = self._clip("Funny/keep.mp4", 1, now, data=b"b" * 200)
        self._clip("notes.txt", 30, now, data=b"n" * 50)
        preview = maintenance.preview_retention(
            {"retention_days": 5, "max_clips": 0}, self.clips, now=now
        )
        self.assertEqual(preview, [old])
        self.assertTrue(old.exists())
        self.assertTrue(keep.exists())
        self.assertEqual(
            maintenance.preview_retention(
                {"retention_days": 0, "max_clips": 1}, self.clips, now=now
            ),
            [old],
        )
        self.assertEqual(
            maintenance.preview_retention(
                {"retention_days": 0, "max_clips": 0}, self.clips, now=now
            ),
            [],
        )
        usage = SimpleNamespace(free=123456)
        with mock.patch.object(maintenance, "disk_space", return_value=usage):
            stats = maintenance.library_usage(self.clips)
        self.assertEqual(stats["clips"], 2)
        self.assertEqual(stats["total_size"], 300)
        self.assertEqual(stats["free_bytes"], 123456)
        with mock.patch.object(maintenance, "disk_space", return_value=None):
            stats = maintenance.library_usage(self.clips)
        self.assertEqual(stats["free_bytes"], -1)

    def test_safe_cleanup_all_branches(self) -> None:
        from clippiz_win import player_state, trash

        now = time.time()
        old_temp = self.clips / ".trim-old.mp4"
        old_temp.write_bytes(b"x")
        os.utime(old_temp, (now - 7200, now - 7200))
        save_temp = self.clips / ".clippiz-old.part"
        save_temp.write_bytes(b"x")
        os.utime(save_temp, (now - 7200, now - 7200))
        fresh_temp = self.clips / ".frame-new.mp4"
        fresh_temp.write_bytes(b"x")
        cat = self.clips / "Funny"
        cat.mkdir()
        cat_temp = cat / ".merge-old.part"
        cat_temp.write_bytes(b"x")
        os.utime(cat_temp, (now - 7200, now - 7200))
        # Hidden folder and regular files are ignored.
        hidden = self.clips / ".hidden"
        hidden.mkdir()
        hidden_temp = hidden / ".trim-hidden.mp4"
        hidden_temp.write_bytes(b"x")
        os.utime(hidden_temp, (now - 7200, now - 7200))
        regular = self.clips / "clip.mp4"
        regular.write_bytes(b"x")

        clip = self.clips / "TrashMe.mp4"
        clip.write_bytes(b"trash")
        entry = trash.move_clip_to_trash(clip, clips_dir=self.clips, now=100.0)
        self.assertIsNotNone(entry)

        positions = self.root / "positions.json"
        player_state.save_position(regular, 10.0, positions)
        player_state.save_position(self.clips / "Gone.mp4", 12.0, positions)
        counts = maintenance.safe_cleanup(
            self.clips,
            max_temp_age_seconds=3600,
            now=now,
            positions_path=positions,
        )
        self.assertEqual(counts["temp_files"], 3)
        self.assertEqual(counts["trash"], 1)
        self.assertFalse(old_temp.exists())
        self.assertTrue(fresh_temp.exists())
        self.assertFalse(cat_temp.exists())
        self.assertTrue(hidden_temp.exists())
        self.assertTrue(regular.exists())
        self.assertEqual(
            list(player_state.load_positions(positions)), [str(regular)]
        )
        # Invalid root returns zero counts.
        file_root = self.root / "not-a-dir"
        file_root.write_bytes(b"x")
        self.assertEqual(
            maintenance.safe_cleanup(file_root),
            {"temp_files": 0, "trash": 0},
        )
        self.assertEqual(
            maintenance.safe_cleanup(self.root / "missing"),
            {"temp_files": 0, "trash": 0},
        )


    def test_safe_cleanup_extended_caches_metadata_and_favorites(self) -> None:
        from clippiz_win import favorites, library, player_state, share, trash

        now = time.time()
        clip = self.clips / "Keep.mp4"
        clip.write_bytes(b"keep")
        clip_in_cat = self.clips / "Funny" / "Clip.mp4"
        clip_in_cat.parent.mkdir()
        clip_in_cat.write_bytes(b"clip")
        empty_category = self.clips / "Empty"
        empty_category.mkdir()

        stale_temp = self.clips / ".trim-stale.mp4"
        stale_temp.write_bytes(b"x")
        os.utime(stale_temp, (now - 7200, now - 7200))

        trash_source = self.clips / "TrashMe.mp4"
        trash_source.write_bytes(b"t")
        trash.move_clip_to_trash(
            trash_source, clips_dir=self.clips, now=100.0
        )

        share_dir = self.root / "share"
        share_dir.mkdir()
        old_share = share_dir / "old.mp4"
        old_share.write_bytes(b"share")
        os.utime(old_share, (now - 30 * 86400, now - 30 * 86400))
        keep_share = share_dir / "new.mp4"
        keep_share.write_bytes(b"new")
        os.utime(keep_share, (now, now))

        meta_path = self.root / "category_meta.json"
        library.save_category_meta(
            {"Funny": {"color": "green", "icon": "star"}, "Gone": {"color": "red"}},
            meta_path,
        )

        thumbs_dir = self.root / "thumbs"
        thumbs_dir.mkdir()
        orphan_thumb = thumbs_dir / "orphan.jpg"
        orphan_thumb.write_bytes(b"jpg")
        import hashlib

        st = clip.stat()
        valid_name = (
            hashlib.sha1(
                f"{clip.resolve()}|{st.st_mtime_ns}|{st.st_size}|320".encode()
            ).hexdigest()
            + ".jpg"
        )
        valid_thumb = thumbs_dir / valid_name
        valid_thumb.write_bytes(b"valid")

        positions = self.root / "positions.json"
        player_state.save_position(clip, 5.0, positions)
        player_state.save_position(self.clips / "Gone.mp4", 6.0, positions)

        fav_path = self.root / "favorites.json"
        favorites.save_favorites({"Keep.mp4", "Gone.mp4"}, fav_path)

        counts = maintenance.safe_cleanup(
            self.clips,
            max_temp_age_seconds=3600,
            now=now,
            positions_path=positions,
            category_meta_path=meta_path,
            favorites_path=fav_path,
            share_dir=share_dir,
            thumbs_dir=thumbs_dir,
        )
        self.assertEqual(counts["temp_files"], 1)
        self.assertEqual(counts["trash"], 1)
        self.assertEqual(counts["share_files"], 1)
        self.assertEqual(counts["empty_categories"], 1)
        self.assertEqual(counts["category_styles"], 1)
        self.assertEqual(counts["positions"], 1)
        self.assertEqual(counts["thumbnails"], 1)
        self.assertEqual(counts["favorites"], 1)
        self.assertFalse(stale_temp.exists())
        self.assertFalse(empty_category.exists())
        self.assertFalse(old_share.exists())
        self.assertTrue(keep_share.exists())
        self.assertFalse(orphan_thumb.exists())
        self.assertTrue(valid_thumb.exists())
        self.assertEqual(
            list(player_state.load_positions(positions)), [str(clip)]
        )
        self.assertEqual(favorites.load_favorites(fav_path), {"Keep.mp4"})
        self.assertEqual(
            library.load_category_meta(meta_path),
            {"Funny": {"color": "green", "icon": "star"}},
        )


if __name__ == "__main__":
    unittest.main()
