"""Unit tests for config, gsr command building and niri hotkey integration.

Every test runs against a throwaway CLIPPIZ_ROOT inside tests/tmp, so
nothing in the real app folders or the real ~/.config/niri is touched.
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

from clippiz import config, gsr, niri, paths  # noqa: E402

TESTS_TMP = PROJECT / "tests" / "tmp"


class IsolatedCase(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.tmp_root = Path(
            tempfile.mkdtemp(prefix=f"{self.__class__.__name__}_", dir=TESTS_TMP)
        )
        self._old_root = os.environ.get("CLIPPIZ_ROOT")
        self._old_xdg = os.environ.get("XDG_CONFIG_HOME")
        os.environ["CLIPPIZ_ROOT"] = str(self.tmp_root)
        os.environ["XDG_CONFIG_HOME"] = str(self.tmp_root / "xdg-config")
        importlib.reload(paths)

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
        shutil.rmtree(self.tmp_root, ignore_errors=True)


class ConfigTests(IsolatedCase):
    def test_root_is_isolated_but_entrypoint_stays_real(self) -> None:
        self.assertEqual(paths.ROOT, self.tmp_root.resolve())
        self.assertEqual(paths.ENTRYPOINT, PROJECT.resolve() / "clippiz")
        self.assertTrue(paths.CONFIG_FILE.is_relative_to(self.tmp_root))
        self.assertTrue(paths.GSR_BIN.is_relative_to(self.tmp_root))

    def test_first_load_creates_defaults(self) -> None:
        cfg = config.load_config()
        self.assertTrue(paths.CONFIG_FILE.exists())
        self.assertEqual(cfg["hotkey"], "Mod+Shift+S")
        self.assertEqual(cfg["capture_source"], "auto")
        self.assertEqual(cfg["encoder"], "gpu")
        self.assertEqual(cfg["codec"], "h264")
        self.assertEqual(cfg["rate_mode"], "cbr")
        self.assertEqual(cfg["bitrate_kbps"], 20000)
        self.assertEqual(cfg["audio_output"], True)
        self.assertEqual(cfg["audio_mic"], False)
        self.assertEqual(cfg["audio_output_device"], "default_output")
        self.assertEqual(cfg["audio_input_device"], "default_input")

    def test_config_load_and_save_skip_clip_tree_tightening(self) -> None:
        with patch.object(paths, "tighten_runtime_data") as tighten:
            cfg = config.normalize_config({})
            config.save_config(cfg)
            config.load_config()
            tighten.assert_not_called()
            paths.ensure_dirs()
            self.assertEqual(tighten.call_count, 1)

    def test_private_runtime_paths_get_restricted_modes(self) -> None:
        paths.ensure_dirs()
        for directory in (paths.CONFIG_DIR, paths.LOG_DIR, paths.RUN_DIR):
            directory.chmod(0o755)
        for file_path in (
            paths.CONFIG_FILE,
            paths.PORTAL_TOKEN_FILE,
            paths.DAEMON_LOG,
            paths.GSR_LOG,
        ):
            file_path.write_text("sensitive", encoding="utf-8")
            file_path.chmod(0o644)

        paths.ensure_dirs()

        for directory in (paths.CONFIG_DIR, paths.LOG_DIR, paths.RUN_DIR):
            with self.subTest(directory=directory):
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        for file_path in (
            paths.CONFIG_FILE,
            paths.PORTAL_TOKEN_FILE,
            paths.DAEMON_LOG,
            paths.GSR_LOG,
        ):
            with self.subTest(file_path=file_path):
                self.assertEqual(file_path.stat().st_mode & 0o777, 0o600)

    def test_clip_cache_and_thumbnail_data_is_private(self) -> None:
        paths.ensure_dirs()
        private_dirs = (
            paths.CLIPS_DIR,
            paths.CACHE_DIR,
            paths.THUMB_DIR,
            paths.XDG_CACHE_DIR,
            paths.INTEGRATIONS_DIR,
        )
        for directory in private_dirs:
            directory.chmod(0o755)
        category = paths.CLIPS_DIR / "Funny"
        category.mkdir()
        clip_root = paths.CLIPS_DIR / "clip.mp4"
        clip_root.write_bytes(b"root")
        clip_category = category / "cat.mkv"
        clip_category.write_bytes(b"category")
        note = paths.CLIPS_DIR / "note.txt"
        note.write_text("unrelated", encoding="utf-8")
        thumb = paths.THUMB_DIR / "thumb.jpg"
        thumb.write_bytes(b"jpg")
        share_dir = paths.CACHE_DIR / "share"
        share_dir.mkdir()
        shared = share_dir / "shared.mp4"
        shared.write_bytes(b"mp4")
        for file_path in (clip_root, clip_category, note, thumb, shared):
            file_path.chmod(0o644)

        outside = self.tmp_root / "outside.mp4"
        outside.write_bytes(b"outside")
        outside.chmod(0o644)
        link = paths.CLIPS_DIR / "link.mp4"
        link.symlink_to(outside)

        paths.ensure_dirs()

        for directory in private_dirs:
            with self.subTest(directory=directory):
                self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        for file_path in (clip_root, clip_category, thumb, shared):
            with self.subTest(file_path=file_path):
                self.assertEqual(file_path.stat().st_mode & 0o777, 0o600)
        # Unrelated files and symlink targets are not touched.
        self.assertEqual(note.stat().st_mode & 0o777, 0o644)
        self.assertEqual(outside.stat().st_mode & 0o777, 0o644)
        self.assertTrue(link.is_symlink())

    def test_portal_token_prepare_and_ready(self) -> None:
        paths.ensure_dirs()
        self.assertFalse(paths.portal_token_ready("fullscreen"))
        self.assertFalse(paths.portal_token_ready("window"))

        paths.PORTAL_TOKEN_FILE.write_bytes(b"portal-token-for-monitor")
        self.assertTrue(paths.portal_token_ready("fullscreen"))
        self.assertFalse(paths.portal_token_ready("window"))
        paths.WINDOW_PORTAL_TOKEN_FILE.write_bytes(b"portal-token-for-window")
        self.assertTrue(paths.portal_token_ready("window"))

        # Empty and oversized leftovers are invalid and cleaned up.
        paths.PORTAL_TOKEN_FILE.write_bytes(b"")
        paths.WINDOW_PORTAL_TOKEN_FILE.write_bytes(b"x" * 1024)
        removed = paths.prepare_portal_tokens()
        self.assertEqual(set(removed), {paths.PORTAL_TOKEN_FILE, paths.WINDOW_PORTAL_TOKEN_FILE})
        self.assertFalse(paths.PORTAL_TOKEN_FILE.exists())
        self.assertFalse(paths.WINDOW_PORTAL_TOKEN_FILE.exists())

        # A user-provided symlink must never be followed or leftover.
        outside = self.tmp_root / "outside-token"
        outside.write_bytes(b"do-not-touch")
        paths.PORTAL_TOKEN_FILE.symlink_to(outside)
        removed = paths.prepare_portal_tokens()
        self.assertIn(paths.PORTAL_TOKEN_FILE, removed)
        self.assertFalse(paths.PORTAL_TOKEN_FILE.exists())
        self.assertEqual(outside.read_bytes(), b"do-not-touch")

        # ensure_dirs() invokes the cleanup too, while keeping valid tokens.
        paths.WINDOW_PORTAL_TOKEN_FILE.write_bytes(b"valid-token")
        empty = paths.PORTAL_TOKEN_FILE
        empty.write_bytes(b"")
        paths.ensure_dirs()
        self.assertFalse(empty.exists())
        self.assertTrue(paths.portal_token_ready("window"))

    def test_system_package_paths_override(self) -> None:
        old_entry = os.environ.get("CLIPPIZ_ENTRYPOINT")
        old_vendor = os.environ.get("CLIPPIZ_VENDOR_PACKAGE")
        try:
            os.environ["CLIPPIZ_ENTRYPOINT"] = "/usr/bin/clippiz"
            os.environ["CLIPPIZ_VENDOR_PACKAGE"] = "1"
            importlib.reload(paths)
            self.assertEqual(str(paths.ENTRYPOINT), "/usr/bin/clippiz")
            self.assertTrue(
                str(paths.GSR_BIN).endswith("vendor/usr/bin/gpu-screen-recorder")
            )
            self.assertFalse(str(paths.GSR_BIN).startswith(str(self.tmp_root)))
        finally:
            if old_entry is None:
                os.environ.pop("CLIPPIZ_ENTRYPOINT", None)
            else:
                os.environ["CLIPPIZ_ENTRYPOINT"] = old_entry
            if old_vendor is None:
                os.environ.pop("CLIPPIZ_VENDOR_PACKAGE", None)
            else:
                os.environ["CLIPPIZ_VENDOR_PACKAGE"] = old_vendor
            importlib.reload(paths)

    def test_restore_backup_config_validates_and_restores(self) -> None:
        cfg = config.load_config()
        cfg["player_volume"] = 33
        config.save_config(cfg)
        cfg["player_volume"] = 44
        config.save_config(cfg)
        restored = config.restore_backup_config()
        self.assertEqual(restored["player_volume"], 33)
        self.assertEqual(config.load_config()["player_volume"], 33)
        self.assertEqual(json.loads((paths.CONFIG_DIR / "config.json.bak").read_text())["player_volume"], 44)
        (paths.CONFIG_DIR / "config.json.bak").write_text("{broken", encoding="utf-8")
        with self.assertRaises(ValueError):
            config.restore_backup_config()
        (paths.CONFIG_DIR / "config.json.bak").unlink()
        with self.assertRaises(FileNotFoundError):
            config.restore_backup_config()

    def test_config_save_creates_private_previous_backup(self) -> None:
        cfg = config.load_config()
        self.assertFalse((paths.CONFIG_DIR / "config.json.bak").exists())
        cfg["player_volume"] = 33
        config.save_config(cfg)
        backup = paths.CONFIG_DIR / "config.json.bak"
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        old = json.loads(backup.read_text(encoding="utf-8"))
        self.assertEqual(old["player_volume"], 100)
        ctx = config.load_config()
        ctx["player_volume"] = 44
        config.save_config(ctx)
        previous = json.loads(backup.read_text(encoding="utf-8"))
        self.assertEqual(previous["player_volume"], 33)
        paths.ensure_dirs()
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)

    def test_update_config_merges_atomically(self) -> None:
        cfg = config.load_config()
        updated = config.update_config(player_volume=55, player_muted=True)
        self.assertEqual(updated["player_volume"], 55)
        self.assertIs(updated["player_muted"], True)
        self.assertEqual(updated["hotkey"], cfg["hotkey"])
        updated = config.update_config(player_volume=150)
        self.assertEqual(updated["player_volume"], 100)
        self.assertIs(config.load_config()["player_muted"], True)
        self.assertEqual(config.update_config()["player_volume"], 100)

    def test_save_load_roundtrip_and_normalization(self) -> None:
        cfg = config.load_config()
        cfg.update(
            {
                "hotkey": "Alt+F9",
                "buffer_seconds": 45,
                "fps": 30,
                "encoder": "cpu",
                "codec": "av1",  # cpu must force h264
                "quality": "ultra",
                "rate_mode": "auto",
                "bitrate_kbps": 12000,
                "audio_mic": True,
                "cursor": False,
            }
        )
        saved = config.save_config(cfg)
        self.assertEqual(saved["codec"], "h264")
        loaded = config.load_config()
        self.assertEqual(loaded["hotkey"], "Alt+F9")
        self.assertEqual(loaded["buffer_seconds"], 45)
        self.assertEqual(loaded["encoder"], "cpu")
        self.assertEqual(loaded["codec"], "h264")
        self.assertEqual(loaded["rate_mode"], "auto")
        self.assertTrue(loaded["audio_mic"])
        self.assertFalse(loaded["cursor"])

    def test_invalid_values_are_normalized(self) -> None:
        paths.ensure_dirs()
        paths.CONFIG_FILE.write_text(
            json.dumps(
                {
                    "hotkey": "Mod+Shift",
                    "buffer_seconds": 1,
                    "fps": 999,
                    "capture_source": "nonsense",
                    "encoder": "magic",
                    "codec": "vp9",
                    "quality": "potato",
                    "rate_mode": "vbr",
                    "bitrate_kbps": 1,
                }
            ),
            encoding="utf-8",
        )
        cfg = config.load_config()
        self.assertEqual(cfg["hotkey"], "Mod+Shift+S")
        self.assertEqual(cfg["buffer_seconds"], 2)
        self.assertEqual(cfg["fps"], 240)
        self.assertEqual(cfg["capture_source"], "auto")
        self.assertEqual(cfg["encoder"], "gpu")
        self.assertEqual(cfg["codec"], "h264")
        self.assertEqual(cfg["quality"], "very_high")
        self.assertEqual(cfg["rate_mode"], "cbr")
        self.assertEqual(cfg["bitrate_kbps"], 500)

    def test_non_finite_numeric_config_falls_back_to_defaults(self) -> None:
        paths.ensure_dirs()
        for value in ("1e400", "-1e400", "Infinity", "-Infinity"):
            with self.subTest(value=value):
                paths.CONFIG_FILE.write_text(
                    f'{{"fps": {value}, "buffer_seconds": {value}}}',
                    encoding="utf-8",
                )
                cfg = config.load_config()
                self.assertEqual(cfg["fps"], config.DEFAULTS["fps"])
                self.assertEqual(
                    cfg["buffer_seconds"], config.DEFAULTS["buffer_seconds"]
                )

    def test_corrupt_json_is_backed_up_and_defaults_returned(self) -> None:
        paths.ensure_dirs()
        paths.CONFIG_FILE.write_text("{ definitely not json", encoding="utf-8")
        cfg = config.load_config()
        self.assertEqual(cfg["hotkey"], "Mod+Shift+S")
        backups = list(paths.CONFIG_DIR.glob("config.broken-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertIn("definitely not json", backups[0].read_text(encoding="utf-8"))
        # The live config was repaired.
        self.assertEqual(json.loads(paths.CONFIG_FILE.read_text())["hotkey"], "Mod+Shift+S")

    def test_non_object_json_is_backed_up_and_repaired(self) -> None:
        paths.ensure_dirs()
        paths.CONFIG_FILE.write_text("[1, 2, 3]", encoding="utf-8")
        cfg = config.load_config()
        self.assertEqual(cfg["hotkey"], "Mod+Shift+S")
        backups = list(paths.CONFIG_DIR.glob("config.broken-*.json"))
        self.assertEqual(len(backups), 1)
        self.assertEqual(backups[0].read_text(encoding="utf-8"), "[1, 2, 3]")
        self.assertEqual(json.loads(paths.CONFIG_FILE.read_text())["hotkey"], "Mod+Shift+S")

    def test_corrupt_backups_do_not_collide_within_same_second(self) -> None:
        paths.ensure_dirs()
        with patch("clippiz.config.time.strftime", return_value="20261227-050000"):
            for contents in ("{first broken file", "{second broken file"):
                paths.CONFIG_FILE.write_text(contents, encoding="utf-8")
                config.load_config()
        backups = list(paths.CONFIG_DIR.glob("config.broken-*.json"))
        self.assertEqual(len(backups), 2)
        saved = {p.read_text(encoding="utf-8") for p in backups}
        self.assertEqual(saved, {"{first broken file", "{second broken file"})

    def test_validate_hotkey(self) -> None:
        self.assertEqual(config.validate_hotkey("  Mod+Shift+S "), "Mod+Shift+S")
        self.assertEqual(config.validate_hotkey("Print"), "Print")
        self.assertEqual(config.validate_hotkey("Ctrl+Alt+F9"), "Ctrl+Alt+F9")
        for bad in ("", "   ", "Mod+Shift", "Mod++S", "Mod+Shift+S!", "a b", 42, None):
            with self.assertRaises(ValueError, msg=repr(bad)):
                config.validate_hotkey(bad)

    def test_hotkey_from_key_event_formats_shortcuts(self) -> None:
        self.assertEqual(
            config.hotkey_from_key_event("s", super_key=True, shift=True),
            "Mod+Shift+S",
        )
        self.assertEqual(
            config.hotkey_from_key_event("F10", ctrl=True, alt=True),
            "Ctrl+Alt+F10",
        )
        self.assertEqual(config.hotkey_from_key_event("Print"), "Print")
        self.assertEqual(
            config.hotkey_from_key_event("space", alt=True),
            "Alt+Space",
        )
        self.assertEqual(
            config.hotkey_from_key_event("Print", shift=True), "Shift+Print"
        )
        with self.assertRaises(ValueError):
            config.hotkey_from_key_event("s")
        with self.assertRaises(ValueError):
            config.hotkey_from_key_event("F13")

    def test_audio_device_config_validation(self) -> None:
        cfg = config.normalize_config(
            {
                "audio_output_device": "  alsa_output.pci.monitor  ",
                "audio_input_device": "alsa_input.usb",
            }
        )
        self.assertEqual(cfg["audio_output_device"], "alsa_output.pci.monitor")
        self.assertEqual(cfg["audio_input_device"], "alsa_input.usb")
        for bad in ("", "   ", "\n", "bad\x00name", "-flag", 123, None):
            normalized = config.normalize_config(
                {"audio_output_device": bad, "audio_input_device": bad}
            )
            self.assertEqual(normalized["audio_output_device"], "default_output")
            self.assertEqual(normalized["audio_input_device"], "default_input")
        self.assertIn("audio_output_device", config.RESTART_KEYS)
        self.assertIn("audio_input_device", config.RESTART_KEYS)

    def test_encoder_choice_id(self) -> None:
        self.assertEqual(config.encoder_choice_id({"encoder": "cpu", "codec": "h264"}), "cpu-h264")
        self.assertEqual(config.encoder_choice_id({"encoder": "gpu", "codec": "hevc"}), "gpu-hevc")
        self.assertEqual(config.encoder_choice_id({"encoder": "gpu", "codec": "av1"}), "gpu-av1")
        self.assertEqual(config.encoder_choice_id({"encoder": "gpu", "codec": "h264"}), "gpu-h264")


class GsrCommandTests(IsolatedCase):
    def _cmd(self, **overrides) -> list[str]:
        cfg = config.load_config()
        cfg.update(overrides)
        return gsr.build_command(config.normalize_config(cfg))

    def test_default_portal_command(self) -> None:
        with patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland"}):
            cmd = self._cmd()
        self.assertEqual(cmd[0], str(paths.GSR_BIN))
        joined = " ".join(cmd)
        # Portal capture with restore token keeps clips root-local.
        self.assertIn("-w portal -restore-portal-session yes", joined)
        self.assertIn(f"-o {paths.CLIPS_DIR}", joined)
        self.assertIn("-r 60", joined)
        self.assertIn("-f 60", joined)
        self.assertIn("-replay-storage ram", joined)
        self.assertIn("-encoder gpu -k h264", joined)
        self.assertIn("-bm cbr -q 20000", joined)
        self.assertIn("-a default_output", joined)
        self.assertIn("-ac aac -ab 160", joined)
        self.assertIn("-exclude-metadata yes", joined)
        self.assertIn(f"-ipc {paths.GSR_SOCK}", joined)
        self.assertIn(f"-portal-session-token-filepath {paths.PORTAL_TOKEN_FILE}", joined)
        self.assertIn("-v no", joined)

    def test_cpu_auto_quality_no_audio(self) -> None:
        cmd = self._cmd(
            encoder="cpu",
            codec="av1",  # normalized to h264 for cpu
            rate_mode="auto",
            quality="ultra",
            audio_output=False,
            audio_mic=False,
        )
        joined = " ".join(cmd)
        self.assertIn("-encoder cpu -k h264", joined)
        self.assertIn("-bm auto -q ultra", joined)
        self.assertNotIn(" -a ", joined)
        self.assertNotIn("-ac aac", joined)
        self.assertNotIn("-ab 160", joined)

    def test_mic_only_direct_monitor_and_variable_fps(self) -> None:
        cmd = self._cmd(
            capture_source="monitor:DP-2",
            audio_output=False,
            audio_mic=True,
            fps=120,
            buffer_seconds=90,
            cursor=False,
            codec="hevc",
            bitrate_kbps=30000,
        )
        joined = " ".join(cmd)
        self.assertIn("-w DP-2", joined)
        self.assertNotIn("-restore-portal-session yes", joined)
        self.assertIn("-r 90", joined)
        self.assertIn("-f 120", joined)
        self.assertIn("-cursor no", joined)
        self.assertIn("-k hevc", joined)
        self.assertIn("-q 30000", joined)
        self.assertIn("-a default_input", joined)
        self.assertIn("-ac aac -ab 160", joined)

    @patch.dict(os.environ, {"XDG_SESSION_TYPE": "wayland"})
    def test_screen_source(self) -> None:
        cmd = self._cmd(capture_source="screen")
        self.assertIn("-w screen", " ".join(cmd))
        self.assertTrue(gsr.requires_kms_server(config.normalize_config({"capture_source": "screen"})))
        self.assertTrue(
            gsr.requires_kms_server(
                config.normalize_config({"capture_source": "monitor:HDMI-A-1"})
            )
        )
        self.assertFalse(gsr.requires_kms_server(config.normalize_config({})))
        self.assertFalse(
            gsr.requires_kms_server(
                config.normalize_config(
                    {"capture_mode": "window", "capture_source": "monitor:HDMI-A-1"}
                )
            )
        )

    @patch.dict(os.environ, {"XDG_SESSION_TYPE": "x11"})
    def test_x11_automatic_and_existing_portal_configs_use_screen(self) -> None:
        for source in ("auto", "portal"):
            with self.subTest(source=source):
                cfg = config.normalize_config({"capture_source": source})
                cmd = gsr.build_command(cfg)
                self.assertEqual(cmd[cmd.index("-w") + 1], "screen")
                self.assertNotIn("-restore-portal-session", cmd)
                self.assertFalse(gsr.requires_kms_server(cfg))

    def test_custom_audio_devices(self) -> None:
        cmd = self._cmd(
            audio_mic=True,
            audio_output_device="alsa_output.pci.monitor",
            audio_input_device="alsa_input.usb.mic",
        )
        joined = " ".join(cmd)
        self.assertIn("-a alsa_output.pci.monitor", joined)
        self.assertIn("-a alsa_input.usb.mic", joined)
        self.assertNotIn("-a default_output", joined)
        self.assertNotIn("-a default_input", joined)

    def test_audio_device_parsing_and_options(self) -> None:
        devices = gsr.parse_audio_devices(
            "default_output|Default output\n"
            "default_input|Default input\n"
            "alsa_output.pci.monitor|Monitor of Built-in Audio\n"
            "alsa_input.pci|Built-in Microphone\n"
            "bad line without separator\n"
            " | Empty\n"
        )
        self.assertEqual(
            devices,
            [
                ("default_output", "Default output"),
                ("default_input", "Default input"),
                ("alsa_output.pci.monitor", "Monitor of Built-in Audio"),
                ("alsa_input.pci", "Built-in Microphone"),
            ],
        )
        outputs = gsr.audio_device_options(devices, "output", "custom.out.monitor")
        self.assertEqual(outputs[0][0], "default_output")
        self.assertIn("alsa_output.pci.monitor", [item[0] for item in outputs])
        self.assertNotIn("alsa_input.pci", [item[0] for item in outputs])
        self.assertEqual(outputs[-1], ("custom.out.monitor", "custom.out.monitor (saved / custom)"))
        inputs = gsr.audio_device_options(devices, "input", "default_input")
        self.assertEqual(inputs[0][0], "default_input")
        self.assertIn("alsa_input.pci", [item[0] for item in inputs])
        self.assertNotIn("alsa_output.pci.monitor", [item[0] for item in inputs])
        # Saved device appears once even if listed by gsr.
        listed_inputs = gsr.audio_device_options(devices, "input", "alsa_input.pci")
        self.assertEqual(
            [item[0] for item in listed_inputs].count("alsa_input.pci"), 1
        )


class NiriTests(IsolatedCase):
    def test_include_line_escapes_quotes_and_backslashes(self) -> None:
        old = paths.NIRI_BINDS_FILE
        try:
            paths.NIRI_BINDS_FILE = Path('/tmp/weird "quoted" \\ path/niri-binds.kdl')
            line = niri.include_line()
            self.assertEqual(
                line,
                'include optional=true "/tmp/weird \\"quoted\\" \\\\ path/niri-binds.kdl"',
            )
        finally:
            paths.NIRI_BINDS_FILE = old

    def test_render_and_write_binds(self) -> None:
        rendered = niri.render_binds("Mod+Shift+S")
        self.assertIn("Mod+Shift+S {", rendered)
        self.assertIn(f'spawn "{paths.ENTRYPOINT}" "save";', rendered)
        self.assertIn(str(PROJECT / "clippiz"), rendered)

        target = niri.write_binds("Ctrl+Alt+F9")
        self.assertEqual(target, paths.NIRI_BINDS_FILE)
        text = target.read_text(encoding="utf-8")
        self.assertIn("Ctrl+Alt+F9 {", text)
        self.assertIn('spawn', text)

    def test_is_connected_uses_isolated_xdg_config(self) -> None:
        self.assertFalse(niri.is_connected())
        niri.write_binds("Mod+Shift+S")
        niri_dir = Path(os.environ["XDG_CONFIG_HOME"]) / "niri"
        niri_dir.mkdir(parents=True, exist_ok=True)
        (niri_dir / "config.kdl").write_text(
            'input { }\n' + niri.include_line() + "\n", encoding="utf-8"
        )
        self.assertTrue(niri.is_connected())
        status = niri.status()
        self.assertTrue(status["connected"])
        self.assertEqual(status["binds_file"], str(paths.NIRI_BINDS_FILE))
        self.assertEqual(status["include_line"], f'include optional=true "{paths.NIRI_BINDS_FILE}"')

    def test_remove_include_removes_only_clippiz_line(self) -> None:
        niri.write_binds("Mod+Shift+S")
        niri_dir = Path(os.environ["XDG_CONFIG_HOME"]) / "niri"
        niri_dir.mkdir(parents=True, exist_ok=True)
        cfg = niri_dir / "config.kdl"
        cfg.write_text(
            'input { }\ninclude optional=true "other.kdl"\n' + niri.include_line() + "\n",
            encoding="utf-8",
        )
        with patch("clippiz.niri.shutil.which", return_value=None):
            ok, message = niri.remove_include()
        self.assertTrue(ok, message)
        text = cfg.read_text(encoding="utf-8")
        self.assertNotIn("niri-binds.kdl", text)
        self.assertIn('include optional=true "other.kdl"', text)
        self.assertFalse(niri.is_connected())
        with patch("clippiz.niri.shutil.which", return_value=None):
            ok2, message2 = niri.remove_include()
        self.assertTrue(ok2)
        self.assertIn("not present", message2.lower())

    def test_ensure_include_adds_line_backs_up_and_is_idempotent(self) -> None:
        niri.write_binds("Mod+Shift+S")
        niri_dir = Path(os.environ["XDG_CONFIG_HOME"]) / "niri"
        niri_dir.mkdir(parents=True, exist_ok=True)
        config_file = niri_dir / "config.kdl"
        original = "input {\n    mod-key Super\n}\n"
        config_file.write_text(original, encoding="utf-8")
        with patch("clippiz.niri.shutil.which", return_value=None):
            ok, message = niri.ensure_include()
        self.assertTrue(ok, message)
        self.assertTrue(niri.is_connected())
        updated = config_file.read_text(encoding="utf-8")
        self.assertTrue(updated.startswith(original))
        self.assertIn(niri.include_line(), updated)
        backup = niri_dir / "config.kdl.clippiz-backup"
        self.assertTrue(backup.is_file())
        self.assertEqual(backup.read_text(encoding="utf-8"), original)
        with patch("clippiz.niri.shutil.which", return_value=None):
            ok2, message2 = niri.ensure_include()
        self.assertTrue(ok2)
        self.assertIn("already", message2.lower())
        self.assertEqual(config_file.read_text(encoding="utf-8"), updated)

    def test_ensure_include_missing_config_and_validation_failure_are_safe(self) -> None:
        with patch("clippiz.niri.shutil.which", return_value=None):
            ok, message = niri.ensure_include()
        self.assertFalse(ok)
        self.assertIn("not found", message)

        niri.write_binds("Mod+Shift+S")
        niri_dir = Path(os.environ["XDG_CONFIG_HOME"]) / "niri"
        niri_dir.mkdir(parents=True, exist_ok=True)
        config_file = niri_dir / "config.kdl"
        original = "input { }\n"
        config_file.write_text(original, encoding="utf-8")
        with (
            patch("clippiz.niri.shutil.which", return_value="/usr/bin/niri"),
            patch(
                "clippiz.niri.subprocess.run",
                return_value=SimpleNamespace(returncode=1, stdout="", stderr="bad kdl"),
            ),
        ):
            ok, message = niri.ensure_include()
        self.assertFalse(ok)
        self.assertIn("rejected", message)
        self.assertEqual(config_file.read_text(encoding="utf-8"), original)

    def test_validate_hotkey_with_niri_reports_parser_error_and_cleans_temp(self) -> None:
        seen: list[Path] = []

        def reject(argv, **_kwargs):
            temp_config = Path(argv[-1])
            self.assertTrue(temp_config.exists())
            self.assertIn("Mod+Shift+NoSuch", temp_config.read_text(encoding="utf-8"))
            seen.append(temp_config)
            return SimpleNamespace(
                returncode=1,
                stdout="",
                stderr="invalid key: NoSuch",
            )

        with (
            patch("clippiz.niri.shutil.which", return_value="/usr/bin/niri"),
            patch("clippiz.niri.subprocess.run", side_effect=reject),
        ):
            error = niri.validate_hotkey_with_niri("Mod+Shift+NoSuch")

        self.assertIsNotNone(error)
        self.assertIn("invalid key: NoSuch", error)
        self.assertEqual(len(seen), 1)
        self.assertFalse(seen[0].exists())

    def test_hotkey_conflicts_detected_across_niri_includes(self) -> None:
        niri.write_binds("Ctrl+Alt+F9")
        niri_dir = Path(os.environ["XDG_CONFIG_HOME"]) / "niri"
        niri_dir.mkdir(parents=True, exist_ok=True)
        included = niri_dir / "dms-binds.kdl"
        included.write_text(
            "binds {\n"
            "    Mod+Shift+S { spawn \"foo\"; }\n"
            "    // Mod+Alt+X { spawn \"commented\"; }\n"
            "}\n",
            encoding="utf-8",
        )
        cfg = niri_dir / "config.kdl"
        cfg.write_text(
            "input { }\n"
            + niri.include_line() + "\n"
            + 'include optional=true "dms-binds.kdl"\n'
            + "binds {\n    Mod+Alt+X { spawn \"ignored-comment\"; }\n}\n",
            encoding="utf-8",
        )
        conflicts = niri.find_hotkey_conflicts("Mod+Shift+S")
        self.assertEqual(conflicts, [included.resolve()])
        self.assertEqual(niri.find_hotkey_conflicts("Mod+Alt+X"), [cfg.resolve()])
        self.assertEqual(niri.find_hotkey_conflicts("Ctrl+Alt+F9"), [])
        with patch("clippiz.niri.shutil.which", return_value=None):
            error = niri.validate_hotkey_with_niri("Mod+Shift+S")
        self.assertIsNotNone(error)
        self.assertIn("already bound", error)
        self.assertIn(str(included.resolve()), error)

    def test_validate_hotkey_with_niri_falls_back_when_missing(self) -> None:
        with (
            patch("clippiz.niri.shutil.which", return_value=None),
            patch("clippiz.niri.subprocess.run") as run,
        ):
            self.assertIsNone(niri.validate_hotkey_with_niri("Mod+Shift+NoSuch"))
            run.assert_not_called()

    def test_validate_hotkey_with_niri_timeout_is_reported(self) -> None:
        with (
            patch("clippiz.niri.shutil.which", return_value="/usr/bin/niri"),
            patch(
                "clippiz.niri.subprocess.run",
                side_effect=subprocess.TimeoutExpired("niri validate", 5.0),
            ),
        ):
            error = niri.validate_hotkey_with_niri("Mod+Shift+S", timeout=0.2)
        self.assertEqual(error, "niri hotkey validation timed out")


if __name__ == "__main__":
    unittest.main()
