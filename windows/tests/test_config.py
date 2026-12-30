from __future__ import annotations

import json
import os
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
        self.assertEqual(invalid["buffer_seconds"], 2)
        self.assertEqual(invalid["capture_fps"], 240)
        self.assertEqual(invalid["capture_bitrate_kbps"], 500)

        bad_hotkey = config.normalize_config({"hotkey": "not a hotkey"})
        self.assertEqual(bad_hotkey["hotkey"], "Ctrl+Shift+S")

        self.assertEqual(cfg["gallery_search"], "")
        self.assertEqual(cfg["gallery_sort"], "newest")
        self.assertEqual(cfg["gallery_filter"], "__all__")
        self.assertEqual(cfg["gallery_view_mode"], "grid")
        self.assertEqual(cfg["retention_days"], 0)
        self.assertEqual(cfg["max_clips"], 0)
        self.assertEqual(cfg["min_free_space_gb"], 1)

        gallery = config.normalize_config(
            {
                "gallery_search": "  clutch " + "x" * 300,
                "gallery_sort": "name_desc",
                "gallery_filter": "__favorites__",
                "retention_days": "99999",
                "max_clips": -4,
                "min_free_space_gb": 4,
            }
        )
        self.assertEqual(len(gallery["gallery_search"]), 200)
        self.assertTrue(gallery["gallery_search"].startswith("clutch"))
        self.assertEqual(gallery["gallery_sort"], "name_desc")
        self.assertEqual(gallery["gallery_filter"], "__favorites__")
        self.assertEqual(
            config.normalize_config({"gallery_view_mode": " Compact "})[
                "gallery_view_mode"
            ],
            "compact",
        )
        self.assertEqual(
            config.normalize_config({"gallery_view_mode": "mosaic"})[
                "gallery_view_mode"
            ],
            "grid",
        )
        self.assertEqual(gallery["retention_days"], 3650)
        self.assertEqual(gallery["max_clips"], 0)
        self.assertEqual(gallery["min_free_space_gb"], 4)
        bad_gallery = config.normalize_config(
            {
                "gallery_search": 42,
                "gallery_sort": "nonsense",
                "gallery_filter": "__secret__",
            }
        )
        self.assertEqual(bad_gallery["gallery_search"], "")
        self.assertEqual(bad_gallery["gallery_sort"], "newest")
        self.assertEqual(bad_gallery["gallery_filter"], "__all__")
        category_filter = config.normalize_config(
            {"gallery_filter": "  Funny  "}
        )
        self.assertEqual(category_filter["gallery_filter"], "Funny")

        defaults = config.normalize_config({})
        self.assertTrue(defaults["player_hotkeys_enabled"])
        self.assertEqual(defaults["player_volume"], 100)
        self.assertFalse(defaults["player_muted"])
        self.assertEqual(defaults["player_width"], 1000)
        self.assertEqual(defaults["player_height"], 680)
        self.assertFalse(defaults["player_fullscreen"])
        for action, key in config.PLAYER_HOTKEY_DEFAULTS.items():
            self.assertEqual(defaults[f"player_hotkey_{action}"], key)
        self.assertEqual(config.validate_player_hotkey("space"), "Space")
        self.assertEqual(config.validate_player_hotkey("p"), "P")
        self.assertEqual(config.validate_player_hotkey("Disabled"), "None")
        with self.assertRaises(ValueError):
            config.validate_player_hotkey("NotAKey")
        player_cfg = config.normalize_config(
            {
                "player_hotkeys_enabled": "no",
                "player_hotkey_play_pause": "p",
                "player_hotkey_skip_back": "None",
                "player_hotkey_skip_forward": "NotAKey",
                "player_volume": 150,
                "player_muted": "yes",
                "player_width": 99999,
                "player_height": "bad",
                "player_fullscreen": "true",
            }
        )
        self.assertFalse(player_cfg["player_hotkeys_enabled"])
        self.assertEqual(player_cfg["player_hotkey_play_pause"], "P")
        self.assertEqual(player_cfg["player_hotkey_skip_back"], "None")
        self.assertEqual(
            player_cfg["player_hotkey_skip_forward"],
            config.PLAYER_HOTKEY_DEFAULTS["skip_forward"],
        )
        self.assertEqual(player_cfg["player_volume"], 100)
        self.assertTrue(player_cfg["player_muted"])
        self.assertEqual(player_cfg["player_width"], config.PLAYER_MAX_WIDTH)
        self.assertEqual(player_cfg["player_height"], 680)
        self.assertTrue(player_cfg["player_fullscreen"])
        clamped = config.normalize_config(
            {"player_volume": -20, "player_width": 10, "player_height": 1}
        )
        self.assertEqual(clamped["player_volume"], 0)
        self.assertEqual(clamped["player_width"], config.PLAYER_MIN_WIDTH)
        self.assertEqual(clamped["player_height"], config.PLAYER_MIN_HEIGHT)
        self.assertEqual(cfg["capture_mode"], "fullscreen")
        self.assertEqual(cfg["capture_window_id"], 0)
        self.assertEqual(cfg["capture_window_title"], "")
        capture_cfg = config.normalize_config(
            {
                "capture_mode": " Window ",
                "capture_window_id": "12345",
                "capture_window_title": "  " + "T" * 600 + "  ",
            }
        )
        self.assertEqual(capture_cfg["capture_mode"], "window")
        self.assertEqual(capture_cfg["capture_window_id"], 12345)
        self.assertEqual(len(capture_cfg["capture_window_title"]), 512)
        bad_capture = config.normalize_config(
            {
                "capture_mode": "monitor",
                "capture_window_id": -5,
                "capture_window_title": 42,
            }
        )
        self.assertEqual(bad_capture["capture_mode"], "fullscreen")
        self.assertEqual(bad_capture["capture_window_id"], 0)
        self.assertEqual(bad_capture["capture_window_title"], "")

    def test_invalid_utf8_config_recovers_to_defaults(self) -> None:
        path = self.dir / "config.json"
        path.write_bytes(b'{"obs_host": "\xff\xfe"}')
        loaded = config.load_config(path)
        self.assertEqual(loaded["obs_host"], "127.0.0.1")
        backups = list(self.dir.glob("config.broken-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertFalse(path.exists())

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
        if os.name == "nt":
            stored = json.loads(path.read_text(encoding="utf-8"))
            self.assertNotIn("obs_password", stored)
            self.assertTrue(stored["obs_password_dpapi"])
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

    @unittest.skipUnless(os.name == "nt", "requires Windows DPAPI")
    def test_legacy_obs_password_is_migrated_on_load(self) -> None:
        path = self.dir / "config.json"
        path.write_text('{"obs_password":"sample-password"}', encoding="utf-8")
        self.assertEqual(config.load_config(path)["obs_password"], "sample-password")
        self.assertNotIn("sample-password", path.read_text(encoding="utf-8"))
        self.assertEqual(config.load_config(path)["obs_password"], "sample-password")

    def test_non_object_json_falls_back(self) -> None:
        path = self.dir / "config.json"
        path.write_text(json.dumps(["not", "a", "dict"]), encoding="utf-8")
        loaded = config.load_config(path)
        self.assertEqual(loaded["obs_host"], "127.0.0.1")

    def test_unsafe_control_and_nul_values_are_sanitized(self) -> None:
        cfg = config.normalize_config(
            {
                "clips_dir": "C:\\Clips\x00evil",
                "obs_path": "C:\\OBS\x00evil.exe",
                "save_sound": "custom",
                "save_sound_file": "C:\\sound\x00.wav",
                "capture_audio_device": "Speakers\x00Device",
                "capture_mic_device": "Mic\x07Device",
                "obs_host": "evil\x00host",
                "capture_window_title": "Game\tWindow\nTitle",
            }
        )
        self.assertEqual(cfg["clips_dir"], "")
        self.assertEqual(cfg["obs_path"], "")
        self.assertEqual(cfg["save_sound_file"], "")
        self.assertEqual(cfg["save_sound"], "chime")
        self.assertEqual(cfg["capture_audio_device"], "")
        self.assertEqual(cfg["capture_mic_device"], "")
        self.assertEqual(cfg["obs_host"], "127.0.0.1")
        self.assertNotIn("\x00", cfg["capture_window_title"])
        self.assertNotIn("\n", cfg["capture_window_title"])
        self.assertIn("Game", cfg["capture_window_title"])
        nul_title = config.normalize_config(
            {"capture_window_title": "Game\x00Window"}
        )
        self.assertEqual(nul_title["capture_window_title"], "")
        too_long_host = config.normalize_config(
            {"obs_host": "a" * 300}
        )
        self.assertEqual(too_long_host["obs_host"], "127.0.0.1")



if __name__ == "__main__":
    unittest.main()
