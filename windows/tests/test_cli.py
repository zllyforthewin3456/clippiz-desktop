from __future__ import annotations

import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from clippiz_win import app, config, instance, paths, winutil


class CliOfflineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clips = self.root / "clips"
        self.clips.mkdir()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _run(self, argv, *, stdout=None, stderr=None):
        out = stdout or io.StringIO()
        err = stderr or io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = app.main(argv)
        return code, out.getvalue(), err.getvalue()

    def test_status_offline_human_and_json(self) -> None:
        with mock.patch.object(
            instance,
            "request_existing",
            side_effect=instance.InstanceUnavailable("not running"),
        ):
            code, out, err = self._run(["status"])
            self.assertEqual(code, 1)
            self.assertIn("not running", out)
            code, out, err = self._run(["status", "--json"])
            self.assertEqual(code, 1)
            payload = json.loads(out)
            self.assertFalse(payload["running"])
            self.assertFalse(payload["ok"])
            self.assertIn("not running", payload["error"])

    def test_status_online_formats_fields(self) -> None:
        response = {
            "ok": True,
            "running": True,
            "state": "running",
            "message": "recording",
            "capture_engine": "builtin",
            "capture_source": "Window: Game Window",
            "active_profile": "Valorant",
            "busy": False,
            "saved_counter": 3,
            "last_saved_path": "C:/Videos/Clippiz/Clip.mp4",
            "config_path": "C:/Data/config.json",
            "clips_dir": "C:/Videos/Clippiz",
            "hotkey": "Ctrl+Shift+S",
            "start_with_windows": True,
        }
        with mock.patch.object(
            instance, "request_existing", return_value=response
        ) as request_mock:
            code, out, _err = self._run(["status"])
        self.assertEqual(code, 0)
        request_mock.assert_called_once_with(
            {"cmd": "status"}, timeout=instance.DEFAULT_REQUEST_TIMEOUT
        )
        for expected in (
            "State:        running",
            "Capture:      Window: Game Window",
            "Profile:      Valorant",
            "Saved:        3 clip(s)",
            "Last clip:    C:/Videos/Clippiz/Clip.mp4",
            "Hotkey:       Ctrl+Shift+S",
            "Startup:      enabled",
        ):
            self.assertIn(expected, out)
        with mock.patch.object(
            instance, "request_existing", return_value=response
        ):
            code, out, _ = self._run(["status", "--json"])
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out), response)

    def test_control_commands_offline_and_online(self) -> None:
        with mock.patch.object(
            instance,
            "request_existing",
            side_effect=instance.InstanceUnavailable("not running"),
        ):
            for command in (
                "start-capture",
                "stop-capture",
                "restart",
                "reload",
                "show",
                "open",
            ):
                with self.subTest(command=command):
                    code, out, err = self._run([command])
                    self.assertEqual(code, 1)
                    self.assertIn("not running", err)
            code, out, err = self._run(["quit"])
            self.assertEqual(code, 0)
            self.assertIn("not running", out)

        with mock.patch.object(
            instance,
            "request_existing",
            return_value={"ok": True, "message": "Capture started."},
        ) as request_mock:
            code, out, err = self._run(["start-capture"])
        self.assertEqual(code, 0)
        self.assertIn("Capture started", out)
        request_mock.assert_called_once_with(
            {"cmd": "start-capture"}, timeout=app.CLI_CONTROL_TIMEOUT
        )

        with mock.patch.object(
            instance,
            "request_existing",
            return_value={
                "ok": True,
                "changed": ["hotkey", "buffer_seconds"],
                "restarted": True,
            },
        ):
            code, out, err = self._run(["reload"])
        self.assertEqual(code, 0)
        self.assertIn("changed: hotkey, buffer_seconds", out)
        self.assertIn("Capture restarted.", out)

        with mock.patch.object(
            instance,
            "request_existing",
            return_value={"ok": False, "error": "Capture is busy"},
        ):
            code, out, err = self._run(["start-capture"])
        self.assertEqual(code, 1)
        self.assertIn("Capture is busy", err)

    def test_save_quiet_and_seconds_validation(self) -> None:
        with mock.patch.object(
            instance,
            "request_existing",
            return_value={"ok": True, "path": "C:/Videos/Clip.mp4"},
        ) as request_mock:
            code, out, err = self._run(["save", "--seconds", "30", "--quiet"])
        self.assertEqual(code, 0)
        self.assertEqual(out, "")
        request_mock.assert_called_once_with(
            {"cmd": "save", "seconds": 30},
            timeout=instance.SAVE_REQUEST_TIMEOUT,
        )
        for argv in (["save", "0"], ["save", "--seconds", "-5"]):
            code, out, err = self._run(argv)
            self.assertEqual(code, 2)
            self.assertIn("greater than 0", err)

    def test_clips_offline_json_human_and_category_filter(self) -> None:
        (self.clips / "Funny").mkdir()
        first = self.clips / "Alpha.mp4"
        second = self.clips / "Funny" / "Beta.mkv"
        first.write_bytes(b"a" * 10)
        second.write_bytes(b"b" * 20)
        cfg = {"clips_dir": str(self.clips)}
        # Use real scanning and then patch metadata metadata duration output.
        from clippiz_win import library as real_library

        real_clips = real_library.scan_clips(self.clips, include_metadata=False)
        self.assertEqual({clip.name for clip in real_clips}, {"Alpha.mp4", "Beta.mkv"})
        with mock.patch.object(
            app.config, "load_config", return_value=cfg
        ), mock.patch.object(
            app.library, "scan_clips", return_value=real_clips
        ):
            code, out, _ = self._run(["clips", "--json"])
            self.assertEqual(code, 0)
            data = json.loads(out)
            self.assertEqual(
                {item["name"] for item in data},
                {"Alpha.mp4", "Beta.mkv"},
            )
            self.assertTrue(all("path" in item for item in data))
            self.assertTrue(all("size" in item for item in data))
            self.assertTrue(all("duration" in item for item in data))
            code, out, _ = self._run(["clips", "--category", "funny"])
            self.assertEqual(code, 0)
            self.assertIn("Beta.mkv", out)
            self.assertNotIn("Alpha.mp4", out)
            code, out, _ = self._run(["clips", "--category", "uncategorized"])
            self.assertEqual(code, 0)
            self.assertIn("Alpha.mp4", out)
            self.assertNotIn("Beta.mkv", out)
        with mock.patch.object(
            app.config, "load_config", return_value={"clips_dir": str(self.root / "empty")}
        ), mock.patch.object(app.library, "scan_clips", return_value=[]):
            code, out, _ = self._run(["clips", "--json"])
            self.assertEqual(code, 0)
            self.assertEqual(json.loads(out), [])
            code, out, _ = self._run(["clips"])
            self.assertIn("No clips", out)

    def test_doctor_checks_and_exit_codes(self) -> None:
        data_dir = self.root / "data"
        data_dir.mkdir()
        config_path = data_dir / "config.json"
        config_path.write_text(
            json.dumps({"clips_dir": str(self.clips)}), encoding="utf-8"
        )
        ffmpeg = self.root / "ffmpeg.exe"
        ffprobe = self.root / "ffprobe.exe"
        ffplay = self.root / "ffplay.exe"
        for tool in (ffmpeg, ffprobe, ffplay):
            tool.write_bytes(b"x")
        version_result = SimpleNamespace(
            returncode=0,
            stdout="ffmpeg version 9.1\nextra\n",
            stderr="",
        )
        with (
            mock.patch.object(paths, "config_file", return_value=config_path),
            mock.patch.object(
                winutil, "find_ffmpeg_executable", return_value=ffmpeg
            ),
            mock.patch.object(
                winutil, "find_sibling_tool", side_effect=lambda _exe, name: {"ffprobe": ffprobe, "ffplay": ffplay}.get(name)
            ),
            mock.patch.object(winutil, "run_hidden", return_value=version_result),
            mock.patch.object(winutil, "find_obs_executable", return_value=None),
            mock.patch.object(
                winutil, "read_start_with_windows_command", return_value=""
            ),
            mock.patch.object(
                instance,
                "request_existing",
                side_effect=instance.InstanceUnavailable("not running"),
            ),
        ):
            code, out, _ = self._run(["doctor"])
        self.assertEqual(code, 0, out)
        self.assertIn("[PASS] Config loadable", out)
        self.assertIn("[PASS] Clips folder", out)
        self.assertIn("[PASS] FFmpeg", out)
        self.assertIn("9.1", out)
        self.assertIn("[PASS] ffprobe", out)
        self.assertIn("[WARN] Running app", out)

        # Missing FFmpeg is a critical failure for built-in capture.
        with (
            mock.patch.object(paths, "config_file", return_value=config_path),
            mock.patch.object(
                winutil, "find_ffmpeg_executable", return_value=None
            ),
            mock.patch.object(
                winutil, "find_sibling_tool", return_value=None
            ),
            mock.patch.object(winutil, "find_obs_executable", return_value=None),
            mock.patch.object(
                winutil, "read_start_with_windows_command", return_value=""
            ),
            mock.patch.object(
                instance,
                "request_existing",
                side_effect=instance.InstanceUnavailable("not running"),
            ),
        ):
            code, out, _ = self._run(["doctor"])
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] FFmpeg", out)
        self.assertIn("[WARN] ffprobe", out)

        # Invalid config is reported without modifying the file.
        broken = data_dir / "broken.json"
        broken.write_text("{not json", encoding="utf-8")
        before = broken.read_bytes()
        with (
            mock.patch.object(paths, "config_file", return_value=broken),
            mock.patch.object(
                winutil, "find_ffmpeg_executable", return_value=ffmpeg
            ),
            mock.patch.object(
                winutil, "find_sibling_tool", return_value=ffprobe
            ),
            mock.patch.object(winutil, "run_hidden", return_value=version_result),
            mock.patch.object(winutil, "find_obs_executable", return_value=None),
            mock.patch.object(
                winutil, "read_start_with_windows_command", return_value=""
            ),
            mock.patch.object(
                instance,
                "request_existing",
                side_effect=instance.InstanceUnavailable("not running"),
            ),
        ):
            code, out, _ = self._run(["doctor"])
        self.assertEqual(code, 1)
        self.assertIn("[FAIL] Config loadable", out)
        self.assertEqual(broken.read_bytes(), before)

    def test_control_timeouts_align_with_bridge_wait_and_restart(self) -> None:
        self.assertGreater(
            instance.bridge_wait_timeout("save"), instance.SAVE_REQUEST_TIMEOUT
        )
        self.assertGreater(
            instance.bridge_wait_timeout("start-capture"),
            app.CLI_CONTROL_TIMEOUT,
        )
        self.assertGreater(
            instance.bridge_wait_timeout("restart"), app.CLI_RESTART_TIMEOUT
        )
        self.assertGreaterEqual(
            instance.bridge_wait_timeout("stop-capture"),
            app.CLI_CONTROL_TIMEOUT,
        )
        self.assertGreaterEqual(
            instance.bridge_wait_timeout("reload"), app.CLI_CONTROL_TIMEOUT
        )
        self.assertGreater(
            instance.bridge_wait_timeout("status"),
            instance.DEFAULT_REQUEST_TIMEOUT,
        )
        self.assertGreaterEqual(app.CLI_CONTROL_TIMEOUT, 60.0)
        with mock.patch.object(
            instance,
            "request_existing",
            return_value={"ok": True, "message": "Capture restarted."},
        ) as request_mock:
            code, out, _err = self._run(["restart"])
        self.assertEqual(code, 0)
        self.assertIn("Capture restarted", out)
        request_mock.assert_called_once_with(
            {"cmd": "restart"}, timeout=app.CLI_RESTART_TIMEOUT
        )

    def test_parser_defaults_gui_and_invalid_seconds(self) -> None:
        with mock.patch.object(
            instance, "request_existing", return_value={"ok": True}
        ) as request_mock:
            code, _, _ = self._run(["gui", "--minimized"])
        self.assertEqual(code, 0)
        request_mock.assert_called_once_with({"cmd": "ping"}, timeout=2.0)
        with mock.patch.object(
            instance, "request_existing", return_value={"ok": True}
        ) as request_mock:
            code, _, _ = self._run(["open"])
        self.assertEqual(code, 0)
        request_mock.assert_called_once_with(
            {"cmd": "show"}, timeout=instance.DEFAULT_REQUEST_TIMEOUT
        )
        with self.assertRaises(SystemExit) as ctx:
            self._run(["definitely-not-a-command"])
        self.assertEqual(ctx.exception.code, 2)


if __name__ == "__main__":
    unittest.main()
