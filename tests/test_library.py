"""Unit tests for clip categories, clip-saved sounds, and related config."""

from __future__ import annotations

import os
import pwd
import shlex
import shutil
import sys
import tempfile
import time
import unittest
import wave
from datetime import datetime, timedelta
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))
TESTS_TMP = PROJECT / "tests" / "tmp"

from clippiz import categories, config, gallery, gsr, sounds  # noqa: E402


class CategoryTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="categories_", dir=TESTS_TMP))
        self.clips = self.root / "clips"
        self.clips.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_validate_category_name(self) -> None:
        self.assertEqual(categories.validate_category_name("  Funny  "), "Funny")
        self.assertEqual(categories.validate_category_name("Valorant clips"), "Valorant clips")
        for bad in ("", "  ", ".", "..", ".hidden", "a/b", "a\\b", "bad\x00name", "x" * 49):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    categories.validate_category_name(bad)

    def test_create_list_move_and_collision_behavior(self) -> None:
        (self.clips / "one.mp4").write_bytes(b"1")
        (self.clips / "two.mp4").write_bytes(b"2")
        self.assertEqual(categories.list_categories(self.clips), [])

        self.assertEqual(categories.create_category("  Funny  ", self.clips), "Funny")
        self.assertTrue((self.clips / "Funny").is_dir())
        with self.assertRaises(FileExistsError):
            categories.create_category("Funny", self.clips)
        self.assertEqual(
            [c.name for c in gallery.scan_clips(self.clips)], ["two.mp4", "one.mp4"]
        )

        moved = categories.move_clip(self.clips / "one.mp4", "Funny", self.clips)
        self.assertEqual(moved, self.clips / "Funny" / "one.mp4")
        self.assertTrue(moved.is_file())
        self.assertFalse((self.clips / "one.mp4").exists())

        # Moving another file with the same name must not overwrite the first.
        (self.clips / "one.mp4").write_bytes(b"new-one")
        moved2 = categories.move_clip(self.clips / "one.mp4", "Funny", self.clips)
        self.assertEqual(moved2.name, "one (2).mp4")
        self.assertEqual(moved2.read_bytes(), b"new-one")
        self.assertEqual(moved.read_bytes(), b"1")

        scanned = {
            (clip.name, clip.category): clip.path for clip in gallery.scan_clips(self.clips)
        }
        self.assertEqual(scanned[("one.mp4", "Funny")], moved)
        self.assertEqual(scanned[("one (2).mp4", "Funny")], moved2)
        self.assertEqual(scanned[("two.mp4", "")], self.clips / "two.mp4")

        # Moving between categories and back to uncategorized.
        self.assertEqual(categories.create_category("Second", self.clips), "Second")
        self.assertEqual(categories.list_categories(self.clips), ["Funny", "Second"])
        moved3 = categories.move_clip(moved, "Second", self.clips)
        self.assertEqual(moved3, self.clips / "Second" / "one.mp4")
        self.assertFalse((self.clips / "Funny" / "one.mp4").exists())
        # Same category is a no-op.
        self.assertEqual(categories.move_clip(moved3, "Second", self.clips), moved3)
        back = categories.move_clip(moved3, None, self.clips)
        self.assertEqual(back, self.clips / "one.mp4")
        back2 = categories.move_clip(back, "", self.clips)
        self.assertEqual(back2, back)

        with self.assertRaises(FileNotFoundError):
            categories.move_clip(back, "Missing", self.clips)
        with self.assertRaises(ValueError):
            categories.move_clip(back, "../outside", self.clips)
        with self.assertRaises(FileNotFoundError):
            categories.move_clip(self.clips / "missing.mp4", "Funny", self.clips)

    def test_rename_and_delete_category(self) -> None:
        self.assertEqual(categories.create_category("Original", self.clips), "Original")
        (self.clips / "Original" / "clip.mp4").write_bytes(b"categorized")
        self.assertEqual(
            categories.rename_category("Original", "  Renamed  ", self.clips), "Renamed"
        )
        self.assertEqual(categories.list_categories(self.clips), ["Renamed"])
        self.assertFalse((self.clips / "Original").exists())
        self.assertEqual(
            (self.clips / "Renamed" / "clip.mp4").read_bytes(), b"categorized"
        )
        self.assertEqual(
            categories.rename_category("Renamed", "Renamed", self.clips), "Renamed"
        )
        categories.create_category("Other", self.clips)
        with self.assertRaises(FileExistsError):
            categories.rename_category("Renamed", "Other", self.clips)
        with self.assertRaises(FileNotFoundError):
            categories.rename_category("Missing", "Whatever", self.clips)
        with self.assertRaises(ValueError):
            categories.rename_category("Renamed", "../escape", self.clips)

        # Deleting a non-empty category moves clips to Uncategorized without loss;
        # an existing root clip with the same name is not overwritten.
        (self.clips / "clip.mp4").write_bytes(b"uncategorized")
        moved = categories.delete_category("Renamed", self.clips)
        self.assertEqual(len(moved), 1)
        self.assertEqual(moved[0].parent, self.clips)
        self.assertEqual(moved[0].name, "clip (2).mp4")
        self.assertEqual(moved[0].read_bytes(), b"categorized")
        self.assertEqual((self.clips / "clip.mp4").read_bytes(), b"uncategorized")
        self.assertFalse((self.clips / "Renamed").exists())
        self.assertEqual(categories.list_categories(self.clips), ["Other"])

        # Empty categories delete cleanly; missing categories fail.
        empty = categories.delete_category("Other", self.clips)
        self.assertEqual(empty, [])
        self.assertFalse((self.clips / "Other").exists())
        with self.assertRaises(FileNotFoundError):
            categories.delete_category("Other", self.clips)

        # Non-file entries are refused instead of recursively deleted.
        categories.create_category("Weird", self.clips)
        (self.clips / "Weird" / "nested").mkdir()
        with self.assertRaises(ValueError):
            categories.delete_category("Weird", self.clips)
        self.assertTrue((self.clips / "Weird").is_dir())


    def test_import_clip_copies_safely_without_overwrite(self) -> None:
        source = self.root / "external.mp4"
        source.write_bytes(b"external-video")
        categories.create_category("Imports", self.clips)
        first = categories.import_clip(source, "Imports", self.clips)
        self.assertEqual(first, self.clips / "Imports" / "external.mp4")
        self.assertEqual(first.read_bytes(), b"external-video")
        self.assertTrue(source.exists(), "import must copy, not move, the source")
        second = categories.import_clip(source, "Imports", self.clips)
        self.assertEqual(second.name, "external (2).mp4")
        self.assertEqual(second.read_bytes(), b"external-video")
        self.assertEqual(first.stat().st_mode & 0o777, 0o600)
        bad_ext = self.root / "notes.txt"
        bad_ext.write_text("no", encoding="utf-8")
        with self.assertRaises(ValueError):
            categories.import_clip(bad_ext, None, self.clips)
        with self.assertRaises(FileNotFoundError):
            categories.import_clip(source, "Missing", self.clips)
        link = self.root / "linked.mp4"
        link.symlink_to(source)
        with self.assertRaises(ValueError):
            categories.import_clip(link, None, self.clips)

    def test_delete_category_map_tracks_collision_renames(self) -> None:
        categories.create_category("Mapped", self.clips)
        old = self.clips / "Mapped" / "clip.mp4"
        old.write_bytes(b"mapped-content")
        (self.clips / "clip.mp4").write_bytes(b"existing-root")
        mapping = categories.delete_category_with_map("Mapped", self.clips)
        moved = self.clips / "clip (2).mp4"
        self.assertEqual(mapping, {old: moved})
        self.assertEqual(moved.read_bytes(), b"mapped-content")
        self.assertEqual((self.clips / "clip.mp4").read_bytes(), b"existing-root")
        self.assertEqual(categories.list_categories(self.clips), [])

    def test_prune_empty_categories(self) -> None:
        categories.create_category("Empty", self.clips)
        categories.create_category("Keep", self.clips)
        (self.clips / "Keep" / "clip.mp4").write_bytes(b"x")
        outside = self.root / "outside"
        outside.mkdir()
        (self.clips / "Linked").symlink_to(outside, target_is_directory=True)
        removed = categories.prune_empty_categories(self.clips)
        self.assertEqual(removed, ["Empty"])
        self.assertFalse((self.clips / "Empty").exists())
        self.assertTrue((self.clips / "Keep").is_dir())
        self.assertTrue((self.clips / "Linked").is_symlink())

    def test_prune_stale_category_meta(self) -> None:
        meta_path = self.root / "config" / "category_meta.json"
        categories.create_category("Keep", self.clips)
        self.assertTrue(categories.set_category_meta("Keep", "green", "game", meta_path))
        self.assertTrue(categories.set_category_meta("Gone", "red", "flag", meta_path))
        self.assertEqual(
            categories.load_category_meta(meta_path)["Gone"],
            {"color": "red", "icon": "flag"},
        )
        removed = categories.prune_category_meta(clips_dir=self.clips, meta_path=meta_path)
        self.assertEqual(removed, ["Gone"])
        meta = categories.load_category_meta(meta_path)
        self.assertIn("Keep", meta)
        self.assertNotIn("Gone", meta)
        # Second call is a no-op and keeps the existing file content untouched.
        before = meta_path.read_text(encoding="utf-8")
        self.assertEqual(categories.prune_category_meta(clips_dir=self.clips, meta_path=meta_path), [])
        self.assertEqual(meta_path.read_text(encoding="utf-8"), before)

    def test_category_style_metadata(self) -> None:
        meta_path = self.root / "config" / "category_meta.json"
        self.assertEqual(categories.load_category_meta(meta_path), {})
        self.assertEqual(
            categories.category_style({}, "Funny"),
            (categories.DEFAULT_CATEGORY_COLOR, categories.DEFAULT_CATEGORY_ICON),
        )
        self.assertTrue(categories.set_category_meta("Funny", "green", "game", meta_path))
        self.assertTrue(meta_path.is_file())
        self.assertEqual(meta_path.stat().st_mode & 0o777, 0o600)
        meta = categories.load_category_meta(meta_path)
        self.assertEqual(meta["Funny"], {"color": "green", "icon": "game"})
        self.assertEqual(categories.category_style(meta, "Funny"), ("green", "game"))
        self.assertEqual(
            categories.category_icon_name("game"), "applications-games-symbolic"
        )
        self.assertEqual(categories.category_icon_name("missing"), "folder-symbolic")

        with self.assertRaises(ValueError):
            categories.set_category_meta("Funny", "url(javascript:1)", "game", meta_path)
        with self.assertRaises(ValueError):
            categories.set_category_meta("Funny", "green", "not-an-icon", meta_path)
        with self.assertRaises(ValueError):
            categories.set_category_meta("../escape", "green", "game", meta_path)

        # Rename moves the style; delete removes it.
        self.assertTrue(categories.rename_category_meta("Funny", "Hilarious", meta_path))
        meta = categories.load_category_meta(meta_path)
        self.assertNotIn("Funny", meta)
        self.assertEqual(meta["Hilarious"], {"color": "green", "icon": "game"})
        self.assertTrue(categories.delete_category_meta("Hilarious", meta_path))
        self.assertEqual(categories.load_category_meta(meta_path), {})

        # Invalid JSON/entries are ignored safely.
        meta_path.write_text("{ broken", encoding="utf-8")
        self.assertEqual(categories.load_category_meta(meta_path), {})
        meta_path.write_text(
            '{"../bad": {"color": "green"}, "Good": {"color": "green"},'
            ' "Bad": {"color": "url(x)", "icon": "nope"}, "Empty": {}}',
            encoding="utf-8",
        )
        meta = categories.load_category_meta(meta_path)
        self.assertIn("Good", meta)
        self.assertNotIn("../bad", meta)
        self.assertNotIn("Bad", meta)
        self.assertNotIn("Empty", meta)

        # Clearing style removes the category entry.
        meta_path.unlink()
        categories.set_category_meta("Funny", "red", "star", meta_path)
        categories.set_category_meta("Funny", "", "", meta_path)
        self.assertEqual(categories.load_category_meta(meta_path), {})


class SoundTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="sounds_", dir=TESTS_TMP))

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_sound_config_and_samples(self) -> None:
        self.assertEqual(config.DEFAULTS["save_sound"], "chime")
        self.assertEqual(config.normalize_config({})["save_sound"], "chime")
        self.assertEqual(
            config.normalize_config({"save_sound": "pop"})["save_sound"], "pop"
        )
        self.assertEqual(
            config.normalize_config({"save_sound": "nope"})["save_sound"], "chime"
        )
        self.assertIn("custom", config.SAVE_SOUND_CHOICES)
        custom_cfg = config.normalize_config(
            {"save_sound": "custom", "save_sound_file": " /tmp/sound.mp3 "}
        )
        self.assertEqual(custom_cfg["save_sound"], "custom")
        self.assertEqual(custom_cfg["save_sound_file"], "/tmp/sound.mp3")
        self.assertEqual(
            config.normalize_config({"save_sound_file": 42})["save_sound_file"], ""
        )
        self.assertNotIn("save_sound", config.RESTART_KEYS)
        self.assertNotIn("save_sound_file", config.RESTART_KEYS)
        self.assertIn("fps", config.RESTART_KEYS)
        self.assertEqual(
            set(sounds.SOUND_LABELS), set(config.SAVE_SOUND_CHOICES)
        )
        self.assertIsNone(sounds.sound_path("off"))
        for name in ("chime", "pop", "success"):
            path = sounds.sound_path(name)
            self.assertIsNotNone(path)
            self.assertTrue(path.is_file(), path)
            with wave.open(str(path), "rb") as wav:
                self.assertEqual(wav.getnchannels(), 1)
                self.assertEqual(wav.getsampwidth(), 2)
                self.assertEqual(wav.getframerate(), 44100)
                self.assertGreater(wav.getnframes(), 1000)
        self.assertIsNone(sounds.sound_path("missing"))

    def test_play_save_sound_uses_available_player(self) -> None:
        stub = self.root / "bin"
        stub.mkdir()
        marker = self.root / "played.log"
        script = stub / "pw-play"
        script.write_text(
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >> " + shlex.quote(str(marker)) + "\n",
            encoding="utf-8",
        )
        script.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": str(stub)}), mock.patch.object(
            sounds, "SOUND_ENABLED", True
        ):
            self.assertFalse(sounds.play_save_sound("off"))
            self.assertTrue(sounds.play_save_sound("chime"))
            deadline = time.monotonic() + 3.0
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(marker.exists(), "stub player was not invoked")
            self.assertIn("chime.wav", marker.read_text(encoding="utf-8"))
        with mock.patch.object(sounds, "SOUND_ENABLED", False):
            self.assertIsNone(sounds.sound_command("chime"))

    def test_custom_mp3_sound_file(self) -> None:
        mp3 = self.root / "my clip sound.mp3"
        mp3.write_bytes(b"ID3 fake mp3 data")
        resolved = str(mp3.resolve())
        self.assertEqual(sounds.validate_custom_sound_file(str(mp3)), resolved)
        self.assertEqual(sounds.validate_custom_sound_file("  " + str(mp3) + "  "), resolved)

        txt = self.root / "not-audio.txt"
        txt.write_text("x", encoding="utf-8")
        with self.assertRaises(ValueError):
            sounds.validate_custom_sound_file(str(txt))
        with self.assertRaises(ValueError):
            sounds.validate_custom_sound_file(str(self.root / "missing.mp3"))
        with self.assertRaises(ValueError):
            sounds.validate_custom_sound_file("")
        self.assertIsNone(sounds.sound_path("custom"))
        self.assertIsNone(sounds.sound_path("custom", str(self.root / "missing.mp3")))
        self.assertEqual(sounds.sound_path("custom", str(mp3)), mp3)

        stub = self.root / "bin"
        stub.mkdir()
        marker = self.root / "custom_played.log"
        ffplay = stub / "ffplay"
        ffplay.write_text(
            "#!/bin/sh\nprintf '%s\\n' \"$*\" >> " + shlex.quote(str(marker)) + "\n",
            encoding="utf-8",
        )
        ffplay.chmod(0o755)
        # A pw-play exists too; custom files must prefer ffplay for MP3 support.
        pw_play = stub / "pw-play"
        pw_play.write_text("#!/bin/sh\nexit 99\n", encoding="utf-8")
        pw_play.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": str(stub)}), mock.patch.object(
            sounds, "SOUND_ENABLED", True
        ):
            command = sounds.sound_command("custom", str(mp3))
            self.assertIsNotNone(command)
            self.assertEqual(command[0], str(ffplay))
            self.assertIn(str(mp3), command)
            self.assertIn("-nodisp", command)
            self.assertTrue(sounds.play_save_sound("custom", str(mp3)))
            deadline = time.monotonic() + 3.0
            while not marker.exists() and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertTrue(marker.exists(), "custom sound player was not invoked")
            self.assertIn("my clip sound.mp3", marker.read_text(encoding="utf-8"))


class KmsPermissionTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="kms_perm_", dir=TESTS_TMP))
        self.target = self.root / "gsr-kms-server"
        self.target.write_bytes(b"fake kms server")
        self.stub = self.root / "bin"
        self.stub.mkdir()
        self.marker = self.root / "cap_granted"

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_capability_detection_and_grant_flow(self) -> None:
        getcap = self.stub / "getcap"
        getcap.write_text(
            "#!/bin/sh\n"
            f"if [ -f {shlex.quote(str(self.marker))} ]; then "
            "echo \"$1 cap_sys_admin=ep\"; fi\n",
            encoding="utf-8",
        )
        getcap.chmod(0o755)
        pkexec = self.stub / "pkexec"
        pkexec.write_text(
            "#!/bin/sh\n"
            f": > {shlex.quote(str(self.marker))}\n"
            "exit 0\n",
            encoding="utf-8",
        )
        pkexec.chmod(0o755)
        setcap = self.stub / "setcap"
        setcap.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        setcap.chmod(0o755)

        with mock.patch.dict(os.environ, {"PATH": str(self.stub)}):
            self.assertFalse(gsr.kms_server_has_capability(self.target))
            ok, message = gsr.grant_kms_server_capability(self.target)
            self.assertTrue(ok, message)
            self.assertIn("granted", message.lower())
            self.assertTrue(gsr.kms_server_has_capability(self.target))
            again, again_msg = gsr.grant_kms_server_capability(self.target)
            self.assertTrue(again)
            self.assertIn("already", again_msg.lower())

        # Missing tools produce a helpful manual command.
        empty = self.root / "empty-bin"
        empty.mkdir()
        self.marker.unlink()
        with mock.patch.dict(os.environ, {"PATH": str(empty)}):
            self.assertFalse(gsr.kms_server_has_capability(self.target))
            ok, message = gsr.grant_kms_server_capability(self.target)
            self.assertFalse(ok)
            self.assertIn("sudo setcap cap_sys_admin+ep", message)

    def _write_faillock_stub(self, failures: int, latest: datetime) -> None:
        user = pwd.getpwuid(os.getuid()).pw_name
        stamp = latest.strftime("%Y-%m-%d %H:%M:%S")
        script = self.stub / "faillock"
        script.write_text(
            "#!/bin/sh\n"
            "printf '%s\\n' "
            "'Login           Failures    Latest failure         From' "
            f"'{user}                 {failures}       {stamp}    polkit-1'\n",
            encoding="utf-8",
        )
        script.chmod(0o755)

    def test_faillock_lockout_blocks_pkexec_and_reports_unlock_time(self) -> None:
        getcap = self.stub / "getcap"
        getcap.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        getcap.chmod(0o755)
        ran = self.root / "pkexec_ran"
        pkexec = self.stub / "pkexec"
        pkexec.write_text(
            f"#!/bin/sh\n: > {shlex.quote(str(ran))}\nexit 0\n", encoding="utf-8"
        )
        pkexec.chmod(0o755)
        setcap = self.stub / "setcap"
        setcap.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        setcap.chmod(0o755)
        self._write_faillock_stub(3, datetime.now() - timedelta(seconds=10))
        with mock.patch.dict(os.environ, {"PATH": str(self.stub)}), mock.patch.object(
            gsr, "_faillock_setting", side_effect=lambda key, default: default
        ):
            status = gsr.faillock_lockout_status()
            self.assertIsNotNone(status)
            assert status is not None
            self.assertEqual(status["failures"], 3)
            self.assertEqual(status["source"], "polkit-1")
            self.assertGreater(status["remaining"], 0)
            ok, message = gsr.grant_kms_server_capability(self.target)
        self.assertFalse(ok)
        self.assertIn("temporarily locked by PAM faillock", message)
        self.assertIn("sudo faillock --user", message)
        self.assertFalse(ran.exists(), "pkexec must not run while account is locked")

    def test_faillock_lockout_expires_after_unlock_time(self) -> None:
        self._write_faillock_stub(3, datetime.now() - timedelta(seconds=601))
        with mock.patch.dict(os.environ, {"PATH": str(self.stub)}), mock.patch.object(
            gsr, "_faillock_setting", side_effect=lambda key, default: default
        ):
            self.assertIsNone(gsr.faillock_lockout_status())

    def test_failed_authentication_explains_password_and_manual_fallback(self) -> None:
        getcap = self.stub / "getcap"
        getcap.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        getcap.chmod(0o755)
        pkexec = self.stub / "pkexec"
        pkexec.write_text(
            "#!/bin/sh\necho 'Error executing command as another user: Request dismissed' >&2\nexit 126\n",
            encoding="utf-8",
        )
        pkexec.chmod(0o755)
        setcap = self.stub / "setcap"
        setcap.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        setcap.chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": str(self.stub)}):
            ok, message = gsr.grant_kms_server_capability(self.target)
        self.assertFalse(ok)
        self.assertIn("own Linux account password", message)
        self.assertIn("not the root password", message)
        self.assertIn("sudo setcap cap_sys_admin+ep", message)


if __name__ == "__main__":
    unittest.main()
