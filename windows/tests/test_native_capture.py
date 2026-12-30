from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from clippiz_win import config, winutil
from clippiz_win.backend import create_controller
from clippiz_win.controller import ObsController
from clippiz_win.native_capture import (
    NativeController,
    build_capture_command,
    build_save_command,
)
from clippiz_win.obs import ObsError


class _FakeProcess:
    def __init__(self, returncode=None) -> None:
        self.returncode = returncode
        self.terminated = 0
        self.killed = 0

    def poll(self):
        return self.returncode

    def terminate(self) -> None:
        self.terminated += 1
        if self.returncode is None:
            self.returncode = -15

    def wait(self, timeout=None):
        return self.returncode

    def kill(self) -> None:
        self.killed += 1
        if self.returncode is None:
            self.returncode = -9


class _Harness:
    def __init__(
        self,
        root: Path,
        *,
        ffmpeg="/tools/ffmpeg.exe",
        run_command=None,
        clock=lambda: 1_700_000_000.0,
        returncode=None,
        window_available=None,
    ) -> None:
        self.root = root
        self.ring = root / "ring"
        self.clips = root / "clips"
        self.processes: list[_FakeProcess] = []
        self.popen_calls: list[tuple[list[str], dict]] = []
        self.run_calls: list[tuple[list[str], float]] = []
        self._run_command = run_command
        self._ffmpeg = ffmpeg
        self._clock = clock
        self._returncode = returncode
        self.controller = NativeController(
            ffmpeg_finder=self._find_ffmpeg,
            popen_factory=self._popen,
            run_command=self._run,
            clock=lambda: self._clock(),
            sleep=lambda _seconds: None,
            ring_root_factory=lambda: self.ring,
            window_available=window_available,
            segment_seconds=2.0,
            startup_check_seconds=0.0,
        )

    def _find_ffmpeg(self, configured: str):
        if self._ffmpeg is None:
            return None
        return Path(self._ffmpeg)

    def _popen(self, cmd, **kwargs):
        self.popen_calls.append((list(cmd), dict(kwargs)))
        proc = _FakeProcess(self._returncode)
        self.processes.append(proc)
        return proc

    def _run(self, cmd, timeout=None):
        self.run_calls.append((list(cmd), timeout))
        if self._run_command is not None:
            return self._run_command(cmd, timeout)
        output = Path(cmd[-1])
        output.write_bytes(b"fake-mp4-data")
        return SimpleNamespace(returncode=0, stderr="")

    def cfg(self, **overrides):
        raw = {
            "clips_dir": str(self.clips),
            "buffer_seconds": 60,
            "capture_fps": 60,
            "capture_bitrate_kbps": 12000,
        }
        raw.update(overrides)
        return config.normalize_config(raw)


class NativeCaptureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    @unittest.skipUnless(os.name == "nt", "requires a Windows job object")
    def test_capture_child_stops_when_owner_exits_without_cleanup(self) -> None:
        import _winapi

        owner_code = """
import os, sys
from clippiz_win.capture_process import start_capture_process
with open(os.devnull, "w") as log:
    child = start_capture_process(
        [sys.executable, "-c", "import time; time.sleep(30)"],
        cwd=os.getcwd(),
        stderr=log,
    )
    print(child.pid, flush=True)
    sys.stdin.readline()
    os._exit(0)
"""
        with subprocess.Popen(
            [sys.executable, "-c", owner_code],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
        ) as owner:
            handle = None
            try:
                pid = int(owner.stdout.readline())
                handle = _winapi.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE
                self.assertEqual(_winapi.WaitForSingleObject(handle, 0), 0x102)
                owner.communicate("exit\n", timeout=10)
                self.assertEqual(owner.returncode, 0)
                self.assertEqual(_winapi.WaitForSingleObject(handle, 5000), 0)
            finally:
                if owner.poll() is None:
                    owner.kill()
                if handle is not None:
                    _winapi.CloseHandle(handle)

    def test_status_remains_lock_free_while_save_holds_lock(self) -> None:
        import threading
        import time

        harness = _Harness(self.root)
        controller = harness.controller
        self.assertTrue(controller.start(harness.cfg())["state"] == "running")
        entered = threading.Event()
        release = threading.Event()

        def hold_lock() -> None:
            with controller._lock:
                entered.set()
                release.wait(2.0)

        holder = threading.Thread(target=hold_lock, daemon=True)
        holder.start()
        self.assertTrue(entered.wait(1.0))
        try:
            started = time.monotonic()
            status = controller.status()
            self.assertEqual(status["state"], "running")
            self.assertTrue(status["connected"])
            self.assertLess(time.monotonic() - started, 0.3)
        finally:
            release.set()
            holder.join(1.0)

    def test_capture_command_building_and_start_status(self) -> None:
        harness = _Harness(self.root)
        cfg = harness.cfg(
            buffer_seconds=30,
            capture_fps=30,
            capture_bitrate_kbps=8000,
            capture_audio_device="Speakers",
            capture_mic_device="Mic",
        )
        status = harness.controller.start(cfg)
        self.assertEqual(status["state"], "running")
        self.assertTrue(status["connected"])
        self.assertEqual(len(harness.popen_calls), 1)

        cmd, kwargs = harness.popen_calls[0]
        self.assertEqual(Path(cmd[0]), Path("/tools/ffmpeg.exe"))
        self.assertIn("gdigrab", cmd)
        self.assertIn("desktop", cmd)
        self.assertEqual(cmd[cmd.index("-framerate") + 1], "30")
        self.assertIn("audio=Speakers", cmd)
        self.assertIn("audio=Mic", cmd)
        self.assertEqual(cmd.count("-f"), 4)  # gdigrab, 2x dshow, segment
        self.assertIn("-filter_complex", cmd)
        mix = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("amix=inputs=2", mix)
        self.assertIn("[1:a:0][2:a:0]", mix)
        self.assertEqual(cmd[cmd.index("-b:v") + 1], "8000k")
        self.assertEqual(cmd[cmd.index("-maxrate") + 1], "8000k")
        self.assertEqual(cmd[cmd.index("-bufsize") + 1], "16000k")
        self.assertEqual(cmd[cmd.index("-segment_time") + 1], "2")
        self.assertEqual(cmd[cmd.index("-g") + 1], "60")  # 30 fps * 2s
        output_pattern = Path(cmd[-1])
        self.assertEqual(output_pattern.name, "seg_%05d.ts")
        session_dir = output_pattern.parent
        self.assertTrue(session_dir.is_dir())
        self.assertEqual(session_dir.parent, harness.ring)
        self.assertEqual(Path(kwargs["cwd"]), session_dir)

        status = harness.controller.refresh(cfg)
        self.assertEqual(status["state"], "running")
        self.assertEqual(harness.controller.status()["saved_counter"], 0)
        harness.controller.disconnect()

    def test_command_audio_variants(self) -> None:
        no_audio = build_capture_command(
            config.normalize_config({}), "/ffmpeg", self.root / "a"
        )
        self.assertNotIn("dshow", no_audio)
        self.assertNotIn("-c:a", no_audio)
        self.assertNotIn("-filter_complex", no_audio)
        self.assertEqual(no_audio.count("-f"), 2)  # gdigrab and segment

        one_audio = build_capture_command(
            config.normalize_config({"capture_audio_device": '"Stereo Mix"'}),
            "/ffmpeg",
            self.root / "b",
            segment_seconds=0.5,
        )
        self.assertIn("audio=Stereo Mix", one_audio)
        self.assertIn("1:a:0", one_audio)
        self.assertNotIn("-filter_complex", one_audio)
        self.assertEqual(one_audio[one_audio.index("-c:a") + 1], "aac")
        self.assertEqual(one_audio[one_audio.index("-segment_time") + 1], "0.5")
        self.assertEqual(one_audio[one_audio.index("-g") + 1], "30")

        save_no_audio = build_save_command("/ffmpeg", "list.txt", "out.part")
        self.assertNotIn("-bsf:a", save_no_audio)
        self.assertEqual(save_no_audio[-3:], ["-f", "mp4", "out.part"])
        save_audio = build_save_command(
            "/ffmpeg", "list.txt", "out.part", has_audio=True
        )
        self.assertIn("-bsf:a", save_audio)
        self.assertIn("aac_adtstoasc", save_audio)

    def test_save_uses_recent_completed_segments_and_avoids_name_collision(self) -> None:
        seen_concat: list[str] = []

        def fake_run(cmd, timeout=None):
            concat_path = Path(cmd[cmd.index("-i") + 1])
            seen_concat.append(concat_path.read_text(encoding="utf-8"))
            self.assertTrue(concat_path.is_file())
            output = Path(cmd[-1])
            self.assertEqual(output.suffix, ".part")
            output.write_bytes(b"fake-mp4-data")
            return SimpleNamespace(returncode=0, stderr="")

        harness = _Harness(self.root, run_command=fake_run)
        cfg = harness.cfg(buffer_seconds=5, capture_audio_device="Speakers")
        harness.controller.start(cfg)
        session = Path(harness.popen_calls[0][0][-1]).parent
        for index in range(6):
            (session / f"seg_{index:05d}.ts").write_bytes(f"segment-{index}".encode())

        saved = harness.controller.save(cfg)
        saved_path = Path(saved)
        self.assertEqual(saved_path.parent, harness.clips)
        self.assertTrue(saved_path.is_file())
        self.assertEqual(saved_path.read_bytes(), b"fake-mp4-data")
        self.assertRegex(saved_path.name, r"^Clippiz_\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}\.mp4$")

        # 5 segments are completed and 1 (00005) is active; a 5s buffer with
        # 2s segments keeps the last 3 completed: 00002, 00003, 00004.
        lines = seen_concat[0].splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn("seg_00002.ts", lines[0])
        self.assertIn("seg_00003.ts", lines[1])
        self.assertIn("seg_00004.ts", lines[2])
        self.assertNotIn("seg_00000.ts", seen_concat[0])
        self.assertNotIn("seg_00001.ts", seen_concat[0])
        self.assertNotIn("seg_00005.ts", seen_concat[0])

        save_cmd, timeout = harness.run_calls[0]
        self.assertEqual(Path(save_cmd[0]), Path("/tools/ffmpeg.exe"))
        self.assertIn("concat", save_cmd)
        self.assertEqual(save_cmd[save_cmd.index("-c") + 1], "copy")
        self.assertIn("aac_adtstoasc", save_cmd)
        self.assertIn("+faststart", save_cmd)
        self.assertEqual(timeout, 120.0)
        status = harness.controller.status()
        self.assertEqual(status["saved_counter"], 1)
        self.assertEqual(status["last_saved_path"], str(saved_path))
        self.assertEqual(status["state"], "running")
        # Temp concat and partial files are cleaned up.
        self.assertFalse(Path(save_cmd[save_cmd.index("-i") + 1]).exists())
        self.assertEqual([p.name for p in harness.clips.iterdir()], [saved_path.name])

        second = Path(harness.controller.save(cfg))
        self.assertEqual(second.parent, harness.clips)
        self.assertTrue(second.is_file())
        self.assertNotEqual(second, saved_path)
        self.assertEqual(second.stem, saved_path.stem + "_2")
        self.assertEqual(harness.controller.status()["saved_counter"], 2)
        harness.controller.disconnect()

    def test_window_capture_command_and_source_errors(self) -> None:
        window_cfg = config.normalize_config(
            {
                "capture_mode": "window",
                "capture_window_id": 123,
                "capture_window_title": "My Game - Window",
            }
        )
        cmd = build_capture_command(
            window_cfg, "/ffmpeg", self.root / "win"
        )
        self.assertEqual(
            cmd[cmd.index("-i") + 1], "hwnd=123"
        )
        self.assertNotIn("desktop", cmd)
        missing_title = config.normalize_config(
            {"capture_mode": "window", "capture_window_title": ""}
        )
        with self.assertRaises(ValueError):
            build_capture_command(
                missing_title, "/ffmpeg", self.root / "missing"
            )

        state = {"open": False}
        calls: list[tuple[int, str]] = []

        def available(hwnd, title):
            calls.append((int(hwnd), str(title)))
            return state["open"]

        harness = _Harness(self.root, window_available=available)
        cfg = harness.cfg(
            capture_mode="window",
            capture_window_id=123,
            capture_window_title="My Game - Window",
        )
        with self.assertRaises(ObsError) as ctx:
            harness.controller.start(cfg)
        self.assertIn("not open", str(ctx.exception))
        self.assertIn("My Game - Window", str(ctx.exception))
        self.assertEqual(harness.popen_calls, [])
        self.assertEqual(harness.controller.status()["state"], "error")
        self.assertEqual(calls, [(123, "My Game - Window")])

        state["open"] = True
        status = harness.controller.start(cfg)
        self.assertEqual(status["state"], "running")
        self.assertIn("My Game - Window", status["message"])
        first_cmd = harness.popen_calls[0][0]
        self.assertEqual(
            first_cmd[first_cmd.index("-i") + 1],
            "hwnd=123",
        )
        session = Path(first_cmd[-1]).parent
        # Closing the selected window stops built-in capture with a clear error.
        state["open"] = False
        status = harness.controller.refresh(cfg)
        self.assertEqual(status["state"], "error")
        self.assertIn("was closed", status["message"])
        self.assertIn("My Game - Window", status["message"])
        self.assertFalse(status["connected"])
        self.assertGreaterEqual(harness.processes[0].terminated, 1)
        self.assertFalse(session.exists())

    def test_capture_source_is_part_of_signature(self) -> None:
        state = {"open": True}
        harness = _Harness(
            self.root,
            window_available=lambda hwnd, title: state["open"],
        )
        cfg = harness.cfg(
            capture_mode="window",
            capture_window_id=55,
            capture_window_title="Game",
        )
        harness.controller.start(cfg)
        proc = harness.processes[0]
        session = Path(harness.popen_calls[0][0][-1]).parent

        harness.controller.configure(
            {**cfg, "capture_mode": "fullscreen"}
        )
        self.assertGreaterEqual(proc.terminated, 1)
        self.assertFalse(session.exists())
        self.assertEqual(
            harness.controller.status()["state"], "disconnected"
        )

        harness.controller.start(
            {
                **cfg,
                "capture_mode": "window",
                "capture_window_id": 55,
                "capture_window_title": "Game",
            }
        )
        proc2 = harness.processes[1]
        session2 = Path(harness.popen_calls[1][0][-1]).parent
        harness.controller.configure(
            {**cfg, "capture_window_title": "Other Game"}
        )
        self.assertGreaterEqual(proc2.terminated, 1)
        self.assertFalse(session2.exists())
        self.assertEqual(
            harness.controller.status()["state"], "disconnected"
        )

    def test_window_closed_at_process_exit_reports_source_error(self) -> None:
        state = {"open": True}
        harness = _Harness(
            self.root, window_available=lambda hwnd, title: state["open"]
        )
        cfg = harness.cfg(
            capture_mode="window",
            capture_window_id=7,
            capture_window_title="Game",
        )
        harness.controller.start(cfg)
        harness.processes[0].returncode = 9
        state["open"] = False
        status = harness.controller.refresh(cfg)
        self.assertEqual(status["state"], "error")
        self.assertIn("no longer open", status["message"])
        self.assertNotIn("exit code 9", status["message"])

    def test_save_seconds_limits_to_recent_completed_segments(self) -> None:
        seen_concat: list[list[str]] = []

        def fake_run(cmd, timeout=None):
            concat_path = Path(cmd[cmd.index("-i") + 1])
            seen_concat.append(
                concat_path.read_text(encoding="utf-8").splitlines()
            )
            Path(cmd[-1]).write_bytes(b"fake-mp4-data")
            return SimpleNamespace(returncode=0, stderr="")

        harness = _Harness(self.root, run_command=fake_run)
        cfg = harness.cfg(buffer_seconds=60)
        harness.controller.start(cfg)
        session = Path(harness.popen_calls[0][0][-1]).parent
        for index in range(10):
            (session / f"seg_{index:05d}.ts").write_bytes(
                f"segment-{index}".encode()
            )

        # 5 seconds at 2-second segments keeps ceil(5/2) = 3 completed segments.
        harness.controller.save(cfg, seconds=5)
        self.assertEqual(len(seen_concat[0]), 3)
        for name in ("seg_00006.ts", "seg_00007.ts", "seg_00008.ts"):
            self.assertTrue(
                any(name in line for line in seen_concat[0]), seen_concat[0]
            )
        self.assertFalse(
            any("seg_00009.ts" in line for line in seen_concat[0])
        )

        # Shorter range selects just the newest completed segment.
        harness.controller.save(cfg, seconds=1.5)
        self.assertEqual(len(seen_concat[1]), 1)
        self.assertIn("seg_00008.ts", seen_concat[1][0])

        # Full-buffer save ignores seconds and keeps all available completed.
        harness.controller.save(cfg)
        self.assertEqual(len(seen_concat[2]), 9)

        before = len(harness.run_calls)
        for bad in (0, -3, float("nan"), "bad"):
            with self.subTest(bad=bad):
                with self.assertRaises(ObsError):
                    harness.controller.save(cfg, seconds=bad)
        self.assertEqual(len(harness.run_calls), before)
        harness.controller.disconnect()

    def test_save_requires_running_capture_and_filled_buffer(self) -> None:
        harness = _Harness(self.root)
        cfg = harness.cfg()
        with self.assertRaises(ObsError) as ctx:
            harness.controller.save(cfg)
        self.assertIn("Capture is not running", str(ctx.exception))
        self.assertEqual(harness.run_calls, [])

        harness.controller.start(cfg)
        with self.assertRaises(ObsError) as ctx:
            harness.controller.save(cfg)
        self.assertIn("still filling", str(ctx.exception))
        session = Path(harness.popen_calls[0][0][-1]).parent
        (session / "seg_00000.ts").write_bytes(b"one")
        with self.assertRaises(ObsError) as ctx:
            harness.controller.save(cfg)
        self.assertIn("still filling", str(ctx.exception))
        self.assertEqual(harness.run_calls, [])
        harness.controller.disconnect()

    def test_save_reports_ffmpeg_failure_and_cleans_temp_file(self) -> None:
        def failing_run(cmd, timeout=None):
            return SimpleNamespace(returncode=1, stderr="Error opening output")

        harness = _Harness(self.root, run_command=failing_run)
        cfg = harness.cfg()
        harness.controller.start(cfg)
        session = Path(harness.popen_calls[0][0][-1]).parent
        (session / "seg_00000.ts").write_bytes(b"one")
        (session / "seg_00001.ts").write_bytes(b"two")
        with self.assertRaises(ObsError) as ctx:
            harness.controller.save(cfg)
        self.assertIn("exit code 1", str(ctx.exception))
        self.assertIn("Error opening output", str(ctx.exception))
        self.assertEqual(harness.controller.status()["saved_counter"], 0)
        self.assertEqual(list(harness.clips.iterdir()), [])
        harness.controller.disconnect()

    def test_stop_and_disconnect_terminate_process_and_clean_ring(self) -> None:
        harness = _Harness(self.root)
        cfg = harness.cfg()
        harness.controller.start(cfg)
        first_proc = harness.processes[0]
        first_session = Path(harness.popen_calls[0][0][-1]).parent
        (first_session / "seg_00000.ts").write_bytes(b"one")

        status = harness.controller.stop(cfg)
        self.assertEqual(status["state"], "connected")
        self.assertFalse(status["connected"])
        self.assertGreaterEqual(first_proc.terminated, 1)
        self.assertFalse(first_session.exists())
        self.assertIn("stopped", status["message"].lower())

        harness.controller.start(cfg)
        second_proc = harness.processes[1]
        second_session = Path(harness.popen_calls[1][0][-1]).parent
        self.assertTrue(second_session.exists())
        harness.controller.disconnect()
        self.assertGreaterEqual(second_proc.terminated, 1)
        self.assertFalse(second_session.exists())
        status = harness.controller.status()
        self.assertEqual(status["state"], "disconnected")
        self.assertFalse(status["connected"])

    def test_missing_ffmpeg_and_immediate_exit_errors(self) -> None:
        missing = _Harness(self.root / "missing", ffmpeg=None)
        cfg = missing.cfg()
        with self.assertRaises(ObsError) as ctx:
            missing.controller.start(cfg)
        self.assertIn("FFmpeg was not found", str(ctx.exception))
        self.assertIn("FFmpeg was not found", missing.controller.status()["message"])
        self.assertEqual(missing.popen_calls, [])

        failed = _Harness(self.root / "failed", returncode=7)
        with self.assertRaises(ObsError) as ctx:
            failed.controller.start(failed.cfg())
        self.assertIn("exit code 7", str(ctx.exception))
        self.assertEqual(failed.controller.status()["state"], "error")
        self.assertEqual(list(failed.ring.glob("session_*")), [])

    def test_popen_failure_and_dead_process_detected_on_refresh(self) -> None:
        harness = _Harness(self.root)

        def broken_popen(cmd, **kwargs):
            raise OSError("access denied")

        harness.controller._popen = broken_popen
        with self.assertRaises(ObsError) as ctx:
            harness.controller.start(harness.cfg())
        self.assertIn("Could not start built-in capture", str(ctx.exception))
        self.assertEqual(harness.controller.status()["state"], "error")
        self.assertEqual(list(harness.ring.glob("session_*")), [])

        harness2 = _Harness(self.root / "dead")
        cfg = harness2.cfg()
        harness2.controller.start(cfg)
        session = Path(harness2.popen_calls[0][0][-1]).parent
        harness2.processes[0].returncode = 9
        status = harness2.controller.refresh(cfg)
        self.assertEqual(status["state"], "error")
        self.assertIn("exit code 9", status["message"])
        self.assertFalse(session.exists())
        self.assertFalse(status["connected"])

        class _FailingPopenHarness(_Harness):
            def _popen(self, cmd, **kwargs):
                log_handle = kwargs.get("stderr")
                if log_handle is not None:
                    log_handle.write("Could not find audio device\n")
                return super()._popen(cmd, **kwargs)

        harness3 = _FailingPopenHarness(self.root / "detail", returncode=1)
        with self.assertRaises(ObsError) as ctx:
            harness3.controller.start(harness3.cfg())
        self.assertIn("Could not find audio device", str(ctx.exception))

    def test_configure_stops_capture_only_when_capture_settings_change(self) -> None:
        harness = _Harness(self.root)
        cfg = harness.cfg(capture_fps=60)
        harness.controller.start(cfg)
        proc = harness.processes[0]
        session = Path(harness.popen_calls[0][0][-1]).parent

        changed = harness.cfg(capture_fps=30)
        harness.controller.configure(changed)
        self.assertGreaterEqual(proc.terminated, 1)
        self.assertFalse(session.exists())
        status = harness.controller.status()
        self.assertEqual(status["state"], "disconnected")
        self.assertIn("settings changed", status["message"].lower())

        harness.controller.start(changed)
        proc2 = harness.processes[1]
        session2 = Path(harness.popen_calls[1][0][-1]).parent
        other_clips = self.root / "other-clips"
        harness.controller.configure(
            {**changed, "clips_dir": str(other_clips)}
        )
        self.assertEqual(proc2.terminated, 0)
        self.assertTrue(session2.exists())
        self.assertEqual(harness.controller.status()["state"], "running")
        harness.controller.disconnect()

    def test_bundled_ffmpeg_tools_are_preferred_when_frozen(self) -> None:
        bundle = self.root / "bundle"
        bundle.mkdir()
        ffmpeg = bundle / "ffmpeg.exe"
        ffprobe = bundle / "ffprobe.exe"
        ffplay = bundle / "ffplay.exe"
        for tool in (ffmpeg, ffprobe, ffplay):
            tool.write_bytes(b"fake")
        with mock.patch.object(winutil.sys, "frozen", True, create=True), \
                mock.patch.object(winutil.sys, "_MEIPASS", str(bundle), create=True), \
                mock.patch.dict(os.environ, {"CLIPPIZ_FFMPEG_PATH": ""}, clear=False), \
                mock.patch.object(winutil.shutil, "which", return_value=None):
            self.assertEqual(winutil.find_ffmpeg_executable(), ffmpeg)
            self.assertEqual(
                winutil.find_sibling_tool(ffmpeg, "ffprobe"), ffprobe
            )
            self.assertEqual(
                winutil.find_sibling_tool(ffmpeg, "ffplay"), ffplay
            )

    def test_backend_selects_controller_by_engine(self) -> None:
        self.assertIsInstance(create_controller(config.normalize_config({})), NativeController)
        self.assertIsInstance(
            create_controller(config.normalize_config({"capture_engine": "obs"})),
            ObsController,
        )
        self.assertIsInstance(
            create_controller({"capture_engine": "unknown"}), NativeController
        )


if __name__ == "__main__":
    unittest.main()
