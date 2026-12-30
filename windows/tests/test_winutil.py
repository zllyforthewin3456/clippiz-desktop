from __future__ import annotations

import os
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

    def test_list_windows_filters_sorts_and_supports_injection(self) -> None:
        windows = [
            winutil.WindowInfo(10, "  Second Window  ", "game.exe", 30),
            winutil.WindowInfo(11, "", "empty.exe", 31),
            winutil.WindowInfo(12, "Own Window", "python.exe", 99),
            winutil.WindowInfo(13, "First Window", "other.exe", 32),
            winutil.WindowInfo(10, "Duplicate Hwnd", "dup.exe", 33),
            winutil.WindowInfo(14, "Program Manager", "explorer.exe", 34),
            winutil.WindowInfo(15, "Tool", "clippiz.exe", 35),
        ]
        result = winutil.list_windows(
            enumerator=lambda: windows, self_pid=99
        )
        self.assertEqual(
            [(item.hwnd, item.title) for item in result],
            [(13, "First Window"), (10, "Second Window")],
        )
        self.assertEqual(result[0].process_name, "other.exe")
        self.assertEqual(result[0].pid, 32)

        # Non-Windows fallback is an empty list, never an error.
        if not winutil.IS_WINDOWS:
            self.assertEqual(winutil.list_windows(), [])
            self.assertFalse(winutil.window_available(123, "Window"))
            self.assertFalse(winutil.is_window_open(123))

        self.assertEqual(
            winutil.filter_windows(
                [winutil.WindowInfo(1, "A", "a.exe", 1)], self_pid=2
            ),
            [winutil.WindowInfo(1, "A", "a.exe", 1)],
        )

    def test_window_available_and_is_window_open_helpers(self) -> None:
        windows = [
            winutil.WindowInfo(100, "Valorant", "VALORANT.exe", 5),
            winutil.WindowInfo(101, "Other", "other.exe", 6),
        ]
        self.assertTrue(
            winutil.window_available(100, "Valorant", windows=windows)
        )
        self.assertFalse(
            winutil.window_available(101, "Valorant", windows=windows)
        )
        self.assertFalse(winutil.window_available(0, "", windows=windows))
        self.assertFalse(winutil.window_available(0, "Valorant", windows=windows))
        self.assertTrue(
            winutil.window_available(
                100,
                "Valorant",
                is_window=lambda hwnd: hwnd == 100,
                get_title=lambda hwnd: "Valorant" if hwnd == 100 else "",
            )
        )
        self.assertFalse(
            winutil.window_available(
                100,
                "Renamed",
                is_window=lambda hwnd: True,
                get_title=lambda hwnd: "Valorant",
            )
        )
        self.assertFalse(
            winutil.window_available(
                100, "Valorant", is_window=lambda hwnd: False
            )
        )
        self.assertTrue(winutil.is_window_open(5, is_window=lambda h: h == 5))
        self.assertFalse(winutil.is_window_open(5, is_window=lambda h: False))
        self.assertFalse(winutil.is_window_open("bad", is_window=lambda h: True))
        self.assertEqual(
            winutil.window_title_for_hwnd(5, get_title=lambda h: " Title "),
            "Title",
        )

    def test_apply_start_with_windows_uses_run_key_and_removes_legacy_shortcut(self) -> None:
        class _FakeKey:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        class _FakeWinreg:
            HKEY_CURRENT_USER = "HKCU"
            KEY_SET_VALUE = 2
            REG_SZ = 1

            def __init__(self) -> None:
                self.set_values: list[tuple] = []
                self.deleted: list[tuple] = []
                self.ok = False

            def CreateKeyEx(self, *args):
                return _FakeKey()

            def SetValueEx(self, key, name, reserved, kind, value):
                self.set_values.append((name, kind, value))
                self.ok = True

            def OpenKey(self, *args):
                if not self.ok:
                    raise FileNotFoundError()
                return _FakeKey()

            def DeleteValue(self, key, name):
                self.deleted.append(name)
                self.ok = False

        with tempfile.TemporaryDirectory() as tmp:
            appdata = Path(tmp) / "AppData" / "Roaming"
            startup = (
                appdata
                / "Microsoft"
                / "Windows"
                / "Start Menu"
                / "Programs"
                / "Startup"
            )
            startup.mkdir(parents=True)
            shortcut = startup / "Clippiz.lnk"
            other = startup / "Unrelated.lnk"
            shortcut.write_bytes(b"legacy")
            other.write_bytes(b"keep")
            fake = _FakeWinreg()
            with (
                mock.patch.object(winutil, "IS_WINDOWS", True),
                mock.patch.dict(sys.modules, {"winreg": fake}),
                mock.patch.dict(os.environ, {"APPDATA": str(appdata)}),
            ):
                self.assertTrue(
                    winutil.apply_start_with_windows(
                        True, command='"C:/Clippiz/Clippiz.exe" --minimized'
                    )
                )
                self.assertFalse(shortcut.exists())
                self.assertTrue(other.exists())
                self.assertEqual(
                    fake.set_values[-1][2],
                    '"C:/Clippiz/Clippiz.exe" --minimized',
                )

                shortcut.write_bytes(b"legacy")
                self.assertFalse(winutil.apply_start_with_windows(False))
                self.assertFalse(shortcut.exists())
                self.assertIn("Clippiz", fake.deleted)
                self.assertTrue(other.exists())


    @unittest.skipUnless(winutil.IS_WINDOWS, "Windows ctypes APIs only")
    def test_real_windows_window_enumeration_helpers_do_not_crash(self) -> None:
        windows = winutil.list_windows()
        self.assertIsInstance(windows, list)
        for window in windows:
            self.assertIsInstance(window.hwnd, int)
            self.assertGreater(window.hwnd, 0)
            self.assertIsInstance(window.title, str)
        foreground = winutil.foreground_window()
        if foreground is not None:
            self.assertIsInstance(foreground.pid, int)
            self.assertIsInstance(foreground.title, str)
        self.assertFalse(winutil.is_window_open(0))
        self.assertEqual(winutil.window_title_for_hwnd(0), "")

    def test_run_hidden_decodes_non_utf8_output_without_crashing(self) -> None:
        import sys as _sys

        result = winutil.run_hidden(
            [
                _sys.executable,
                "-c",
                "import sys; sys.stdout.buffer.write(b'ok \\xff \\xfe'); "
                "sys.stderr.buffer.write(b'err \\xff')",
            ],
            timeout=15.0,
        )
        self.assertEqual(result.returncode, 0)
        self.assertIn("ok", result.stdout)
        self.assertIn("err", result.stderr)

if __name__ == "__main__":
    unittest.main()
