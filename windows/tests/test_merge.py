from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from clippiz_win import library, winutil


class MergeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.tools = self.root / "tools"
        self.tools.mkdir()
        (self.tools / "ffmpeg.exe").write_bytes(b"fake")
        (self.tools / "ffprobe.exe").write_bytes(b"fake")
        self.first = self.root / "First Clip.mp4"
        self.second = self.root / "Second.mkv"
        self.first.write_bytes(b"first-original")
        self.second.write_bytes(b"second-original")

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _fake_run(self, calls: list[list[str]], *, fail: bool = False):
        def run(cmd, timeout=None):
            calls.append(list(cmd))
            exe = Path(cmd[0]).name
            if "ffprobe" in exe:
                index = cmd.index("-i") if "-i" in cmd else len(cmd) - 1
                source = Path(cmd[-1])
                has_audio = source.name.startswith("First")
                payload = {
                    "streams": [
                        {
                            "codec_type": "video",
                            "width": 160 if has_audio else 320,
                            "height": 90 if has_audio else 180,
                            "avg_frame_rate": "20/1" if has_audio else "30/1",
                            "duration": "0.6" if has_audio else "0.5",
                        }
                    ]
                    + (
                        [{"codec_type": "audio", "codec_name": "aac"}]
                        if has_audio
                        else []
                    ),
                    "format": {
                        "duration": "0.6" if has_audio else "0.5"
                    },
                }
                return SimpleNamespace(
                    returncode=0, stdout=json.dumps(payload), stderr=""
                )
            if fail:
                return SimpleNamespace(
                    returncode=1, stdout="", stderr="decoder exploded\n"
                )
            Path(cmd[-1]).write_bytes(b"merged-video")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        return run

    def test_merge_command_and_collision_safe_output(self) -> None:
        calls: list[list[str]] = []
        with (
            mock.patch.object(
                winutil,
                "find_ffmpeg_executable",
                return_value=self.tools / "ffmpeg.exe",
            ),
            mock.patch.object(
                winutil,
                "find_sibling_tool",
                return_value=self.tools / "ffprobe.exe",
            ),
        ):
            first = library.merge_clips(
                [self.first, self.second],
                run_command=self._fake_run(calls),
            )
            second = library.merge_clips(
                [self.first, self.second],
                run_command=self._fake_run(calls),
            )
        self.assertEqual(first, self.root / "First Clip-merged.mp4")
        self.assertEqual(second, self.root / "First Clip-merged (2).mp4")
        self.assertEqual(first.read_bytes(), b"merged-video")
        self.assertEqual(second.read_bytes(), b"merged-video")
        self.assertEqual(self.first.read_bytes(), b"first-original")
        self.assertEqual(self.second.read_bytes(), b"second-original")
        self.assertEqual(list(self.root.glob(".merge-*")), [])

        probe_cmds = [c for c in calls if "ffprobe" in Path(c[0]).name]
        ffmpeg_cmds = [c for c in calls if "ffmpeg" in Path(c[0]).name]
        self.assertEqual(len(probe_cmds), 4)
        self.assertEqual(len(ffmpeg_cmds), 2)
        cmd = ffmpeg_cmds[0]
        self.assertEqual(cmd.count("-i"), 2)
        filters = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("scale=160:90", filters)
        self.assertIn("pad=160:90", filters)
        self.assertIn("fps=20", filters)
        self.assertIn("aevalsrc=0:d=0.500", filters)
        self.assertIn("concat=n=2:v=1:a=1[vout][aout]", filters)
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx264")
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")
        self.assertIn("+faststart", cmd)
        self.assertEqual(Path(cmd[-2:][1]).suffix, ".mp4")

    def test_merge_validation_failure_and_timeout_cleanup(self) -> None:
        calls: list[list[str]] = []
        with (
            mock.patch.object(
                winutil,
                "find_ffmpeg_executable",
                return_value=self.tools / "ffmpeg.exe",
            ),
            mock.patch.object(
                winutil,
                "find_sibling_tool",
                return_value=self.tools / "ffprobe.exe",
            ),
        ):
            with self.assertRaises(Exception):
                library.merge_clips([self.first], run_command=self._fake_run(calls))
            too_many = [
                self.root / f"clip{i}.mp4" for i in range(33)
            ]
            with self.assertRaises(Exception):
                library.merge_clips(
                    too_many, run_command=self._fake_run(calls)
                )
            with self.assertRaises(Exception):
                library.merge_clips(
                    [self.first, self.root / "missing.mp4"],
                    run_command=self._fake_run(calls),
                )
            link = self.root / "link.mp4"
            try:
                link.symlink_to(self.first)
            except (OSError, NotImplementedError):
                link = None
            if link is not None:
                with self.assertRaises(Exception):
                    library.merge_clips(
                        [self.first, link],
                        run_command=self._fake_run(calls),
                    )

            with self.assertRaises(Exception) as ctx:
                library.merge_clips(
                    [self.first, self.second],
                    run_command=self._fake_run(calls, fail=True),
                )
            self.assertIn("decoder exploded", str(ctx.exception))
            self.assertEqual(list(self.root.glob(".merge-*")), [])
            self.assertEqual(list(self.root.glob("*-merged*.mp4")), [])

            def timeout_run(cmd, timeout=None):
                raise subprocess.TimeoutExpired(cmd=["ffmpeg"], timeout=1)

            with self.assertRaises(Exception) as ctx:
                library.merge_clips(
                    [self.first, self.second],
                    timeout=1,
                    run_command=timeout_run,
                )
            self.assertIn("timed out", str(ctx.exception))
            self.assertEqual(list(self.root.glob(".merge-*")), [])
        self.assertEqual(self.first.read_bytes(), b"first-original")
        self.assertEqual(self.second.read_bytes(), b"second-original")

        with mock.patch.object(
            winutil, "find_ffmpeg_executable", return_value=None
        ):
            with self.assertRaises(Exception) as ctx:
                library.merge_clips([self.first, self.second])
            self.assertIn("ffmpeg is not installed", str(ctx.exception))

    def test_merge_output_name_safe(self) -> None:
        self.assertEqual(
            library.merge_output_name(self.root / "Clip.mkv"),
            "Clip-merged.mp4",
        )

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"),
        "ffmpeg and ffprobe are required",
    )
    def test_real_ffmpeg_merge_normalizes_inputs(self) -> None:
        ffmpeg = shutil.which("ffmpeg")
        ffprobe = shutil.which("ffprobe")
        first = self.root / "RealA.mp4"
        second = self.root / "RealB.mp4"
        create_a = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=0.5:size=160x90:rate=20",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=0.5",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(first),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        if create_a.returncode != 0:
            self.skipTest("ffmpeg/libx264 unavailable")
        create_b = subprocess.run(
            [
                ffmpeg,
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=0.4:size=320x180:rate=30",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(second),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(create_b.returncode, 0, create_b.stderr)
        before_a = first.read_bytes()
        before_b = second.read_bytes()
        with mock.patch.object(
            winutil, "find_ffmpeg_executable", return_value=Path(ffmpeg)
        ), mock.patch.object(
            winutil, "find_sibling_tool", return_value=Path(ffprobe)
        ):
            result = library.merge_clips([first, second])
        self.assertEqual(result, self.root / "RealA-merged.mp4")
        self.assertTrue(result.is_file())
        self.assertGreater(result.stat().st_size, 0)
        self.assertEqual(first.read_bytes(), before_a)
        self.assertEqual(second.read_bytes(), before_b)
        probe = subprocess.run(
            [
                ffprobe,
                "-v",
                "error",
                "-show_entries",
                "stream=width,height,codec_type:format=duration",
                "-of",
                "json",
                str(result),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(probe.returncode, 0, probe.stderr)
        data = json.loads(probe.stdout)
        video = next(
            stream
            for stream in data["streams"]
            if stream.get("codec_type") == "video"
        )
        self.assertEqual((video["width"], video["height"]), (160, 90))
        self.assertTrue(
            any(s.get("codec_type") == "audio" for s in data["streams"])
        )
        self.assertGreater(float(data["format"]["duration"]), 0.6)


if __name__ == "__main__":
    unittest.main()
