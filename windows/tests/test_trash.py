from __future__ import annotations

import os
import tempfile
import time
import unittest
from pathlib import Path

from clippiz_win import maintenance, trash


class TrashTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clips = self.root / "clips"
        self.clips.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_move_list_restore_roundtrip(self) -> None:
        category = self.clips / "Funny"
        category.mkdir()
        clip = category / "Replay.mp4"
        clip.write_bytes(b"video-bytes")
        entry = trash.move_clip_to_trash(clip, clips_dir=self.clips, now=1000.0)
        self.assertIsNotNone(entry)
        assert entry is not None
        self.assertFalse(clip.exists())
        self.assertEqual(entry["original"], "Funny/Replay.mp4")
        entries = trash.list_trash(self.clips)
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["size"], len(b"video-bytes"))
        restored = trash.restore_trash_entry(entry["id"], clips_dir=self.clips)
        self.assertEqual(restored, clip)
        self.assertEqual(clip.read_bytes(), b"video-bytes")
        self.assertEqual(trash.list_trash(self.clips), [])

    def test_restore_collision_uses_suffix_and_restore_all(self) -> None:
        first = self.clips / "Replay.mp4"
        first.write_bytes(b"one")
        self.assertIsNotNone(
            trash.move_clip_to_trash(first, clips_dir=self.clips, now=1.0)
        )
        second = self.clips / "Replay.mp4"
        second.write_bytes(b"two")
        self.assertIsNotNone(
            trash.move_clip_to_trash(second, clips_dir=self.clips, now=2.0)
        )
        restored = trash.restore_all(self.clips)
        self.assertEqual(len(restored), 2)
        names = sorted(path.name for path in restored)
        self.assertEqual(names, ["Replay (2).mp4", "Replay.mp4"])
        self.assertEqual(
            sorted(p.read_bytes() for p in self.clips.glob("Replay*.mp4")),
            [b"one", b"two"],
        )

    def test_rejects_outside_hidden_and_symlinks(self) -> None:
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"outside")
        self.assertIsNone(
            trash.move_clip_to_trash(outside, clips_dir=self.clips)
        )
        hidden = self.clips / ".hidden.mp4"
        hidden.write_bytes(b"hidden")
        self.assertIsNone(
            trash.move_clip_to_trash(hidden, clips_dir=self.clips)
        )
        if os.name != "nt":
            link = self.clips / "link.mp4"
            try:
                link.symlink_to(outside)
            except (OSError, NotImplementedError):
                return
            self.assertIsNone(
                trash.move_clip_to_trash(link, clips_dir=self.clips)
            )

    def test_prune_and_safe_cleanup(self) -> None:
        clip = self.clips / "Old.mp4"
        clip.write_bytes(b"old")
        trash.move_clip_to_trash(clip, clips_dir=self.clips, now=100.0)
        self.assertEqual(
            trash.prune_trash(30.0, clips_dir=self.clips, now=100.0 + 31 * 86400),
            1,
        )
        self.assertEqual(trash.list_trash(self.clips), [])
        stale = self.clips / ".trim-abc.mp4"
        stale.write_bytes(b"stale")
        old_time = time.time() - 7200
        os.utime(stale, (old_time, old_time))
        keep = self.clips / ".merge-fresh.mp4"
        keep.write_bytes(b"fresh")
        counts = maintenance.safe_cleanup(self.clips)
        self.assertEqual(counts["temp_files"], 1)
        self.assertFalse(stale.exists())
        self.assertTrue(keep.exists())


if __name__ == "__main__":
    unittest.main()
