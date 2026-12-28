from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from clippiz_win import winutil


class WinutilTests(unittest.TestCase):
    def test_parse_dshow_audio_devices(self) -> None:
        listing = '''
[dshow @ 000001] DirectShow video devices (some may be both video and audio devices)
[dshow @ 000001]  "Integrated Camera"
[dshow @ 000001]     Alternative name "@device_pnp_\\\\?\\\\usb#vid_123"
[dshow @ 000001] DirectShow audio devices
[dshow @ 000001]  "Microphone (Realtek(R) Audio)"
[dshow @ 000001]     Alternative name "@device_cm_{33D9A762}"
[dshow @ 000001]  "Stereo Mix (Realtek(R) Audio)"
[dshow @ 000001]  "Microphone (Realtek(R) Audio)"
[dshow @ 000001] Could not enumerate audio devices.
[dshow @ 000001] dummy: Immediate exit requested
'''
        self.assertEqual(
            winutil.parse_dshow_audio_devices(listing),
            ["Microphone (Realtek(R) Audio)", "Stereo Mix (Realtek(R) Audio)"],
        )

    def test_list_dshow_audio_devices_uses_ffmpeg_and_combines_streams(self) -> None:
        calls: list[tuple[list[str], float]] = []

        def fake_run(cmd, timeout=0):
            calls.append((list(cmd), timeout))
            return SimpleNamespace(
                returncode=1,
                stdout="",
                stderr=(
                    '[dshow @ x] DirectShow audio devices\n'
                    '[dshow @ x]  "Speakers (USB Audio)"\n'
                ),
            )

        devices = winutil.list_dshow_audio_devices(
            Path("C:/Tools/ffmpeg.exe"), run_command=fake_run
        )
        self.assertEqual(devices, ["Speakers (USB Audio)"])
        self.assertEqual(len(calls), 1)
        cmd, timeout = calls[0]
        self.assertEqual(Path(cmd[0]), Path("C:/Tools/ffmpeg.exe"))
        self.assertIn("-list_devices", cmd)
        self.assertIn("dshow", cmd)
        self.assertIn("dummy", cmd)
        self.assertEqual(timeout, 8.0)

        failing = winutil.list_dshow_audio_devices(
            None, run_command=lambda cmd, timeout=0: (_ for _ in ()).throw(OSError("boom"))
        )
        self.assertEqual(failing, [])

    def test_startup_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / ("Clippiz.exe" if sys.platform == "win32" else "python")
            exe.write_bytes(b"")
            with mock.patch.object(winutil.sys, "executable", str(exe)), \
                    mock.patch.object(winutil.sys, "frozen", False, create=True):
                command = winutil.build_startup_command()
                self.assertIn(str(exe), command)
                self.assertIn("run_clippiz.py", command)
                self.assertTrue(command.endswith(" --minimized"))
            with mock.patch.object(winutil.sys, "executable", str(exe)), \
                    mock.patch.object(winutil.sys, "frozen", True, create=True):
                self.assertEqual(
                    winutil.build_startup_command(),
                    f'"{exe}" --minimized',
                )


if __name__ == "__main__":
    unittest.main()
