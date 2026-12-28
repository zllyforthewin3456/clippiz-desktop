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


if __name__ == "__main__":
    unittest.main()
