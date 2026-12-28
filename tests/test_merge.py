"""Unit tests for merging clips into one MP4."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

from clippiz import merge  # noqa: E402

TESTS_TMP = PROJECT / "tests" / "tmp"


class MergeTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(
            tempfile.mkdtemp(prefix="merge_tests_", dir=TESTS_TMP)
        )
        self.first = self.root / "First Clip ; 1.mp4"
        self.second = self.root / "Second.mp4"
        self.first.write_bytes(b"first-original")
        self.second.write_bytes(b"second-original")

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def _probes(self):
        return [
            {
                "width": 160,
                "height": 90,
                "fps": 20.0,
                "duration": 0.6,
                "has_audio": True,
            },
            {
                "width": 320,
                "height": 180,
                "fps": 30.0,
                "duration": 0.5,
                "has_audio": False,
            },
        ]

    def test_output_name_is_safe_and_bounded(self) -> None:
        self.assertEqual(merge.output_name(self.first), "First Clip ; 1-merged.mp4")
        long_name = self.root / ("é" * 140 + ".mp4")
        result = merge.output_name(long_name)
        self.assertTrue(result.endswith("-merged.mp4"))
        self.assertLessEqual(len(result.encode("utf-8")), 255)

    def test_build_merge_command_normalizes_inputs(self) -> None:
        output = self.root / "out.mp4"
        cmd = merge.build_merge_command(
            "/tools/ffmpeg", [self.first, self.second], self._probes(), output
        )
        self.assertEqual(cmd[0], "/tools/ffmpeg")
        self.assertEqual(cmd.count("-i"), 2)
        self.assertEqual(cmd[cmd.index("-i") + 1], str(self.first))
        self.assertEqual(cmd[cmd.index("-i", cmd.index("-i") + 1) + 1], str(self.second))
        filters = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("scale=160:90", filters)
        self.assertIn("pad=160:90", filters)
        self.assertIn("fps=20", filters)
        self.assertIn("aresample", filters)
        self.assertIn("apad,atrim=duration=0.600", filters)
        self.assertIn("aevalsrc=0:d=0.500:s=48000", filters)
        self.assertIn("concat=n=2:v=1:a=1[vout][aout]", filters)
        self.assertEqual(cmd[cmd.index("-c:v") + 1], "libx264")
        self.assertEqual(cmd[cmd.index("-c:a") + 1], "aac")
        self.assertIn("+faststart", cmd)
        self.assertEqual(cmd[-2:], ["mp4", str(output)])

    def test_merge_runs_ffmpeg_and_avoids_overwrite(self) -> None:
        calls: list[list[str]] = []

        def fake_run(cmd, **kwargs):
            calls.append(list(cmd))
            Path(cmd[-1]).write_bytes(b"merged-video")
            return SimpleNamespace(returncode=0, stderr="", stdout="")

        with mock.patch.object(
            merge, "probe_clip", side_effect=self._probes() * 2
        ), mock.patch("clippiz.merge.shutil.which", return_value="/tools/ffmpeg"), mock.patch(
            "clippiz.merge.subprocess.run", side_effect=fake_run
        ):
            first = merge.merge_clips([self.first, self.second])
            self.assertEqual(first, self.root / "First Clip ; 1-merged.mp4")
            self.assertEqual(first.read_bytes(), b"merged-video")
            self.assertEqual(first.stat().st_mode & 0o777, 0o600)
            self.assertEqual(list(self.root.glob(".merge-*")), [])

            second = merge.merge_clips([self.first, self.second])
            self.assertEqual(
                second, self.root / "First Clip ; 1-merged (2).mp4"
            )
            self.assertEqual(first.read_bytes(), b"merged-video")
            self.assertEqual(second.read_bytes(), b"merged-video")
            self.assertEqual(len(calls), 2)
            self.assertEqual(self.first.read_bytes(), b"first-original")
            self.assertEqual(self.second.read_bytes(), b"second-original")

    def test_merge_failure_cleans_temp_and_keeps_sources(self) -> None:
        def failing_run(cmd, **kwargs):
            Path(cmd[-1]).write_bytes(b"partial")
            return SimpleNamespace(returncode=1, stderr="decoder exploded", stdout="")

        with mock.patch.object(
            merge, "probe_clip", side_effect=self._probes()
        ), mock.patch("clippiz.merge.shutil.which", return_value="/tools/ffmpeg"), mock.patch(
            "clippiz.merge.subprocess.run", side_effect=failing_run
        ):
            with self.assertRaises(merge.MergeError) as ctx:
                merge.merge_clips([self.first, self.second])
            self.assertIn("decoder exploded", str(ctx.exception))
        self.assertEqual(list(self.root.glob(".merge-*")), [])
        self.assertEqual(list(self.root.glob("*-merged*.mp4")), [])
        self.assertEqual(self.first.read_bytes(), b"first-original")
        self.assertEqual(self.second.read_bytes(), b"second-original")

    def test_merge_validates_inputs_ffmpeg_probe_and_timeout(self) -> None:
        with self.assertRaises(merge.MergeError):
            merge.merge_clips([self.first])
        too_many = [self.root / f"clip{i}.mp4" for i in range(merge.MAX_MERGE_CLIPS + 1)]
        with self.assertRaises(merge.MergeError):
            merge.merge_clips(too_many)
        with self.assertRaises(merge.MergeError):
            merge.merge_clips([self.first, self.root / "missing.mp4"])
        link = self.root / "link.mp4"
        link.symlink_to(self.first)
        with self.assertRaises(merge.MergeError):
            merge.merge_clips([self.first, link])

        with mock.patch("clippiz.merge.shutil.which", return_value=None):
            with self.assertRaises(merge.MergeError) as ctx:
                merge.merge_clips([self.first, self.second])
            self.assertIn("ffmpeg is not installed", str(ctx.exception))

        with mock.patch.object(
            merge, "probe_clip", side_effect=self._probes()
        ), mock.patch(
            "clippiz.merge.shutil.which", return_value="/tools/ffmpeg"
        ), mock.patch(
            "clippiz.merge.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["ffmpeg"], timeout=1),
        ):
            with self.assertRaises(merge.MergeError) as ctx:
                merge.merge_clips([self.first, self.second], timeout=1)
            self.assertIn("timed out", str(ctx.exception))
        self.assertEqual(list(self.root.glob(".merge-*")), [])

        with mock.patch.object(
            merge, "probe_clip", side_effect=merge.MergeError("unreadable clip")
        ), mock.patch("clippiz.merge.shutil.which", return_value="/tools/ffmpeg"):
            with self.assertRaises(merge.MergeError) as ctx:
                merge.merge_clips([self.first, self.second])
            self.assertIn("unreadable clip", str(ctx.exception))

    def test_merge_accepts_custom_finders_and_runner(self) -> None:
        seen_cmds: list[list[str]] = []
        probe_payload = json.dumps(
            {
                "streams": [
                    {
                        "codec_type": "video",
                        "width": 160,
                        "height": 90,
                        "avg_frame_rate": "20/1",
                    }
                ],
                "format": {"duration": "0.6"},
            }
        )

        def runner(cmd, timeout=None):
            seen_cmds.append(list(cmd))
            if cmd[0].endswith("ffprobe"):
                return SimpleNamespace(returncode=0, stdout=probe_payload, stderr="")
            Path(cmd[-1]).write_bytes(b"custom-runner-merged")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        ffmpeg_calls: list[str] = []
        ffprobe_calls: list[str] = []

        def ffmpeg_finder(configured):
            ffmpeg_calls.append(configured)
            return Path("/bundle/ffmpeg.exe")

        def ffprobe_finder(configured):
            ffprobe_calls.append(configured)
            return Path("/bundle/ffprobe.exe")

        result = merge.merge_clips(
            [self.first, self.second],
            ffmpeg_finder=ffmpeg_finder,
            ffprobe_finder=ffprobe_finder,
            run_command=runner,
        )
        self.assertEqual(result, self.root / "First Clip ; 1-merged.mp4")
        self.assertEqual(result.read_bytes(), b"custom-runner-merged")
        self.assertEqual(ffmpeg_calls, [""])
        self.assertEqual(ffprobe_calls, ["", ""])
        self.assertEqual(seen_cmds[0][0], "/bundle/ffprobe.exe")
        self.assertEqual(seen_cmds[-1][0], "/bundle/ffmpeg.exe")
        self.assertEqual(len(seen_cmds), 3)

    @unittest.skipUnless(
        shutil.which("ffmpeg") and shutil.which("ffprobe"),
        "ffmpeg and ffprobe are required",
    )
    def test_real_ffmpeg_merge_with_different_sizes_and_audio(self) -> None:
        first = self.root / "A.mp4"
        second = self.root / "B.mp4"
        cmd_a = subprocess.run(
            [
                shutil.which("ffmpeg"),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=0.6:size=160x90:rate=20",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=0.6",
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
        self.assertEqual(cmd_a.returncode, 0, cmd_a.stderr)
        cmd_b = subprocess.run(
            [
                shutil.which("ffmpeg"),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=0.5:size=320x180:rate=30",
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
        self.assertEqual(cmd_b.returncode, 0, cmd_b.stderr)
        before_a = first.read_bytes()
        before_b = second.read_bytes()
        result = merge.merge_clips([first, second])
        self.assertEqual(result, self.root / "A-merged.mp4")
        self.assertTrue(result.is_file())
        self.assertEqual(result.stat().st_mode & 0o777, 0o600)
        info = merge.probe_clip(result)
        self.assertEqual((info["width"], info["height"]), (160, 90))
        self.assertTrue(info["has_audio"])
        self.assertGreater(info["duration"], 0.7)
        self.assertLess(info["duration"], 1.8)
        self.assertEqual(first.read_bytes(), before_a)
        self.assertEqual(second.read_bytes(), before_b)
        second_output = merge.merge_clips([first, second])
        self.assertEqual(second_output, self.root / "A-merged (2).mp4")
        self.assertTrue(second_output.is_file())


if __name__ == "__main__":
    unittest.main()
