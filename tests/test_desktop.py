"""Tests for desktop integration helpers."""
from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

from clippiz import desktop  # noqa: E402


class DesktopTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp(prefix="desktop_", dir=PROJECT / "tests" / "tmp"))

    def tearDown(self) -> None:
        import shutil

        shutil.rmtree(self.root, ignore_errors=True)

    def test_session_detection_handles_niri_with_only_display_fallback(self) -> None:
        with mock.patch.dict(
            os.environ,
            {
                "DISPLAY": ":0",
                "NIRI_SOCKET": "/run/user/1000/niri.sock",
                "XDG_CURRENT_DESKTOP": "niri",
            },
            clear=True,
        ):
            self.assertEqual(desktop.session_type(), "wayland")
            self.assertTrue(desktop.is_niri_session())
        with mock.patch.dict(
            os.environ,
            {
                "DISPLAY": ":0",
                "XDG_SESSION_TYPE": "x11",
                "XDG_CURRENT_DESKTOP": "XFCE",
            },
            clear=True,
        ):
            self.assertEqual(desktop.session_type(), "x11")
            self.assertFalse(desktop.is_niri_session())

    def test_file_manager_show_command_builds_uri_payload(self) -> None:
        clip = self.root / "my clip.mp4"
        clip.write_bytes(b"video")
        command = desktop.file_manager_show_command(clip, gdbus="/usr/bin/gdbus")
        self.assertIsNotNone(command)
        assert command is not None
        self.assertEqual(command[:2], ["/usr/bin/gdbus", "call"])
        self.assertIn("org.freedesktop.FileManager1.ShowItems", command)
        payload = json.loads(command[-2])
        self.assertEqual(len(payload), 1)
        self.assertTrue(payload[0].startswith("file://"))
        self.assertIn("my%20clip.mp4", payload[0])
        self.assertIsNone(desktop.file_manager_show_command(clip, gdbus=""))

    def test_external_player_command_prefers_ffplay_then_mpv_then_xdg(self) -> None:
        clip = self.root / "my clip.mp4"
        clip.write_bytes(b"x")
        ff = desktop.external_player_command(
            clip,
            "My Clip",
            ffplay="/usr/bin/ffplay",
            mpv="/usr/bin/mpv",
            xdg_open="/usr/bin/xdg-open",
        )
        assert ff is not None
        self.assertEqual(ff[0], "/usr/bin/ffplay")
        self.assertIn("Clippiz — My Clip", ff)
        self.assertEqual(ff[-1], str(clip))
        mpv = desktop.external_player_command(
            clip,
            "My Clip",
            ffplay="",
            mpv="/usr/bin/mpv",
            xdg_open="/usr/bin/xdg-open",
        )
        assert mpv is not None
        self.assertEqual(mpv[:2], ["/usr/bin/mpv", "--title=Clippiz — My Clip"])
        xdg = desktop.external_player_command(
            clip, ffplay="", mpv="", xdg_open="/usr/bin/xdg-open"
        )
        self.assertEqual(xdg, ["/usr/bin/xdg-open", str(clip)])
        self.assertIsNone(
            desktop.external_player_command(clip, ffplay="", mpv="", xdg_open="")
        )
        loop_ff = desktop.external_player_command(
            clip, ffplay="/usr/bin/ffplay", mpv="/usr/bin/mpv", xdg_open="", loop=True
        )
        self.assertIn("-loop", loop_ff)
        self.assertIn("0", loop_ff)
        loop_mpv = desktop.external_player_command(
            clip, ffplay="", mpv="/usr/bin/mpv", xdg_open="", loop=True
        )
        self.assertIn("--loop=inf", loop_mpv)
        muted_ff = desktop.external_player_command(
            clip, ffplay="/usr/bin/ffplay", mpv="", xdg_open="", muted=True
        )
        self.assertIn("-an", muted_ff)
        muted_mpv = desktop.external_player_command(
            clip, ffplay="", mpv="/usr/bin/mpv", xdg_open="", muted=True
        )
        self.assertIn("--no-audio", muted_mpv)

    def test_reveal_returns_false_without_gdbus_or_on_spawn_error(self) -> None:
        clip = self.root / "clip.mp4"
        clip.write_bytes(b"x")
        with mock.patch.object(desktop, "file_manager_show_command", return_value=None):
            self.assertFalse(desktop.reveal_file_in_file_manager(clip))
        with mock.patch.object(
            desktop,
            "file_manager_show_command",
            return_value=["gdbus", "call"],
        ), mock.patch.object(desktop.subprocess, "Popen", side_effect=OSError("no bus")):
            self.assertFalse(desktop.reveal_file_in_file_manager(clip))
        proc = object()
        with mock.patch.object(
            desktop,
            "file_manager_show_command",
            return_value=["gdbus", "call"],
        ), mock.patch.object(desktop.subprocess, "Popen", return_value=proc) as popen:
            self.assertTrue(desktop.reveal_file_in_file_manager(clip))
            popen.assert_called_once()


if __name__ == "__main__":
    unittest.main()
