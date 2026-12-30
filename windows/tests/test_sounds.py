from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from clippiz_win import sounds


class SoundTests(unittest.TestCase):
    def test_builtin_sounds_exist(self) -> None:
        for name in ("chime", "pop", "success"):
            path = sounds.sound_path(name)
            self.assertIsNotNone(path, name)
            self.assertTrue(path.is_file(), name)
            self.assertEqual(path.suffix, ".wav")

    def test_off_and_custom(self) -> None:
        self.assertIsNone(sounds.sound_path("off"))
        self.assertIsNone(sounds.sound_path("custom", ""))
        with tempfile.TemporaryDirectory() as tmp:
            custom = Path(tmp) / "sound.mp3"
            custom.write_bytes(b"not really audio")
            self.assertEqual(sounds.sound_path("custom", str(custom)), custom)
            self.assertIsNone(sounds.sound_path("custom", str(Path(tmp) / "missing.mp3")))


if __name__ == "__main__":
    unittest.main()
