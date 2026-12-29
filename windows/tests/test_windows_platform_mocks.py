from __future__ import annotations

import ctypes
import io
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from clippiz_win import hotkey, instance, paths, share, sounds, winutil


class FakeFunc:
    def __init__(self, result=None, side_effect=None) -> None:
        self.argtypes = None
        self.restype = None
        self.calls: list[tuple] = []
        self._result = result
        self._side_effect = side_effect

    def __call__(self, *args, **kwargs):
        self.calls.append((args, kwargs))
        if self._side_effect is not None:
            return self._side_effect(*args, **kwargs)
        return self._result


class FakeDLL:
    def __init__(self, **functions) -> None:
        self.functions: dict[str, FakeFunc] = {}
        for name, value in functions.items():
            setattr(self, name, value)
            self.functions[name] = value

    def __getattr__(self, name):
        func = FakeFunc()
        object.__setattr__(self, name, func)
        self.functions[name] = func
        return func


class HotkeyRegistrationTests(unittest.TestCase):
    def test_register_and_unregister_with_mocked_win32(self) -> None:
        user32 = FakeDLL()
        user32.RegisterHotKey = FakeFunc(result=1)
        fake_windll = SimpleNamespace(user32=user32)
        with (
            mock.patch.object(hotkey.sys, "platform", "win32"),
            mock.patch.object(hotkey.ctypes, "windll", fake_windll, create=True),
        ):
            mods, vk = hotkey.register_hotkey(123, 9, "ctrl+shift+s")
            self.assertEqual(
                mods, hotkey.MOD_CONTROL | hotkey.MOD_SHIFT
            )
            self.assertEqual(vk, ord("S"))
            args, _kwargs = user32.RegisterHotKey.calls[0]
            self.assertEqual(args[0], 123)
            self.assertEqual(args[1], 9)
            self.assertEqual(
                args[2],
                hotkey.MOD_CONTROL
                | hotkey.MOD_SHIFT
                | hotkey.MOD_NOREPEAT,
            )
            self.assertEqual(args[3], ord("S"))
            self.assertEqual(
                user32.RegisterHotKey.argtypes,
                [ctypes.c_void_p, ctypes.c_int, ctypes.c_uint, ctypes.c_uint],
            )

            user32.UnregisterHotKey = FakeFunc(result=1)
            hotkey.unregister_hotkey(123, 9)
            self.assertEqual(
                user32.UnregisterHotKey.calls[0][0], (123, 9)
            )

        user32 = FakeDLL()
        user32.RegisterHotKey = FakeFunc(result=0)
        with (
            mock.patch.object(hotkey.sys, "platform", "win32"),
            mock.patch.object(
                hotkey.ctypes,
                "windll",
                SimpleNamespace(user32=user32),
                create=True,
            ),
        ):
            with self.assertRaises(OSError):
                hotkey.register_hotkey(0, 1, "Ctrl+Alt+K")

        # Non-Windows paths are no-ops / clear errors.
        with mock.patch.object(hotkey.sys, "platform", "linux"):
            with self.assertRaises(OSError):
                hotkey.register_hotkey(0, 1, "Ctrl+K")
            hotkey.unregister_hotkey(0, 1)  # must not raise

        # Unregister errors are swallowed on Windows.
        user32 = FakeDLL()
        user32.UnregisterHotKey = FakeFunc(
            side_effect=RuntimeError("not available")
        )
        with (
            mock.patch.object(hotkey.sys, "platform", "win32"),
            mock.patch.object(
                hotkey.ctypes,
                "windll",
                SimpleNamespace(user32=user32),
                create=True,
            ),
        ):
            hotkey.unregister_hotkey(1, 2)


class ShareClipboardWindowsTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clip = self.root / "My Clip.mp4"
        self.clip.write_bytes(b"video")
        self.buffer = ctypes.create_string_buffer(4096)
        self.pointer = ctypes.addressof(self.buffer)
        self.user32 = FakeDLL()
        self.kernel32 = FakeDLL()
        self.user32.OpenClipboard = FakeFunc(result=1)
        self.user32.EmptyClipboard = FakeFunc(result=1)
        self.user32.SetClipboardData = FakeFunc(result=1)
        self.user32.CloseClipboard = FakeFunc(result=1)
        self.kernel32.GlobalAlloc = FakeFunc(result=1234)
        self.kernel32.GlobalLock = FakeFunc(result=self.pointer)
        self.kernel32.GlobalUnlock = FakeFunc(result=1)
        self.kernel32.GlobalFree = FakeFunc(result=0)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _patch_win(self):
        def win_dll(name, use_last_error=False):
            return self.user32 if name == "user32" else self.kernel32

        return (
            mock.patch.object(share.winutil, "IS_WINDOWS", True),
            mock.patch.object(ctypes, "WinDLL", win_dll, create=True),
        )

    def test_copy_files_payload_and_clipboard_ownership(self) -> None:
        p1, p2 = self._patch_win()
        with p1, p2:
            share.copy_files_to_clipboard([self.clip], hwnd=777)
        hwnd = self.user32.OpenClipboard.calls[0][0][0]
        self.assertEqual(hwnd, 777)
        self.assertEqual(self.user32.EmptyClipboard.calls[0][0], ())
        alloc_args = self.kernel32.GlobalAlloc.calls[0][0]
        self.assertEqual(alloc_args[0], share.GMEM_MOVEABLE)
        payload = share.dropfiles_payload([self.clip])
        self.assertEqual(alloc_args[1], len(payload))
        self.assertEqual(self.buffer.raw[: len(payload)], payload)
        unlock_args = self.kernel32.GlobalUnlock.calls[0][0]
        set_args = self.user32.SetClipboardData.calls[0][0]
        self.assertEqual(set_args, (share.CF_HDROP, 1234))
        self.assertEqual(self.user32.CloseClipboard.calls[0][0], ())
        self.assertEqual(self.kernel32.GlobalFree.calls, [])
        self.assertIsNotNone(unlock_args)

    def test_copy_files_failure_paths_release_resources(self) -> None:
        # Clipboard never opens -> error + no CloseClipboard.
        self.user32.OpenClipboard = FakeFunc(result=0)
        p1, p2 = self._patch_win()
        with (
            p1,
            p2,
            mock.patch.object(share.time, "sleep"),
            mock.patch.object(
                share.time,
                "monotonic",
                side_effect=[0.0, 0.0, 2.0],
            ),
        ):
            with self.assertRaises(share.ShareError) as ctx:
                share.copy_files_to_clipboard([self.clip], hwnd=1)
        self.assertIn("open the Windows clipboard", str(ctx.exception))
        self.assertEqual(self.user32.CloseClipboard.calls, [])

        # EmptyClipboard fails -> closes clipboard.
        self.user32.OpenClipboard = FakeFunc(result=1)
        self.user32.EmptyClipboard = FakeFunc(result=0)
        p1, p2 = self._patch_win()
        with p1, p2:
            with self.assertRaises(share.ShareError) as ctx:
                share.copy_files_to_clipboard([self.clip], hwnd=1)
        self.assertIn("clear", str(ctx.exception))
        self.assertEqual(len(self.user32.CloseClipboard.calls), 1)

        # GlobalAlloc fails.
        self.user32.EmptyClipboard = FakeFunc(result=1)
        self.kernel32.GlobalAlloc = FakeFunc(result=0)
        p1, p2 = self._patch_win()
        with p1, p2:
            with self.assertRaises(share.ShareError) as ctx:
                share.copy_files_to_clipboard([self.clip], hwnd=1)
        self.assertIn("allocate", str(ctx.exception))

        # GlobalLock fails -> GlobalFree called.
        self.kernel32.GlobalAlloc = FakeFunc(result=999)
        self.kernel32.GlobalLock = FakeFunc(result=0)
        p1, p2 = self._patch_win()
        with p1, p2:
            with self.assertRaises(share.ShareError) as ctx:
                share.copy_files_to_clipboard([self.clip], hwnd=1)
        self.assertIn("lock", str(ctx.exception))
        self.assertEqual(self.kernel32.GlobalFree.calls[-1][0], (999,))

        # SetClipboardData fails -> frees memory and closes.
        self.kernel32.GlobalLock = FakeFunc(result=self.pointer)
        self.user32.SetClipboardData = FakeFunc(result=0)
        close_before = len(self.user32.CloseClipboard.calls)
        p1, p2 = self._patch_win()
        with p1, p2:
            with self.assertRaises(share.ShareError) as ctx:
                share.copy_files_to_clipboard([self.clip], hwnd=1)
        self.assertIn("place the clip", str(ctx.exception))
        self.assertEqual(self.kernel32.GlobalFree.calls[-1][0], (999,))
        self.assertEqual(len(self.user32.CloseClipboard.calls), close_before + 1)


