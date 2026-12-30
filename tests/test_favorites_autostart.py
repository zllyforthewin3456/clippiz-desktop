"""Tests for favorites persistence, autostart entries, gallery state, and notifications."""

from __future__ import annotations

import importlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

from clippiz import autostart, config, daemon, favorites, gallery, paths  # noqa: E402

TESTS_TMP = PROJECT / "tests" / "tmp"


class FavoritesAndAutostartTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="quick_wins_", dir=TESTS_TMP))
        self._old_root = os.environ.get("CLIPPIZ_ROOT")
        self._old_xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["CLIPPIZ_ROOT"] = str(self.root)
        os.environ["XDG_CONFIG_HOME"] = str(self.root / "xdg-config")
        importlib.reload(paths)
        paths.ensure_dirs()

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

    def test_favorites_roundtrip_and_pruning(self) -> None:
        clip = paths.CLIPS_DIR / "Funny" / "Replay.mp4"
        clip.parent.mkdir(parents=True, exist_ok=True)
        clip.write_bytes(b"clip")
        key = favorites.clip_key(clip)
        self.assertEqual(key, "Funny/Replay.mp4")
        self.assertEqual(favorites.load_favorites(), set())
        self.assertTrue(favorites.save_favorites({key, "missing.mp4"}))
        self.assertEqual(favorites.load_favorites(), {key, "missing.mp4"})
        self.assertEqual(favorites.prune_missing(favorites.load_favorites()), {key})
        self.assertEqual(favorites.FAVORITES_FILE.stat().st_mode & 0o777, 0o600)
        favorites.save_favorites({"../escape.mp4", key})
        self.assertEqual(favorites.load_favorites(), {key})
        favorites.FAVORITES_FILE.write_text("{not json", encoding="utf-8")
        self.assertEqual(favorites.load_favorites(), set())

    def test_clip_filename_normalization(self) -> None:
        self.assertEqual(
            gallery.normalize_clip_filename("  clutch  ", "Replay.mp4"),
            "clutch.mp4",
        )
        self.assertEqual(
            gallery.normalize_clip_filename("clutch.MKV", "Replay.mp4"),
            "clutch.MKV",
        )
        for bad in ("", "..", ".hidden", "a/b.mp4", "a\\b.mp4", "bad\x00.mp4", "x.txt", "x" * 241, 5):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    gallery.normalize_clip_filename(bad, "Replay.mp4")

    def test_autostart_entry(self) -> None:
        target = autostart.autostart_file()
        self.assertEqual(target, self.root / "xdg-config" / "autostart" / "clippiz-arch-desktops.desktop")
        self.assertFalse(autostart.is_enabled())
        entry = self.root / "dir with spaces" / "clippiz"
        ok, msg = autostart.apply_autostart(True, entry)
        self.assertTrue(ok, msg)
        self.assertTrue(autostart.is_enabled())
        text = target.read_text(encoding="utf-8")
        self.assertIn('Exec="', text)
        self.assertIn('" gui --minimized', text)
        self.assertIn("Name=Clippiz (Arch Desktops) Tray", text)
        self.assertEqual(target.stat().st_mode & 0o777, 0o644)
        ok, msg = autostart.apply_autostart(False)
        self.assertTrue(ok, msg)
        self.assertFalse(target.exists())
        # Disabling an already absent entry is idempotent.
        ok, _msg = autostart.apply_autostart(False)
        self.assertTrue(ok)
        # Paths with newline/control characters are rejected rather than
        # injecting extra desktop-entry lines.
        bad_entry = self.root / "bad\nExec=evil" / "clippiz"
        ok, msg = autostart.apply_autostart(True, bad_entry)
        self.assertFalse(ok)
        self.assertIn("control", msg.lower())
        self.assertFalse(target.exists())

    def test_config_gallery_and_autostart_fields(self) -> None:
        cfg = config.normalize_config({})
        self.assertEqual(cfg["gallery_search"], "")
        self.assertEqual(cfg["gallery_sort"], "newest")
        self.assertEqual(cfg["gallery_filter"], "__all__")
        self.assertFalse(cfg["autostart_tray"])
        for key in ("gallery_search", "gallery_sort", "gallery_filter", "autostart_tray"):
            self.assertNotIn(key, config.RESTART_KEYS)
        normalized = config.normalize_config(
            {
                "gallery_search": "  clutch " + "x" * 300,
                "gallery_sort": "name_asc",
                "gallery_filter": "__favorites__",
                "autostart_tray": "yes",
            }
        )
        self.assertEqual(len(normalized["gallery_search"]), 200)
        self.assertTrue(normalized["gallery_search"].startswith("clutch"))
        self.assertEqual(normalized["gallery_sort"], "name_asc")
        self.assertEqual(normalized["gallery_filter"], "__favorites__")
        self.assertTrue(normalized["autostart_tray"])
        bad = config.normalize_config(
            {
                "gallery_search": 42,
                "gallery_sort": "nonsense",
                "gallery_filter": "__secret__",
                "autostart_tray": "off",
            }
        )
        self.assertEqual(bad["gallery_search"], "")
        self.assertEqual(bad["gallery_sort"], "newest")
        self.assertEqual(bad["gallery_filter"], "__all__")
        self.assertFalse(bad["autostart_tray"])
        saved = config.save_config(normalized)
        loaded = config.load_config()
        self.assertEqual(saved["gallery_sort"], loaded["gallery_sort"])
        recent = config.normalize_config({"gallery_filter": "__recent__"})
        self.assertEqual(recent["gallery_filter"], "__recent__")
        for mode in ("longest", "shortest"):
            self.assertEqual(
                config.normalize_config({"gallery_sort": mode})["gallery_sort"],
                mode,
            )

    def test_notification_args_and_cli_minimized_parser(self) -> None:
        args = daemon._clip_notification_args(
            "/usr/bin/notify-send", Path("/tmp/Clip.mp4"), size=" · 1.0 MB"
        )
        self.assertIn("-A", args)
        self.assertIn("default=Open clip", args)
        self.assertIn("Clip saved", args)
        error_args = daemon._clip_notification_args(
            "/usr/bin/notify-send", Path("/tmp/Clip.mp4"), error="boom"
        )
        self.assertIn("Clippiz — clip not saved", error_args)
        self.assertIn("boom", error_args)

        from clippiz import cli

        parser = cli.build_parser()
        parsed = parser.parse_args(["--minimized"])
        self.assertTrue(parsed.minimized)
        parsed_gui = parser.parse_args(["gui", "--minimized"])
        self.assertTrue(parsed_gui.minimized)
        self.assertFalse(parser.parse_args(["gui"]).minimized)

    def test_notification_action_opens_clip(self) -> None:
        import time

        clip = self.root / "clip.mp4"
        clip.write_bytes(b"clip")
        bin_dir = self.root / "stub-bin"
        bin_dir.mkdir()
        marker = self.root / "opened.txt"
        notify = bin_dir / "notify-send"
        notify.write_text(
            "#!/bin/sh\n"
            "printf 'default\\n'\n"
            "exit 0\n",
            encoding="utf-8",
        )
        notify.chmod(0o755)
        opener = bin_dir / "xdg-open"
        opener.write_text(
            "#!/bin/sh\n"
            f"printf '%s' \"$1\" > {marker}\n",
            encoding="utf-8",
        )
        opener.chmod(0o755)
        old_path = os.environ.get("PATH", "")
        os.environ["PATH"] = str(bin_dir) + os.pathsep + old_path
        try:
            daemon.notify_clip(clip)
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and not marker.exists():
                time.sleep(0.02)
            self.assertTrue(marker.exists(), "notification action did not open clip")
            self.assertEqual(marker.read_text(encoding="utf-8"), str(clip))
        finally:
            os.environ["PATH"] = old_path


if __name__ == "__main__":
    unittest.main()
