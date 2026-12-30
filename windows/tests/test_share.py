from __future__ import annotations

import struct
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from clippiz_win import share, winutil


class ShareTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.share_dir = self.root / "share"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_dropfiles_payload_is_wide_multistring(self) -> None:
        first = self.root / "clip one.mp4"
        second = self.root / "clip two.mp4"
        first.write_bytes(b"")
        second.write_bytes(b"")
        payload = share.dropfiles_payload([first, second])
        p_files, x, y, f_nc, f_wide = struct.unpack_from("<IiiII", payload, 0)
        self.assertEqual((p_files, x, y, f_nc, f_wide), (20, 0, 0, 0, 1))
        names = payload[20:].decode("utf-16-le")
        expected = f"{first.resolve()}\0{second.resolve()}\0\0"
        self.assertEqual(names, expected)
        with self.assertRaises(ValueError):
            share.dropfiles_payload([])

    def test_mp4_is_remuxed_without_metadata_and_pruned_when_source_is_gone(self) -> None:
        clip = self.root / "clip.mp4"
        clip.write_bytes(b"mp4")

        def fake_run(cmd, **_kwargs):
            self.assertEqual(cmd[cmd.index("-c") + 1], "copy")
            self.assertEqual(cmd[cmd.index("-map_metadata") + 1], "-1")
            Path(cmd[-1]).write_bytes(b"clean mp4")
            return SimpleNamespace(returncode=0)

        result = share.prepare_mp4_for_paste(
            clip,
            share_dir=self.share_dir,
            run_command=fake_run,
            ffmpeg_finder=lambda _configured: Path("/tools/ffmpeg.exe"),
        )
        self.assertEqual(result.read_bytes(), b"clean mp4")
        self.assertEqual(clip.read_bytes(), b"mp4")
        self.assertEqual(share.prune_share_cache(self.share_dir, source_paths=[clip]), [])
        clip.unlink()
        self.assertEqual(share.prune_share_cache(self.share_dir, source_paths=[]), [result])

    def test_non_mp4_is_converted_once_and_cached(self) -> None:
        source = self.root / "clip.mkv"
        source.write_bytes(b"matroska")
        calls: list[list[str]] = []

        def fake_run(cmd, timeout=None):
            calls.append(list(cmd))
            Path(cmd[-1]).write_bytes(b"converted-mp4")
            return SimpleNamespace(returncode=0, stderr="")

        first = share.prepare_mp4_for_paste(
            source,
            share_dir=self.share_dir,
            run_command=fake_run,
            ffmpeg_finder=lambda _configured: Path("/tools/ffmpeg.exe"),
        )
        self.assertEqual(first.parent, self.share_dir)
        self.assertEqual(first.suffix, ".mp4")
        self.assertTrue(first.is_file())
        self.assertEqual(first.read_bytes(), b"converted-mp4")
        self.assertEqual(source.read_bytes(), b"matroska")
        cmd = calls[0]
        self.assertEqual(Path(cmd[0]), Path("/tools/ffmpeg.exe"))
        self.assertIn(str(source), cmd)
        self.assertEqual(cmd[-3], "-f")
        self.assertEqual(cmd[-2], "mp4")
        self.assertIn("+faststart", cmd)
        self.assertEqual(Path(cmd[-1]).suffix, ".part")
        self.assertFalse(Path(cmd[-1]).exists())

        second = share.prepare_mp4_for_paste(
            source,
            share_dir=self.share_dir,
            run_command=fake_run,
            ffmpeg_finder=lambda _configured: Path("/tools/ffmpeg.exe"),
        )
        self.assertEqual(second, first)
        self.assertEqual(len(calls), 1)

    def test_conversion_failure_cleans_partial_file(self) -> None:
        source = self.root / "broken.mkv"
        source.write_bytes(b"bad")

        def failing_run(cmd, timeout=None):
            Path(cmd[-1]).write_bytes(b"partial")
            return SimpleNamespace(returncode=1, stderr="decoder exploded")

        with self.assertRaises(share.ShareError) as ctx:
            share.prepare_mp4_for_paste(
                source,
                share_dir=self.share_dir,
                run_command=failing_run,
                ffmpeg_finder=lambda _configured: Path("/tools/ffmpeg.exe"),
            )
        self.assertIn("decoder exploded", str(ctx.exception))
        self.assertEqual(list(self.share_dir.iterdir()), [])

    def test_conversion_requires_ffmpeg_and_existing_source(self) -> None:
        source = self.root / "clip.mkv"
        source.write_bytes(b"mkv")
        with self.assertRaises(share.ShareError) as ctx:
            share.prepare_mp4_for_paste(
                source,
                share_dir=self.share_dir,
                ffmpeg_finder=lambda _configured: None,
            )
        self.assertIn("FFmpeg was not found", str(ctx.exception))
        with self.assertRaises(share.ShareError):
            share.prepare_mp4_for_paste(
                self.root / "missing.mp4", share_dir=self.share_dir
            )

    def test_clipboard_copy_validates_platform_files_and_hwnd(self) -> None:
        with self.assertRaises(share.ShareError):
            share.copy_files_to_clipboard([self.root / "missing.mp4"], hwnd=1)
        clip = self.root / "clip.mp4"
        clip.write_bytes(b"mp4")
        with mock.patch.object(share.winutil, "IS_WINDOWS", True):
            with self.assertRaises(share.ShareError) as ctx:
                share.copy_files_to_clipboard([clip], hwnd=0)
        self.assertIn("window", str(ctx.exception))
        with mock.patch.object(share.winutil, "IS_WINDOWS", False):
            with self.assertRaises(share.ShareError) as ctx:
                share.copy_files_to_clipboard([clip], hwnd=1)
        self.assertIn("Windows", str(ctx.exception))

    @unittest.skipUnless(winutil.IS_WINDOWS, "Windows clipboard only")
    def test_copy_files_to_clipboard_roundtrip(self) -> None:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD,
            wintypes.LPCWSTR,
            wintypes.LPCWSTR,
            wintypes.DWORD,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.HWND,
            wintypes.HMENU,
            wintypes.HINSTANCE,
            wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.DestroyWindow.restype = wintypes.BOOL
        user32.OpenClipboard.argtypes = [wintypes.HWND]
        user32.OpenClipboard.restype = wintypes.BOOL
        user32.GetClipboardData.argtypes = [wintypes.UINT]
        user32.GetClipboardData.restype = ctypes.c_void_p
        user32.CloseClipboard.argtypes = []
        user32.CloseClipboard.restype = wintypes.BOOL
        kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalLock.restype = ctypes.c_void_p
        kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
        kernel32.GlobalUnlock.restype = wintypes.BOOL

        clip = self.root / "clip with spaces.mp4"
        clip.write_bytes(b"mp4")
        second = self.root / "clip two.mkv"
        second.write_bytes(b"mkv")
        hwnd = user32.CreateWindowExW(
            0, "STATIC", "clippiz-test", 0, 0, 0, 0, 0, None, None, None, None
        )
        self.assertTrue(hwnd)
        try:
            share.copy_files_to_clipboard([clip], hwnd=int(hwnd))
        finally:
            user32.DestroyWindow(hwnd)
        self.assertTrue(user32.OpenClipboard(None))
        try:
            handle = user32.GetClipboardData(share.CF_HDROP)
            self.assertTrue(handle)
            pointer = kernel32.GlobalLock(handle)
            self.assertTrue(pointer)
            try:
                header = ctypes.string_at(pointer, 20)
                offset, = struct.unpack_from("<I", header, 0)
                f_wide, = struct.unpack_from("<I", header, 16)
                self.assertEqual(offset, 20)
                self.assertEqual(f_wide, 1)
                copied = ctypes.wstring_at(pointer + offset)
                self.assertEqual(Path(copied), clip.resolve())
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()

        hwnd = user32.CreateWindowExW(
            0, "STATIC", "clippiz-test", 0, 0, 0, 0, 0, None, None, None, None
        )
        self.assertTrue(hwnd)
        try:
            share.copy_files_to_clipboard([clip, second], hwnd=int(hwnd))
        finally:
            user32.DestroyWindow(hwnd)
        self.assertTrue(user32.OpenClipboard(None))
        try:
            handle = user32.GetClipboardData(share.CF_HDROP)
            self.assertTrue(handle)
            pointer = kernel32.GlobalLock(handle)
            self.assertTrue(pointer)
            try:
                expected_text = (
                    f"{clip.resolve()}\0{second.resolve()}\0\0"
                )
                expected_bytes = expected_text.encode("utf-16-le")
                raw_bytes = ctypes.string_at(pointer + 20, len(expected_bytes))
                self.assertEqual(raw_bytes, expected_bytes)
                names = [
                    item
                    for item in expected_text.split("\x00")
                    if item
                ]
                self.assertEqual(
                    [Path(item) for item in names],
                    [clip.resolve(), second.resolve()],
                )
            finally:
                kernel32.GlobalUnlock(handle)
        finally:
            user32.CloseClipboard()


if __name__ == "__main__":
    unittest.main()
