"""Tests for reversible clip trash storage."""
from __future__ import annotations

import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

from clippiz import trash  # noqa: E402


class TrashTests(unittest.TestCase):
    def setUp(self) -> None:
        (PROJECT / "tests" / "tmp").mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="trash_", dir=PROJECT / "tests" / "tmp"))
        self.clips = self.root / "clips"
        self.clips.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_move_list_restore_and_empty(self) -> None:
        category = self.clips / "Funny"
        category.mkdir()
        clip = category / "clip.mp4"
        clip.write_bytes(b"video-bytes")
        entry = trash.move_clip_to_trash(clip, clips_dir=self.clips, now=1234.0)
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertFalse(clip.exists())
        self.assertEqual(entry["original"], "Funny/clip.mp4")
        listed = trash.list_trash(self.clips)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]["id"], entry["id"])
        restored = trash.restore_trash_entry(entry["id"], clips_dir=self.clips)
        self.assertEqual(restored, clip)
        self.assertEqual(clip.read_bytes(), b"video-bytes")
        self.assertEqual(trash.list_trash(self.clips), [])
        # Trash again and empty permanently.
        entry2 = trash.move_clip_to_trash(clip, clips_dir=self.clips)
        assert entry2 is not None
        self.assertEqual(trash.empty_trash(self.clips), 1)
        self.assertFalse(clip.exists())
        self.assertEqual(trash.list_trash(self.clips), [])

    def test_restore_collision_uses_suffix_and_symlinks_rejected(self) -> None:
        clip = self.clips / "clip.mp4"
        clip.write_bytes(b"old")
        entry = trash.move_clip_to_trash(clip, clips_dir=self.clips)
        assert entry is not None
        clip.write_bytes(b"new")
        restored = trash.restore_trash_entry(entry["id"], clips_dir=self.clips)
        self.assertEqual(restored.name, "clip (2).mp4")
        self.assertEqual(restored.read_bytes(), b"old")
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"outside")
        link = self.clips / "link.mp4"
        link.symlink_to(outside)
        self.assertIsNone(trash.move_clip_to_trash(link, clips_dir=self.clips))
        self.assertTrue(outside.exists())
        self.assertEqual(trash.manifest_path(self.clips).stat().st_mode & 0o777, 0o600)

    def test_restore_all_restores_entries(self) -> None:
        one = self.clips / "one.mp4"
        two = self.clips / "two.mp4"
        one.write_bytes(b"1")
        two.write_bytes(b"2")
        trash.move_clip_to_trash(one, clips_dir=self.clips)
        trash.move_clip_to_trash(two, clips_dir=self.clips)
        restored = trash.restore_all(self.clips)
        self.assertEqual(set(restored), {one, two})
        self.assertTrue(one.is_file())
        self.assertTrue(two.is_file())
        self.assertEqual(trash.list_trash(self.clips), [])

    def test_prune_trash_expires_old_entries(self) -> None:
        old = self.clips / "old.mp4"
        new = self.clips / "new.mp4"
        old.write_bytes(b"old")
        new.write_bytes(b"new")
        trash.move_clip_to_trash(old, clips_dir=self.clips, now=1000.0)
        trash.move_clip_to_trash(new, clips_dir=self.clips, now=1000.0 + 20 * 86400)
        removed = trash.prune_trash(30, clips_dir=self.clips, now=1000.0 + 35 * 86400)
        self.assertEqual(removed, 1)
        remaining = trash.list_trash(self.clips)
        self.assertEqual([e["original"] for e in remaining], ["new.mp4"])

    def test_missing_manifest_entries_are_skipped(self) -> None:
        clip = self.clips / "clip.mp4"
        clip.write_bytes(b"x")
        entry = trash.move_clip_to_trash(clip, clips_dir=self.clips)
        assert entry is not None
        (trash.trash_dir(self.clips) / entry["stored"]).unlink()
        self.assertEqual(trash.list_trash(self.clips), [])
        self.assertIsNone(trash.restore_trash_entry(entry["id"], clips_dir=self.clips))


if __name__ == "__main__":
    unittest.main()
