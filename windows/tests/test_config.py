from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from clippiz_win import config


class ConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_defaults_and_normalization(self) -> None:
        cfg = config.normalize_config({})
        self.assertEqual(cfg["capture_engine"], "builtin")
        self.assertEqual(cfg["buffer_seconds"], 60)
        self.assertEqual(cfg["capture_fps"], 60)
        self.assertEqual(cfg["capture_bitrate_kbps"], 12000)
        self.assertEqual(cfg["capture_audio_device"], "")
        self.assertEqual(cfg["capture_mic_device"], "")
        self.assertEqual(cfg["obs_host"], "127.0.0.1")
        self.assertEqual(cfg["obs_port"], 4455)
        self.assertEqual(cfg["hotkey"], "Ctrl+Shift+S")
        self.assertEqual(cfg["save_sound"], "chime")
        self.assertTrue(cfg["auto_categorize"])
        self.assertFalse(cfg["start_with_windows"])
        self.assertFalse(
            config.normalize_config({"auto_categorize": "no"})[
                "auto_categorize"
            ]
        )

        raw = {
            "capture_engine": " OBS ",
            "buffer_seconds": "120",
            "capture_fps": 30,
            "capture_bitrate_kbps": 9000,
            "capture_audio_device": '  "Speakers (Realtek)"  ',
            "capture_mic_device": "Microphone",
            "obs_host": "  localhost  ",
            "obs_port": "99999",
            "obs_password": 123,
            "auto_launch_obs": "no",
            "start_with_windows": "yes",
            "obs_path": "  C:\\Tools\\obs64.exe ",
            "clips_dir": "  D:\\Clips ",
            "hotkey": "shift+ctrl+alt+f9",
            "save_sound": "custom",
            "save_sound_file": "",
        }
        cfg = config.normalize_config(raw)
        self.assertEqual(cfg["capture_engine"], "obs")
        self.assertEqual(cfg["buffer_seconds"], 120)
        self.assertEqual(cfg["capture_fps"], 30)
        self.assertEqual(cfg["capture_bitrate_kbps"], 9000)
        self.assertEqual(cfg["capture_audio_device"], "Speakers (Realtek)")
        self.assertEqual(cfg["capture_mic_device"], "Microphone")
        self.assertEqual(cfg["obs_host"], "localhost")
        self.assertEqual(cfg["obs_port"], 4455)
        self.assertEqual(cfg["obs_password"], "")
        self.assertFalse(cfg["auto_launch_obs"])
        self.assertTrue(cfg["start_with_windows"])
        self.assertEqual(cfg["obs_path"], "C:\\Tools\\obs64.exe")
        self.assertEqual(cfg["clips_dir"], "D:\\Clips")
        self.assertEqual(cfg["hotkey"], "Ctrl+Alt+Shift+F9")
        # custom without a file falls back to the default built-in sound
        self.assertEqual(cfg["save_sound"], "chime")

        invalid = config.normalize_config(
            {
                "capture_engine": "bogus",
                "buffer_seconds": 1,
                "capture_fps": 999,
                "capture_bitrate_kbps": 10,
            }
        )
        self.assertEqual(invalid["capture_engine"], "builtin")
        self.assertEqual(invalid["buffer_seconds"], 60)
        self.assertEqual(invalid["capture_fps"], 60)
        self.assertEqual(invalid["capture_bitrate_kbps"], 12000)

        bad_hotkey = config.normalize_config({"hotkey": "not a hotkey"})
        self.assertEqual(bad_hotkey["hotkey"], "Ctrl+Shift+S")

    def test_save_load_and_corrupt_backup(self) -> None:
        path = self.dir / "config.json"
        saved = config.save_config(
            {
                "obs_host": "192.168.1.10",
                "obs_port": 4466,
                "obs_password": "secret",
                "clips_dir": str(self.dir / "clips"),
                "hotkey": "Ctrl+Alt+F10",
                "save_sound": "pop",
            },
            path,
        )
        self.assertEqual(saved["obs_port"], 4466)
        loaded = config.load_config(path)
        self.assertEqual(loaded["obs_host"], "192.168.1.10")
        self.assertEqual(loaded["obs_password"], "secret")
        self.assertEqual(loaded["hotkey"], "Ctrl+Alt+F10")
        self.assertEqual(loaded["save_sound"], "pop")

        path.write_text("{not valid json", encoding="utf-8")
        loaded = config.load_config(path)
        self.assertEqual(loaded["hotkey"], "Ctrl+Shift+S")
        backups = list(self.dir.glob("config.broken-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertFalse(path.exists())

    def test_non_object_json_falls_back(self) -> None:
        path = self.dir / "config.json"
        path.write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")
        loaded = config.load_config(path)
        self.assertEqual(loaded["obs_host"], "127.0.0.1")


if __name__ == "__main__":
    unittest.main()
