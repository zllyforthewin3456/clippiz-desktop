"""Storage retention and disk-space warning tests."""

from __future__ import annotations

import importlib
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

from clippiz import config, maintenance, paths  # noqa: E402

TESTS_TMP = PROJECT / "tests" / "tmp"


class MaintenanceTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="maintenance_", dir=TESTS_TMP))
        self._old_root = os.environ.get("CLIPPIZ_ROOT")
        self._old_xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["CLIPPIZ_ROOT"] = str(self.root)
        os.environ["XDG_CONFIG_HOME"] = str(self.root / "xdg-config")
        importlib.reload(paths)
        paths.ensure_dirs()
        self.clips = paths.CLIPS_DIR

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

    def _clip(self, rel: str, age_days: float, now: float, data: bytes = b"x" * 20) -> Path:
        path = self.clips / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
        stamp = now - age_days * 86400
        os.utime(path, (stamp, stamp))
        return path

    def test_retention_days_removes_old_clips_in_root_and_categories(self) -> None:
        now = time.time()
        old_root = self._clip("old.mp4", 10, now)
        old_cat = self._clip("Funny/old_cat.mkv", 8, now)
        keep_root = self._clip("keep.mov", 2, now)
        keep_cat = self._clip("Funny/keep.webm", 1, now)
        note = self._clip("notes.txt", 30, now)

        removed = maintenance.enforce_retention(
            {"retention_days": 5, "max_clips": 0}, self.clips, now=now
        )
        self.assertEqual(set(removed), {old_root, old_cat})
        self.assertFalse(old_root.exists())
        self.assertFalse(old_cat.exists())
        self.assertTrue(keep_root.exists())
        self.assertTrue(keep_cat.exists())
        self.assertTrue(note.exists())
        self.assertTrue((self.clips / "Funny").is_dir())

    def test_max_clips_keeps_newest_and_handles_collisions(self) -> None:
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

        # Both rules together: age removal and max-count both apply.
        extra = self._clip("e.mp4", 0.5, now)
        removed = maintenance.enforce_retention(
            {"retention_days": 5, "max_clips": 2}, self.clips, now=now
        )
        self.assertIn(middle, removed)
        self.assertNotIn(newest, removed)
        self.assertNotIn(extra, removed)
        self.assertFalse(middle.exists())
        self.assertTrue(newest.exists())
        self.assertTrue(extra.exists())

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
        except OSError:
            self.skipTest("symlinks are not available")
        removed = maintenance.enforce_retention(
            {"retention_days": 1, "max_clips": 1}, self.clips, now=now
        )
        self.assertEqual(removed, [])
        self.assertTrue(outside.exists())
        self.assertTrue(link.is_symlink())

    def test_cleanup_stale_temp_files(self) -> None:
        now = time.time()
        old_tmp = self._clip(".trim-old.mp4", 0, now)
        old_tmp2 = self._clip("Funny/.merge-old.mp4", 0, now)
        fresh_tmp = self._clip(".frame-fresh.jpg", 0, now)
        old_real = self._clip(".trim-not-ours.txt", 0, now)
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"outside")
        link = self.clips / ".frame-link.jpg"
        try:
            link.symlink_to(outside)
        except OSError:
            pass
        old_stamp = now - 7200
        for target in (old_tmp, old_tmp2, old_real):
            os.utime(target, (old_stamp, old_stamp))
        removed = maintenance.cleanup_stale_temp_files(
            self.clips, max_age_seconds=3600, now=now
        )
        self.assertEqual(set(removed), {old_tmp, old_tmp2, old_real})
        self.assertFalse(old_tmp.exists())
        self.assertFalse(old_tmp2.exists())
        self.assertFalse(old_real.exists())
        self.assertTrue(fresh_tmp.exists())
        self.assertTrue(outside.exists())
        if link.is_symlink():
            self.assertTrue(link.is_symlink())

    def test_library_usage_counts_clips_and_sizes(self) -> None:
        now = time.time()
        self._clip("one.mp4", 1, now, b"a" * 12)
        self._clip("Funny/two.mkv", 1, now, b"b" * 8)
        self._clip("note.txt", 1, now, b"ignored")
        usage = maintenance.library_usage(self.clips)
        self.assertEqual(usage["clips"], 2)
        self.assertEqual(usage["total_size"], 20)
        self.assertGreaterEqual(usage["free_bytes"], 0)

    def test_disk_space_warning(self) -> None:
        usage = SimpleNamespace(
            total=100 * 1024**3,
            used=95 * 1024**3,
            free=5 * 1024**3,
        )
        with patch.object(maintenance, "disk_space", return_value=usage):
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
        with patch.object(maintenance, "disk_space", return_value=None):
            self.assertIsNone(
                maintenance.disk_space_warning(
                    {"min_free_space_gb": 10}, self.clips
                )
            )

    def test_config_storage_fields(self) -> None:
        cfg = config.normalize_config({})
        self.assertEqual(cfg["retention_days"], 0)
        self.assertEqual(cfg["max_clips"], 0)
        self.assertEqual(cfg["min_free_space_gb"], 1)
        normalized = config.normalize_config(
            {
                "retention_days": "99999",
                "max_clips": -4,
                "min_free_space_gb": 4,
            }
        )
        self.assertEqual(normalized["retention_days"], 3650)
        self.assertEqual(normalized["max_clips"], 0)
        self.assertEqual(normalized["min_free_space_gb"], 4)
        for key in ("retention_days", "max_clips", "min_free_space_gb"):
            self.assertNotIn(key, config.RESTART_KEYS)


if __name__ == "__main__":
    unittest.main()
