"""Unit tests for extracting still frames from clips."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

from clippiz import frame  # noqa: E402

TESTS_TMP = PROJECT / "tests" / "tmp"

FAKE_FFMPEG = r'''#!{python}
import json, os, sys
argv = sys.argv[1:]
log = os.environ.get("FAKE_FRAME_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(argv) + "\n")
if os.environ.get("FAKE_FRAME_FAIL") == "1":
    print("simulated frame failure", file=sys.stderr)
    sys.exit(3)
out = argv[-1]
with open(out, "wb") as fh:
    fh.write(b"\xff\xd8\xff\xd9fake-jpeg")
'''


class FrameTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(
            tempfile.mkdtemp(prefix="frame_tests_", dir=TESTS_TMP)
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def _fake_ffmpeg(self) -> Path:
        script = self.root / "fake-ffmpeg"
        script.write_text(
            FAKE_FFMPEG.replace("{python}", sys.executable), encoding="utf-8"
        )
        script.chmod(0o755)
        return script

    def test_frame_output_name_is_readable_and_bounded(self) -> None:
        self.assertEqual(
            frame.frame_output_name(self.root / "Clip.mkv", 0.2),
            "Clip-frame-0m00s.jpg",
        )
        self.assertEqual(
            frame.frame_output_name(self.root / "Clip.mp4", 65.9),
            "Clip-frame-1m05s.jpg",
        )
        self.assertEqual(
            frame.frame_output_name(self.root / "Clip.mp4", float("nan")),
            "Clip-frame-0m00s.jpg",
        )
        long_name = self.root / ("é" * 140 + ".mp4")
        result = frame.frame_output_name(long_name, 12.0)
        self.assertTrue(result.endswith("-frame-0m12s.jpg"))
        self.assertLessEqual(len(result.encode("utf-8")), 255)

    def test_extract_frame_runs_ffmpeg_and_avoids_overwrite(self) -> None:
        source = self.root / "My Clip ; 1.mp4"
        source.write_bytes(b"original-clip")
        fake_ffmpeg = self._fake_ffmpeg()
        log = self.root / "ffmpeg.log"
        env = {**os.environ, "FAKE_FRAME_LOG": str(log)}
        with mock.patch.dict(os.environ, env), mock.patch(
            "clippiz.frame.shutil.which", return_value=str(fake_ffmpeg)
        ):
            first = frame.extract_frame(source, 1.5)
            self.assertEqual(first, self.root / "My Clip ; 1-frame-0m01s.jpg")
            self.assertTrue(first.read_bytes().startswith(b"\xff\xd8"))
            self.assertEqual(first.stat().st_mode & 0o777, 0o600)
            self.assertEqual(source.read_bytes(), b"original-clip")
            self.assertEqual(list(self.root.glob(".frame-*")), [])

            lines = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            argv = json.loads(lines[0])
            self.assertEqual(argv[argv.index("-ss") + 1], "1.500")
            self.assertEqual(argv[argv.index("-i") + 1], str(source))
            self.assertEqual(argv[argv.index("-frames:v") + 1], "1")
            self.assertIn("-an", argv)
            temp_output = Path(argv[-1])
            self.assertEqual(temp_output.parent, self.root)
            self.assertEqual(temp_output.suffix, ".jpg")
            self.assertFalse(temp_output.exists())

            second = frame.extract_frame(source, 1.5)
            self.assertEqual(
                second, self.root / "My Clip ; 1-frame-0m01s (2).jpg"
            )
            self.assertEqual(first.read_bytes(), second.read_bytes())
            self.assertEqual(
                len(log.read_text(encoding="utf-8").splitlines()), 2
            )

    def test_frame_failure_cleans_temp_file_and_keeps_source(self) -> None:
        source = self.root / "Broken.mp4"
        source.write_bytes(b"source")
        fake_ffmpeg = self._fake_ffmpeg()
        env = {**os.environ, "FAKE_FRAME_FAIL": "1"}
        with mock.patch.dict(os.environ, env), mock.patch(
            "clippiz.frame.shutil.which", return_value=str(fake_ffmpeg)
        ):
            with self.assertRaises(frame.FrameError) as ctx:
                frame.extract_frame(source, 0.5)
            self.assertIn("simulated frame failure", str(ctx.exception))
        self.assertEqual(source.read_bytes(), b"source")
        self.assertEqual(list(self.root.glob(".frame-*")), [])
        self.assertEqual(list(self.root.glob("*.jpg")), [])

    def test_extract_frame_validates_inputs_ffmpeg_and_timeout(self) -> None:
        source = self.root / "real.mp4"
        source.write_bytes(b"x")
        with mock.patch("clippiz.frame.shutil.which", return_value="/usr/bin/ffmpeg"):
            for position in (-1.0, float("nan"), float("inf"), "bad"):
                with self.subTest(position=position):
                    with self.assertRaises(frame.FrameError):
                        frame.extract_frame(source, position)  # type: ignore[arg-type]
            with self.assertRaises(frame.FrameError):
                frame.extract_frame(self.root / "missing.mp4", 0.5)
            link = self.root / "link.mp4"
            link.symlink_to(source)
            with self.assertRaises(frame.FrameError):
                frame.extract_frame(link, 0.5)

        with mock.patch("clippiz.frame.shutil.which", return_value=None):
            with self.assertRaises(frame.FrameError) as ctx:
                frame.extract_frame(source, 0.5)
            self.assertIn("ffmpeg is not installed", str(ctx.exception))

        with mock.patch(
            "clippiz.frame.shutil.which", return_value="/usr/bin/ffmpeg"
        ), mock.patch(
            "clippiz.frame.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["ffmpeg"], timeout=1),
        ):
            with self.assertRaises(frame.FrameError) as ctx:
                frame.extract_frame(source, 0.5, timeout=1)
            self.assertIn("timed out", str(ctx.exception))
        self.assertEqual(list(self.root.glob(".frame-*")), [])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
    def test_real_ffmpeg_frame_extraction(self) -> None:
        source = self.root / "RealFrame.mp4"
        create = subprocess.run(
            [
                shutil.which("ffmpeg"),
                "-hide_banner",
                "-loglevel",
                "error",
                "-y",
                "-f",
                "lavfi",
                "-i",
                "testsrc=duration=1.2:size=160x90:rate=15",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                str(source),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(create.returncode, 0, create.stderr)
        before = source.read_bytes()
        result = frame.extract_frame(source, 0.5)
        self.assertEqual(result, self.root / "RealFrame-frame-0m00s.jpg")
        self.assertTrue(result.is_file())
        self.assertGreater(result.stat().st_size, 500)
        self.assertTrue(result.read_bytes().startswith(b"\xff\xd8"))
        self.assertEqual(result.stat().st_mode & 0o777, 0o600)
        self.assertEqual(source.read_bytes(), before)
        with self.assertRaises(frame.FrameError) as ctx:
            frame.extract_frame(source, 99.0)
        self.assertIn("No video frame", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
