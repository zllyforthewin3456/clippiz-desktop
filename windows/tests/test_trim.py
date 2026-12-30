from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from clippiz_win import library, winutil


class TrimTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _source(self, name: str = "Replay.mp4") -> Path:
        path = self.root / name
        path.write_bytes(b"original-content")
        return path

    def test_validate_trim_range(self) -> None:
        self.assertEqual(library.validate_trim_range(0.5, 1.5), (0.5, 1.5))
        self.assertEqual(
            library.validate_trim_range(0.5, 2.02, duration=2.0), (0.5, 2.0)
        )
        for start, end, duration in (
            (-0.1, 1.0, 2.0),
            (1.0, 1.0, 2.0),
            (1.5, 1.0, 2.0),
            (0.0, 0.05, 2.0),
            (2.0, 2.5, 2.0),
            (0.5, 2.5, 2.0),
            (0.0, 2.0, 2.0),
            (float("nan"), 1.0, 2.0),
        ):
            with self.subTest(start=start, end=end, duration=duration):
                with self.assertRaises(Exception):
                    library.validate_trim_range(start, end, duration)

    def test_trim_command_collision_and_failure(self) -> None:
        source = self._source("My Clip.mkv")
        calls: list[list[str]] = []

        def fake_run(cmd, timeout=None):
            calls.append(list(cmd))
            Path(cmd[-1]).write_bytes(b"fake-trimmed-mp4")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with mock.patch.object(
            winutil,
            "find_ffmpeg_executable",
            return_value=Path("C:/Tools/ffmpeg.exe"),
        ):
            first = library.trim_clip(
                source, start=0.5, end=1.5, duration=2.0, run_command=fake_run
            )
            second = library.trim_clip(
                source, start=0.2, end=1.2, duration=2.0, run_command=fake_run
            )
        self.assertEqual(first, self.root / "My Clip-trimmed.mp4")
        self.assertEqual(second, self.root / "My Clip-trimmed (2).mp4")
        self.assertEqual(first.read_bytes(), b"fake-trimmed-mp4")
        self.assertEqual(source.read_bytes(), b"original-content")
        self.assertEqual(list(self.root.glob(".trim-*")), [])
        cmd = calls[0]
        self.assertEqual(Path(cmd[0]), Path("C:/Tools/ffmpeg.exe"))
        self.assertEqual(cmd[cmd.index("-ss") + 1], "0.500")
        self.assertEqual(cmd[cmd.index("-t") + 1], "1.000")
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx264")
        self.assertEqual(cmd[cmd.index("-crf") + 1], "20")
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")
        self.assertIn("+faststart", cmd)
        self.assertEqual(cmd[-3:-1], ["-f", "mp4"])

        def failing_run(cmd, timeout=None):
            return SimpleNamespace(
                returncode=3, stdout="", stderr="simulated trim failure\n"
            )

        with mock.patch.object(
            winutil,
            "find_ffmpeg_executable",
            return_value=Path("C:/Tools/ffmpeg.exe"),
        ):
            with self.assertRaises(Exception) as ctx:
                library.trim_clip(
                    source, start=0.1, end=0.8, duration=1.0,
                    run_command=failing_run,
                )
        self.assertIn("simulated trim failure", str(ctx.exception))
        self.assertEqual(
            sorted(p.name for p in self.root.iterdir()),
            ["My Clip-trimmed (2).mp4", "My Clip-trimmed.mp4", "My Clip.mkv"],
        )

    def test_trim_rejects_missing_symlink_missing_ffmpeg_and_timeout(self) -> None:
        missing = self.root / "missing.mp4"
        with mock.patch.object(
            winutil, "find_ffmpeg_executable", return_value=Path("/ffmpeg")
        ):
            with self.assertRaises(Exception):
                library.trim_clip(missing, start=0.1, end=0.5)

        real = self._source("real.mp4")
        link = self.root / "link.mp4"
        try:
            link.symlink_to(real)
        except (OSError, NotImplementedError):
            link = None
        if link is not None:
            with mock.patch.object(
                winutil, "find_ffmpeg_executable", return_value=Path("/ffmpeg")
            ):
                with self.assertRaises(Exception):
                    library.trim_clip(link, start=0.1, end=0.5)

        with mock.patch.object(
            winutil, "find_ffmpeg_executable", return_value=None
        ):
            with self.assertRaises(Exception) as ctx:
                library.trim_clip(real, start=0.1, end=0.5)
        self.assertIn("ffmpeg is not installed", str(ctx.exception))

        def timeout_run(cmd, timeout=None):
            raise subprocess.TimeoutExpired(cmd=["ffmpeg"], timeout=1)

        with mock.patch.object(
            winutil, "find_ffmpeg_executable", return_value=Path("/ffmpeg")
        ):
            with self.assertRaises(Exception) as ctx:
                library.trim_clip(
                    real, start=0.1, end=0.5, timeout=1,
                    run_command=timeout_run,
                )
        self.assertIn("timed out", str(ctx.exception))
        self.assertEqual(list(self.root.glob(".trim-*")), [])


if __name__ == "__main__":
    unittest.main()
