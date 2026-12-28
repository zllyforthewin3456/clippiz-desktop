from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path

from clippiz_win import favorites


class FavoritesTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clips = self.root / "clips"
        self.clips.mkdir()
        self.favorites_path = self.root / "favorites.json"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_roundtrip_validation_and_pruning(self) -> None:
        clip = self.clips / "Funny" / "Replay.mp4"
        clip.parent.mkdir(parents=True)
        clip.write_bytes(b"clip")
        key = favorites.clip_key(clip, self.clips)
        self.assertEqual(key, "Funny/Replay.mp4")
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"outside")
        self.assertEqual(favorites.clip_key(outside, self.clips), "")
        self.assertEqual(favorites.load_favorites(self.favorites_path), set())
        self.assertTrue(
            favorites.save_favorites(
                {key, "missing.mp4", "../escape.mp4", "/abs.mp4", 5},
                self.favorites_path,
            )
        )
        loaded = favorites.load_favorites(self.favorites_path)
        self.assertEqual(loaded, {key, "missing.mp4"})
        self.assertEqual(favorites.prune_missing(loaded, self.clips), {key})
        if os.name != "nt":
            self.assertEqual(
                self.favorites_path.stat().st_mode & 0o777, 0o600
            )
        self.favorites_path.write_text("{not json", encoding="utf-8")
        self.assertEqual(favorites.load_favorites(self.favorites_path), set())
        self.favorites_path.write_text('["bad\\u0000key", 4]', encoding="utf-8")
        self.assertEqual(favorites.load_favorites(self.favorites_path), set())

    def test_prune_ignores_symlinks_and_folders(self) -> None:
        folder = self.clips / "Folder.mp4"
        folder.mkdir()
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"x")
        keys = {"Folder.mp4"}
        link = self.clips / "link.mp4"
        try:
            link.symlink_to(outside)
            keys.add("link.mp4")
        except (OSError, NotImplementedError):
            pass
        self.assertEqual(favorites.prune_missing(keys, self.clips), set())


if __name__ == "__main__":
    unittest.main()
