"""Tests for atomic no-replace clip moves and renames."""

from __future__ import annotations

import shutil
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

from clippiz import safe_fs  # noqa: E402

TESTS_TMP = PROJECT / "tests" / "tmp"


class SafeFsTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="safe_fs_", dir=TESTS_TMP))

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_move_no_replace_suffixes_and_symlinked_dir_refusal(self) -> None:
        src_dir = self.root / "src"
        dst_dir = self.root / "dst"
        src_dir.mkdir()
        dst_dir.mkdir()
        first = dst_dir / "clip.mp4"
        first.write_bytes(b"first")
        source = src_dir / "clip.mp4"
        source.write_bytes(b"second")
        moved = safe_fs.move_no_replace(source, dst_dir)
        self.assertEqual(moved.name, "clip (2).mp4")
        self.assertEqual(moved.read_bytes(), b"second")
        self.assertEqual(first.read_bytes(), b"first")
        self.assertFalse(source.exists())

        outside = self.root / "outside"
        outside.mkdir()
        link = self.root / "linkdir"
        link.symlink_to(outside, target_is_directory=True)
        another = src_dir / "clip.mp4"
        another.write_bytes(b"third")
        with self.assertRaises(OSError):
            safe_fs.move_no_replace(another, link)
        self.assertTrue(another.exists())
        self.assertFalse((outside / "clip.mp4").exists())

    def test_move_rejects_symlink_source_and_invalid_names(self) -> None:
        target = self.root / "target.mp4"
        target.write_bytes(b"target")
        link = self.root / "link.mp4"
        link.symlink_to(target)
        dest = self.root / "dest"
        dest.mkdir()
        with self.assertRaises(ValueError):
            safe_fs.move_no_replace(link, dest)
        self.assertTrue(link.is_symlink())
        self.assertEqual(target.read_bytes(), b"target")

        regular = self.root / "regular.mp4"
        regular.write_bytes(b"regular")
        for bad in ("../escape.mp4", "a/b.mp4", "bad\x00name.mp4", ""):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    safe_fs.move_no_replace(regular, dest, bad)
        self.assertTrue(regular.exists())

    def test_rename_no_replace_never_overwrites(self) -> None:
        source = self.root / "old.mp4"
        existing = self.root / "taken.mp4"
        source.write_bytes(b"old")
        existing.write_bytes(b"taken")
        with self.assertRaises(FileExistsError):
            safe_fs.rename_no_replace(source, "taken.mp4")
        self.assertEqual(source.read_bytes(), b"old")
        self.assertEqual(existing.read_bytes(), b"taken")

        renamed = safe_fs.rename_no_replace(source, "new.mp4")
        self.assertEqual(renamed, self.root / "new.mp4")
        self.assertFalse(source.exists())
        self.assertEqual(renamed.read_bytes(), b"old")
        self.assertEqual(existing.read_bytes(), b"taken")

        # Symlink destination is not followed or overwritten.
        victim = self.root / "victim.txt"
        victim.write_text("victim", encoding="utf-8")
        link = self.root / "link.mp4"
        link.symlink_to(victim)
        with self.assertRaises(FileExistsError):
            safe_fs.rename_no_replace(renamed, "link.mp4")
        self.assertTrue(link.is_symlink())
        self.assertEqual(victim.read_text(encoding="utf-8"), "victim")


if __name__ == "__main__":
    unittest.main()
