from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from clippiz_win import maintenance, trash


class TrashTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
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

    def test_empty_trash_and_restore_fallback_and_missing_entries(self) -> None:
        category = self.clips / "Funny"
        category.mkdir()
        clip = category / "Clip.mp4"
        clip.write_bytes(b"clip")
        entry = trash.move_clip_to_trash(clip, clips_dir=self.clips)
        assert entry is not None
        # Original category folder disappeared -> restore at clips root.
        category.rmdir()
        restored = trash.restore_trash_entry(entry["id"], clips_dir=self.clips)
        self.assertEqual(restored, self.clips / "Clip.mp4")
        self.assertTrue(restored.is_file())

        # Empty trash removes files and clears manifest.
        clip2 = self.clips / "One.mp4"
        clip2.write_bytes(b"one")
        clip3 = self.clips / "Two.mp4"
        clip3.write_bytes(b"two")
        trash.move_clip_to_trash(clip2, clips_dir=self.clips)
        trash.move_clip_to_trash(clip3, clips_dir=self.clips)
        self.assertEqual(trash.empty_trash(self.clips), 2)
        self.assertEqual(trash.list_trash(self.clips), [])

        # Missing ids / stored files restore to None.
        self.assertIsNone(
            trash.restore_trash_entry("missing-id", clips_dir=self.clips)
        )
        clip4 = self.clips / "Gone.mp4"
        clip4.write_bytes(b"gone")
        entry4 = trash.move_clip_to_trash(clip4, clips_dir=self.clips)
        assert entry4 is not None
        (trash.trash_dir(self.clips) / entry4["stored"]).unlink()
        self.assertIsNone(
            trash.restore_trash_entry(entry4["id"], clips_dir=self.clips)
        )
        self.assertEqual(trash.list_trash(self.clips), [])
        self.assertIsNone(
            trash.move_clip_to_trash(self.clips, clips_dir=self.clips)
        )

    def test_manifest_validation_rollback_and_save_failure(self) -> None:
        manifest = trash.manifest_path(self.clips)
        manifest.parent.mkdir(parents=True, exist_ok=True)
        manifest.write_text("{ not json", encoding="utf-8")
        self.assertEqual(trash.list_trash(self.clips), [])
        manifest.write_text(
            json.dumps(
                [
                    "garbage",
                    {"id": "x", "original": "../escape.mp4", "stored": "x.mp4"},
                    {"id": "y", "original": "/abs.mp4", "stored": "y.mp4"},
                    {"id": "z", "original": "ok.mp4", "stored": "../z.mp4"},
                    {"id": "badtime", "original": "a.mp4", "stored": "a.mp4", "deleted_at": "bad", "size": "x"},
                ]
            ),
            encoding="utf-8",
        )
        stored_dir = trash.trash_dir(self.clips)
        stored_dir.mkdir(parents=True, exist_ok=True)
        (stored_dir / "a.mp4").write_bytes(b"a")
        entries = trash.list_trash(self.clips)
        # Invalid path entries are ignored; bad numeric fields are normalized.
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["id"], "badtime")
        self.assertEqual(entries[0]["deleted_at"], 0.0)
        self.assertEqual(entries[0]["size"], 0)

        manifest.unlink()
        clip = self.clips / "Rollback.mp4"
        clip.write_bytes(b"rollback")
        with mock.patch.object(trash, "_save_manifest", return_value=False):
            self.assertIsNone(
                trash.move_clip_to_trash(clip, clips_dir=self.clips)
            )
        # The source is restored when the manifest cannot be saved.
        self.assertTrue(clip.is_file())
        self.assertEqual(clip.read_bytes(), b"rollback")

        # Save manifest failure returns False and does not raise.
        with mock.patch.object(trash, "tempfile") as fake_temp:
            fake_temp.mkstemp.side_effect = OSError("disk full")
            self.assertFalse(trash._save_manifest([], self.clips))

    def test_prune_keeps_fresh_and_handles_errors(self) -> None:
        fresh = self.clips / "Fresh.mp4"
        fresh.write_bytes(b"fresh")
        old = self.clips / "Old.mp4"
        old.write_bytes(b"old")
        trash.move_clip_to_trash(fresh, clips_dir=self.clips, now=130000.0)
        trash.move_clip_to_trash(old, clips_dir=self.clips, now=10.0)
        removed = trash.prune_trash(
            1.0, clips_dir=self.clips, now=130600.0
        )
        self.assertEqual(removed, 1)
        remaining = trash.list_trash(self.clips)
        self.assertEqual(len(remaining), 1)
        self.assertEqual(remaining[0]["original"], "Fresh.mp4")
        self.assertEqual(
            trash.prune_trash("bad", clips_dir=self.clips, now=1000.0), 0
        )
        self.assertEqual(
            trash.prune_trash(1.0, clips_dir=self.root / "missing"), 0
        )
        with mock.patch.object(trash, "_save_manifest", return_value=False):
            # Manifest save errors are tolerated.
            trash.prune_trash(0.0, clips_dir=self.clips, now=0.0)


if __name__ == "__main__":
    unittest.main()