class SoundPlaybackTests(unittest.TestCase):
    def test_play_sound_uses_ffplay_or_winsound(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            custom = Path(tmp) / "custom.mp3"
            custom.write_bytes(b"audio")
            with (
                mock.patch.object(
                    sounds.winutil,
                    "find_ffmpeg_executable",
                    return_value=Path("/tools/ffmpeg.exe"),
                ),
                mock.patch.object(
                    sounds.winutil,
                    "find_sibling_tool",
                    return_value=Path("/tools/ffplay.exe"),
                ),
                mock.patch.object(sounds.winutil, "popen_hidden") as popen,
            ):
                self.assertTrue(
                    sounds.play_save_sound("custom", str(custom))
                )
                args = popen.call_args.args[0]
                self.assertEqual(args[0], str(Path("/tools/ffplay.exe")))
                self.assertIn(str(custom), args)
                self.assertIn("-nodisp", args)

            # ffplay launch failure on Windows 0.5+ falls back to winsound.
            wav = sounds.sound_path("chime")
            self.assertIsNotNone(wav)
            fake_winsound = SimpleNamespace(
                SND_FILENAME=1,
                SND_ASYNC=2,
                PlaySound=mock.Mock(),
            )
            with (
                mock.patch.object(
                    sounds.winutil,
                    "find_ffmpeg_executable",
                    return_value=None,
                ),
                mock.patch.object(
                    sounds.winutil, "find_sibling_tool", return_value=None
                ),
                mock.patch.object(sounds.winutil, "IS_WINDOWS", True),
                mock.patch.dict(sys.modules, {"winsound": fake_winsound}),
            ):
                self.assertTrue(sounds.play_save_sound("chime"))
                fake_winsound.PlaySound.assert_called_once_with(
                    str(wav), 1 | 2
                )

            # winsound failure returns False instead of raising.
            fake_winsound = SimpleNamespace(
                SND_FILENAME=1,
                SND_ASYNC=2,
                PlaySound=mock.Mock(side_effect=RuntimeError("no device")),
            )
            with (
                mock.patch.object(
                    sounds.winutil, "IS_WINDOWS", True
                ),
                mock.patch.object(
                    sounds.winutil, "find_sibling_tool", return_value=None
                ),
                mock.patch.dict(sys.modules, {"winsound": fake_winsound}),
            ):
                self.assertFalse(sounds.play_save_sound("pop"))

        # Invalid sound names and off.
        self.assertIsNone(sounds.sound_path("nonsense"))
        self.assertIsNone(sounds.sound_path(""))
        self.assertFalse(sounds.play_save_sound("off"))


@unittest.skipIf(os.name == "nt", "Windows mutex is exercised for real on Windows")
class InstanceWindowsMutexTests(unittest.TestCase):
    def test_acquire_and_release_startup_mutex_paths(self) -> None:
        kernel32 = FakeDLL()
        kernel32.CreateMutexW = FakeFunc(result=4242)
        kernel32.CloseHandle = FakeFunc(result=1)
        errors = {"last": 0}
        from ctypes import wintypes

        fake_ctypes = SimpleNamespace(
            WinDLL=lambda name, use_last_error=True: kernel32,
            c_void_p=object,
            wintypes=wintypes,
            set_last_error=lambda value: errors.update(last=value),
            get_last_error=lambda: errors["last"],
        )
        fake_os = SimpleNamespace(name="nt", path=os.path, fspath=os.fspath)
        with (
            mock.patch.object(instance, "os", fake_os),
            mock.patch.dict(sys.modules, {"ctypes": fake_ctypes}),
        ):
            # Existing ctypes import in instance resolves through sys.modules.
            handle = instance.acquire_startup_mutex(timeout=0.0)
            self.assertEqual(handle, 4242)
            self.assertIn("ClippizInstance", str(instance.startup_mutex_name()))
            instance.release_startup_mutex(handle)
            self.assertEqual(kernel32.CloseHandle.calls[-1][0], (4242,))

            # Mutex already exists: handle is closed and timeout raises.
            kernel32.CreateMutexW = FakeFunc(
                result=4242,
                side_effect=lambda *a: errors.update(last=183) or 4242,
            )
            with self.assertRaises(instance.InstanceUnavailable):
                instance.acquire_startup_mutex(timeout=0.0)
            self.assertEqual(kernel32.CloseHandle.calls[-1][0], (4242,))

            # Creation failure raises OSError.
            kernel32.CreateMutexW = FakeFunc(result=0, side_effect=lambda *a: errors.update(last=5) or 0)
            with self.assertRaises(OSError):
                instance.acquire_startup_mutex(timeout=0.0)

        # Non-Windows no-op paths.
        self.assertIsNone(instance.acquire_startup_mutex())
        instance.release_startup_mutex(123)


class WinutilMoreTests(unittest.TestCase):
    def test_foreground_tracker_and_ignored_processes(self) -> None:
        queries: list = []
        tracker = winutil.ForegroundTracker(
            query=lambda: queries.pop(0) if queries else None, self_pid=10
        )
        self.assertIsNone(tracker.poll())
        tracker.observe(
            winutil.ForegroundWindow(10, "python.exe", "Own window")
        )
        self.assertIsNone(tracker.last)
        tracker.observe(
            winutil.ForegroundWindow(11, "explorer.exe", "Desktop")
        )
        self.assertIsNone(tracker.last)
        tracker.observe(winutil.ForegroundWindow(12, "", ""))
        self.assertIsNone(tracker.last)
        game = winutil.ForegroundWindow(13, "game.exe", "Game")
        queries.append(game)
        self.assertEqual(tracker.poll(), game)
        self.assertEqual(tracker.last, game)
        queries.append(winutil.ForegroundWindow(14, "next.exe", "Next"))
        self.assertEqual(tracker.poll().process_name, "next.exe")

        def boom():
            raise RuntimeError("query failed")

        failing = winutil.ForegroundTracker(query=boom)
        self.assertIsNone(failing.poll())
        with mock.patch.object(winutil, "IS_WINDOWS", False):
            self.assertIsNone(winutil.foreground_window())
            self.assertEqual(winutil._process_name_for_pid(123), "")
            self.assertFalse(winutil.is_window_open(5))
            self.assertEqual(winutil.window_title_for_hwnd(5), "")

    def test_open_reveal_and_launch_helpers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            target = root / "file with spaces.mp4"
            target.write_bytes(b"x")
            folder = root / "folder"
            folder.mkdir()

            with mock.patch.object(winutil, "IS_WINDOWS", True):
                fake_start = mock.Mock()
                with mock.patch.object(
                    winutil.os, "startfile", fake_start, create=True
                ):
                    winutil.open_path(target)
                    fake_start.assert_called_once_with(str(target))
                with mock.patch.object(winutil.subprocess, "Popen") as popen:
                    winutil.reveal_path(target)
                    args = popen.call_args.args[0]
                    self.assertEqual(
                        args[:2], ["explorer.exe", "/select,"]
                    )
                    self.assertEqual(args[2], str(target))
                with mock.patch.object(
                    winutil.subprocess,
                    "Popen",
                    side_effect=OSError("no explorer"),
                ), mock.patch.object(
                    winutil.os, "startfile", create=True
                ) as start2:
                    winutil.reveal_path(folder)
                    start2.assert_called_once_with(str(folder))

            with mock.patch.object(winutil, "IS_WINDOWS", False):
                with mock.patch.object(
                    winutil.subprocess, "Popen"
                ) as popen, mock.patch.object(
                    winutil.shutil, "which", return_value="/usr/bin/xdg-open"
                ):
                    winutil.open_path(target)
                    self.assertEqual(
                        popen.call_args.args[0][0], "/usr/bin/xdg-open"
                    )
                with mock.patch.object(
                    winutil.shutil, "which", return_value=None
                ):
                    with self.assertRaises(OSError):
                        winutil.open_path(target)
                with mock.patch.object(winutil, "open_path") as opener:
                    winutil.reveal_path(target)
                    opener.assert_called_once_with(target.parent)

            obs_exe = root / "obs64.exe"
            obs_exe.write_bytes(b"")
            self.assertEqual(
                winutil.find_obs_executable(str(obs_exe)), obs_exe
            )
            self.assertEqual(
                winutil.find_obs_executable(str(root)), obs_exe
            )
            self.assertIsNone(winutil.find_obs_executable(str(root / "missing")))
            with mock.patch.dict(os.environ, {"CLIPPIZ_OBS_PATH": str(root)}):
                self.assertEqual(winutil.find_obs_executable(), obs_exe)
            with mock.patch.dict(
                os.environ,
                {
                    "ProgramFiles": str(root),
                    "LOCALAPPDATA": str(root),
                    "CLIPPIZ_OBS_PATH": "",
                },
                clear=False,
            ):
                # PATH lookup may or may not find real obs; force none.
                with mock.patch.object(winutil.shutil, "which", return_value=None):
                    self.assertIsNone(winutil.find_obs_executable())

            with mock.patch.object(winutil.subprocess, "Popen") as popen:
                with mock.patch.object(winutil, "IS_WINDOWS", True):
                    self.assertTrue(winutil.launch_obs(obs_exe))
                    self.assertEqual(popen.call_args.args[0][0], str(obs_exe))
                    kwargs = popen.call_args.kwargs
                    self.assertIn("creationflags", kwargs)
                self.assertFalse(winutil.launch_obs(root / "missing.exe"))

            with mock.patch.object(
                winutil.subprocess,
                "Popen",
                side_effect=OSError("blocked"),
            ):
                self.assertFalse(winutil.launch_obs(obs_exe))

    def test_tool_discovery_and_startup_helpers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ffmpeg = root / "ffmpeg.exe"
            ffprobe = root / "ffprobe.exe"
            ffmpeg.write_bytes(b"")
            ffprobe.write_bytes(b"")
            with mock.patch.dict(
                os.environ, {"CLIPPIZ_FFMPEG_PATH": str(root)}
            ):
                self.assertEqual(winutil.find_ffmpeg_executable(), ffmpeg)
            with mock.patch.dict(
                os.environ, {"CLIPPIZ_FFMPEG_PATH": str(ffmpeg)}
            ):
                self.assertEqual(winutil.find_ffmpeg_executable(), ffmpeg)
            with mock.patch.dict(
                os.environ, {"CLIPPIZ_FFMPEG_PATH": str(root / "none")}
            ):
                self.assertIsNone(winutil.find_ffmpeg_executable())
            with (
                mock.patch.dict(
                    os.environ, {"CLIPPIZ_FFMPEG_PATH": ""}
                ),
                mock.patch.object(
                    winutil.shutil,
                    "which",
                    side_effect=lambda name: str(ffmpeg)
                    if name == "ffmpeg"
                    else None,
                ),
            ):
                self.assertEqual(winutil.find_ffmpeg_executable(), ffmpeg)
            self.assertEqual(
                winutil.find_sibling_tool(ffmpeg, "ffprobe"), ffprobe
            )
            self.assertIsNone(
                winutil.find_sibling_tool(
                    None, "definitely-not-a-real-tool-xyz"
                )
            )

            # Frozen bundle tool lookup.
            exe = root / "Clippiz.exe"
            exe.write_bytes(b"")
            with (
                mock.patch.object(winutil.sys, "frozen", True, create=True),
                mock.patch.object(winutil.sys, "_MEIPASS", str(root), create=True),
                mock.patch.object(winutil.sys, "executable", str(exe)),
                mock.patch.dict(os.environ, {"CLIPPIZ_FFMPEG_PATH": ""}),
            ):
                self.assertEqual(winutil.find_ffmpeg_executable(), ffmpeg)

            # Startup command uses pythonw on Windows source runs.
            python = root / "python.exe"
            pythonw = root / "pythonw.exe"
            python.write_bytes(b"")
            pythonw.write_bytes(b"")
            with (
                mock.patch.object(winutil.sys, "executable", str(python)),
                mock.patch.object(winutil.sys, "frozen", False, create=True),
                mock.patch.object(winutil, "IS_WINDOWS", True),
            ):
                command = winutil.build_startup_command()
                self.assertIn(str(pythonw), command)
                self.assertTrue(command.endswith(" --minimized"))

            with (
                mock.patch.object(winutil, "IS_WINDOWS", True),
                mock.patch.dict(
                    sys.modules,
                    {
                        "winreg": SimpleNamespace(
                            HKEY_CURRENT_USER="HKCU",
                            KEY_READ=1,
                            OpenKey=mock.MagicMock(
                                side_effect=FileNotFoundError()
                            ),
                        )
                    },
                ),
            ):
                self.assertEqual(
                    winutil.read_start_with_windows_command(), ""
                )

            fake_key = mock.MagicMock()
            fake_key.__enter__.return_value = fake_key
            winreg = SimpleNamespace(
                HKEY_CURRENT_USER="HKCU",
                KEY_READ=1,
                OpenKey=mock.MagicMock(return_value=fake_key),
                QueryValueEx=mock.MagicMock(return_value=('"C:/Clippiz.exe" --minimized', 1)),
            )
            with (
                mock.patch.object(winutil, "IS_WINDOWS", True),
                mock.patch.dict(sys.modules, {"winreg": winreg}),
            ):
                self.assertEqual(
                    winutil.read_start_with_windows_command(),
                    '"C:/Clippiz.exe" --minimized',
                )
                winreg.OpenKey.assert_called_once()

            # hidden_creationflags / run_hidden.
            with (
                mock.patch.object(winutil, "IS_WINDOWS", True),
                mock.patch.object(
                    winutil.subprocess,
                    "CREATE_NO_WINDOW",
                    0x08000000,
                    create=True,
                ),
            ):
                self.assertEqual(
                    winutil.hidden_creationflags(), 0x08000000
                )
            with mock.patch.object(winutil, "IS_WINDOWS", False):
                self.assertEqual(winutil.hidden_creationflags(), 0)

class WinutilNativeMockTests(unittest.TestCase):
    def _fake_ctypes(self):
        import ctypes
        from ctypes import wintypes

        state = {"closed": [], "windows": [101, 102, 103]}

        class FakeFunc:
            def __init__(self, fn):
                self.fn = fn
                self.argtypes = None
                self.restype = None

            def __call__(self, *args, **kwargs):
                return self.fn(*args, **kwargs)

        def set_buffer_text(buf, text):
            buf.value = text
            return len(text)

        user32 = SimpleNamespace()
        user32.GetForegroundWindow = FakeFunc(lambda: 101)
        user32.GetWindowTextLengthW = FakeFunc(lambda hwnd: 11)
        user32.GetWindowTextW = FakeFunc(
            lambda hwnd, buf, size: set_buffer_text(buf, "Game Window")
        )
        def get_pid(hwnd, ptr):
            ptr._obj.value = 4242
            return 0
        user32.GetWindowThreadProcessId = FakeFunc(get_pid)
        user32.IsWindowVisible = FakeFunc(lambda hwnd: 1 if hwnd != 103 else 0)
        user32.GetWindowLongW = FakeFunc(lambda hwnd, index: 0)
        user32.IsWindow = FakeFunc(lambda hwnd: 1 if hwnd == 101 else 0)
        def enum_windows(proc, lparam):
            for hwnd in list(state["windows"]):
                proc(hwnd, lparam)
            return 1
        user32.EnumWindows = FakeFunc(enum_windows)

        kernel32 = SimpleNamespace()
        kernel32.OpenProcess = FakeFunc(lambda access, inherit, pid: 77 if pid == 4242 else 0)
        def query_name(handle, flags, buf, size_ptr):
            path = "C:/Games/Game.exe"
            buf.value = path
            size_ptr._obj.value = len(path)
            return 1
        kernel32.QueryFullProcessImageNameW = FakeFunc(query_name)
        kernel32.CloseHandle = FakeFunc(
            lambda handle: state["closed"].append(handle) or 1
        )
        fake_windll = SimpleNamespace(user32=user32, kernel32=kernel32)
        return ctypes, wintypes, fake_windll, state

    @unittest.skipIf(os.name == "nt", "Real Windows window APIs are tested on Windows")
    def test_native_window_helpers_with_mocked_win32(self) -> None:
        import ctypes

        ctypes_mod, wintypes, fake_windll, state = self._fake_ctypes()
        with (
            mock.patch.object(winutil, "IS_WINDOWS", True),
            mock.patch.object(ctypes_mod, "windll", fake_windll, create=True),
            mock.patch.object(
                ctypes_mod,
                "WINFUNCTYPE",
                lambda *types: (lambda callback: callback),
                create=True,
            ),
        ):
            self.assertEqual(winutil._process_name_for_pid(4242), "Game.exe")
            self.assertEqual(winutil._process_name_for_pid(999), "")
            self.assertEqual(
                winutil.window_title_for_hwnd(101), "Game Window"
            )
            self.assertEqual(winutil.window_title_for_hwnd(0), "")
            self.assertTrue(winutil.is_window_open(101))
            self.assertFalse(winutil.is_window_open(102))
            self.assertFalse(winutil.is_window_open(0))
            foreground = winutil.foreground_window()
            self.assertEqual(foreground.pid, 4242)
            self.assertEqual(foreground.process_name, "Game.exe")
            self.assertEqual(foreground.title, "Game Window")
            windows = winutil.list_windows(self_pid=1)
            self.assertEqual(
                [w.hwnd for w in windows], [101, 102]
            )
            self.assertEqual(windows[0].process_name, "Game.exe")
            self.assertTrue(
                winutil.window_available(101, "Game Window")
            )
            self.assertFalse(
                winutil.window_available(101, "Other Window")
            )
            self.assertTrue(state["closed"])
            # No foreground window -> None.
            fake_windll.user32.GetForegroundWindow = self._func(lambda: 0)
            self.assertIsNone(winutil.foreground_window())
            # Enumeration failure -> empty list.
            fake_windll.user32.EnumWindows = self._func(
                lambda proc, lparam: (_ for _ in ()).throw(OSError("bad"))
            )
            self.assertEqual(winutil.list_windows(self_pid=1), [])
        self.assertFalse(winutil.IS_WINDOWS)

    @staticmethod
    def _func(fn):
        class F:
            argtypes = None
            restype = None

            def __call__(self_inner, *args, **kwargs):
                return fn(*args, **kwargs)
        return F()


class HotkeyFilterNativeTests(unittest.TestCase):
    def test_native_event_filter_matching_and_error_paths(self) -> None:
        import ctypes
        import ctypes.wintypes as ctypes_wintypes
        from clippiz_win.ui import hotkey_filter

        fired = []
        filter_obj = hotkey_filter.WinHotkeyFilter(
            0x434C, lambda: fired.append(True)
        )
        with mock.patch.object(hotkey_filter.sys, "platform", "linux"):
            self.assertEqual(
                filter_obj.nativeEventFilter(b"windows_generic_MSG", 0),
                (False, 0),
            )

        class FakeMSG:
            @staticmethod
            def from_address(address):
                if address == 999:
                    raise RuntimeError("bad pointer")
                if address == 1:
                    return SimpleNamespace(message=0x0312, wParam=0x434C)
                if address == 2:
                    return SimpleNamespace(message=0x0312, wParam=0x1234)
                return SimpleNamespace(message=0x0100, wParam=0x434C)

        with (
            mock.patch.object(hotkey_filter.sys, "platform", "win32"),
            mock.patch.object(ctypes_wintypes, "MSG", FakeMSG),
        ):
            self.assertEqual(
                filter_obj.nativeEventFilter(
                    b"windows_other_MSG", 1
                ),
                (False, 0),
            )
            self.assertEqual(
                filter_obj.nativeEventFilter(b"windows_generic_MSG", 2),
                (False, 0),
            )
            self.assertEqual(
                filter_obj.nativeEventFilter(b"windows_dispatcher_MSG", 3),
                (False, 0),
            )
            self.assertEqual(
                filter_obj.nativeEventFilter(b"windows_generic_MSG", 1),
                (True, 0),
            )
            self.assertEqual(fired, [True])
            # String event type conversion failure falls back to matching.
            self.assertEqual(
                filter_obj.nativeEventFilter("bad-type", 1),
                (True, 0),
            )
            self.assertEqual(len(fired), 2)
            # Invalid pointer is swallowed.
            self.assertEqual(
                filter_obj.nativeEventFilter(b"windows_generic_MSG", 999),
                (False, 0),
            )
            # None event type matches too.
            self.assertEqual(
                filter_obj.nativeEventFilter(None, 1),
                (True, 0),
            )
        # Callback exceptions are swallowed.
        def bad_callback():
            raise RuntimeError("callback failed")

        with (
            mock.patch.object(hotkey_filter.sys, "platform", "win32"),
            mock.patch.object(ctypes_wintypes, "MSG", FakeMSG),
        ):
            bad = hotkey_filter.WinHotkeyFilter(0x434C, bad_callback)
            self.assertEqual(
                bad.nativeEventFilter(b"windows_generic_MSG", 1),
                (False, 0),
            )


class PathsTests(unittest.TestCase):
    def test_data_and_clip_dir_overrides_and_fallback(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root / "data"
            clips = root / "clips"
            with mock.patch.dict(
                os.environ,
                {
                    "CLIPPIZ_WIN_DATA_DIR": str(data),
                    "CLIPPIZ_WIN_CLIPS_DIR": str(clips),
                },
            ):
                self.assertEqual(paths.data_dir(), data.resolve())
                self.assertEqual(paths.default_clips_dir(), clips.resolve())
                self.assertEqual(paths.config_file(), data.resolve() / "config.json")
                self.assertEqual(
                    paths.favorites_file(), data.resolve() / "favorites.json"
                )
                self.assertEqual(
                    paths.thumbs_dir(), data.resolve() / "cache" / "thumbs"
                )
                self.assertEqual(paths.ring_dir(), data.resolve() / "cache" / "ring")
                self.assertEqual(paths.theme_dir(), data.resolve() / "theme")
                paths.ensure_app_dirs()
                self.assertTrue(paths.thumbs_dir().is_dir())
                self.assertEqual(paths.CONFIG_DIR, data.resolve())
                self.assertEqual(paths.CONFIG_FILE, data.resolve() / "config.json")
                self.assertEqual(paths.CLIPS_DIR, clips.resolve())
                self.assertEqual(paths.THEME_DIR, data.resolve() / "theme")
                self.assertEqual(paths.FFMPEG, "ffmpeg")
                self.assertEqual(paths.FFPROBE, "ffprobe")
                self.assertEqual(paths.FFPLAY, "ffplay")
                with self.assertRaises(AttributeError):
                    paths.NOPE

            with mock.patch.dict(
                os.environ,
                {"LOCALAPPDATA": str(root / "Local"), "CLIPPIZ_WIN_DATA_DIR": ""},
            ):
                self.assertEqual(
                    paths.data_dir(), root / "Local" / "Clippiz"
                )

            exe = root / "Clippiz.exe"
            exe.write_bytes(b"")
            assets = root / "assets"
            assets.mkdir()
            with (
                mock.patch.object(paths.sys, "frozen", True, create=True),
                mock.patch.object(
                    paths.sys, "_MEIPASS", str(root), create=True
                ),
                mock.patch.object(paths.sys, "executable", str(exe)),
            ):
                self.assertEqual(paths.assets_dir(), assets)


if __name__ == "__main__":
    unittest.main()
