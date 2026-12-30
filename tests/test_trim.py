"""Unit tests for trimming clips into new MP4 files."""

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

from clippiz import trim  # noqa: E402

TESTS_TMP = PROJECT / "tests" / "tmp"

FAKE_FFMPEG = r'''#!{python}
import json, os, sys
argv = sys.argv[1:]
log = os.environ.get("FAKE_TRIM_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(argv) + "\n")
if os.environ.get("FAKE_TRIM_FAIL") == "1":
    print("simulated trim failure", file=sys.stderr)
    sys.exit(3)
out = argv[-1]
with open(out, "wb") as fh:
    fh.write(b"fake-trimmed-mp4")
'''


class TrimTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(
            tempfile.mkdtemp(prefix="trim_tests_", dir=TESTS_TMP)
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

    def test_validate_trim_range(self) -> None:
        self.assertEqual(trim.validate_trim_range(0.5, 1.5), (0.5, 1.5))
        self.assertEqual(
            trim.validate_trim_range(0.5, 1.5, duration=2.0), (0.5, 1.5)
        )
        # Tiny ffprobe rounding above the reported duration is clamped.
        self.assertEqual(
            trim.validate_trim_range(0.5, 2.02, duration=2.0), (0.5, 2.0)
        )
        for start, end, duration in (
            (-0.1, 1.0, 2.0),
            (1.0, 1.0, 2.0),
            (1.5, 1.0, 2.0),
            (0.0, 0.05, 2.0),
            (2.0, 2.5, 2.0),
            (0.5, 2.5, 2.0),
            (0.0, 2.0, 2.0),
            (0.0, 2.04, 2.0),
            (float("nan"), 1.0, 2.0),
            (0.0, float("inf"), 2.0),
        ):
            with self.subTest(start=start, end=end, duration=duration):
                with self.assertRaises(trim.TrimError):
                    trim.validate_trim_range(start, end, duration)
        with self.assertRaises(trim.TrimError):
            trim.validate_trim_range("bad", 1.0)  # type: ignore[arg-type]

    def test_output_name_is_safe_and_bounded(self) -> None:
        self.assertEqual(trim.output_name(self.root / "Clip.mkv"), "Clip-trimmed.mp4")
        self.assertEqual(trim.output_name(self.root / ".mp4"), "mp4-trimmed.mp4")
        long_name = self.root / ("é" * 140 + ".mp4")
        result = trim.output_name(long_name)
        self.assertTrue(result.endswith("-trimmed.mp4"))
        self.assertLessEqual(len(result.encode("utf-8")), 255)

    def test_trim_runs_ffmpeg_and_avoids_overwriting(self) -> None:
        source = self.root / "My Clip ; 1.mkv"
        source.write_bytes(b"original-content")
        fake_ffmpeg = self._fake_ffmpeg()
        log = self.root / "ffmpeg.log"
        env = {**os.environ, "FAKE_TRIM_LOG": str(log)}
        with mock.patch.dict(os.environ, env), mock.patch(
            "clippiz.trim.shutil.which", return_value=str(fake_ffmpeg)
        ):
            first = trim.trim_clip(source, start=0.5, end=1.5, duration=2.0)
            self.assertEqual(first, self.root / "My Clip ; 1-trimmed.mp4")
            self.assertEqual(first.read_bytes(), b"fake-trimmed-mp4")
            self.assertEqual(first.stat().st_mode & 0o777, 0o600)
            self.assertEqual(source.read_bytes(), b"original-content")
            self.assertEqual(list(self.root.glob(".trim-*")), [])

            lines = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            argv = json.loads(lines[0])
            self.assertEqual(argv[argv.index("-ss") + 1], "0.500")
            self.assertEqual(argv[argv.index("-i") + 1], str(source))
            self.assertEqual(argv[argv.index("-t") + 1], "1.000")
            self.assertEqual(argv[argv.index("-c:v") + 1], "libx264")
            self.assertEqual(argv[argv.index("-c:a") + 1], "aac")
            self.assertIn("+faststart", argv)
            self.assertEqual(argv[-3:-1], ["-f", "mp4"])
            temp_output = Path(argv[-1])
            self.assertEqual(temp_output.parent, self.root)
            self.assertFalse(temp_output.exists())

            second = trim.trim_clip(source, start=0.2, end=1.2, duration=2.0)
            self.assertEqual(second, self.root / "My Clip ; 1-trimmed (2).mp4")
            self.assertEqual(first.read_bytes(), b"fake-trimmed-mp4")
            self.assertEqual(second.read_bytes(), b"fake-trimmed-mp4")
            self.assertEqual(
                len(log.read_text(encoding="utf-8").splitlines()), 2
            )

    def test_trim_failure_cleans_temp_file_and_keeps_source(self) -> None:
        source = self.root / "Broken.mp4"
        source.write_bytes(b"source")
        fake_ffmpeg = self._fake_ffmpeg()
        env = {**os.environ, "FAKE_TRIM_FAIL": "1"}
        with mock.patch.dict(os.environ, env), mock.patch(
            "clippiz.trim.shutil.which", return_value=str(fake_ffmpeg)
        ):
            with self.assertRaises(trim.TrimError) as ctx:
                trim.trim_clip(source, start=0.1, end=0.8, duration=1.0)
            self.assertIn("simulated trim failure", str(ctx.exception))
        self.assertEqual(source.read_bytes(), b"source")
        self.assertEqual(
            sorted(p.name for p in self.root.iterdir()),
            ["Broken.mp4", "fake-ffmpeg"],
        )

    def test_trim_validates_source_ffmpeg_and_timeout(self) -> None:
        missing = self.root / "missing.mp4"
        with mock.patch("clippiz.trim.shutil.which", return_value="/usr/bin/ffmpeg"):
            with self.assertRaises(trim.TrimError):
                trim.trim_clip(missing, start=0.1, end=0.5)

        real = self.root / "real.mp4"
        real.write_bytes(b"x")
        link = self.root / "link.mp4"
        link.symlink_to(real)
        with mock.patch("clippiz.trim.shutil.which", return_value="/usr/bin/ffmpeg"):
            with self.assertRaises(trim.TrimError):
                trim.trim_clip(link, start=0.1, end=0.5)

        with mock.patch("clippiz.trim.shutil.which", return_value=None):
            with self.assertRaises(trim.TrimError) as ctx:
                trim.trim_clip(real, start=0.1, end=0.5)
            self.assertIn("ffmpeg is not installed", str(ctx.exception))

        with mock.patch(
            "clippiz.trim.shutil.which", return_value="/usr/bin/ffmpeg"
        ), mock.patch(
            "clippiz.trim.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["ffmpeg"], timeout=1),
        ):
            with self.assertRaises(trim.TrimError) as ctx:
                trim.trim_clip(real, start=0.1, end=0.5, timeout=1)
            self.assertIn("timed out", str(ctx.exception))
        self.assertEqual(list(self.root.glob(".trim-*")), [])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
    def test_real_ffmpeg_trim(self) -> None:
        if not shutil.which("ffprobe"):
            self.skipTest("ffprobe is required")
        source = self.root / "RealSource.mp4"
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
                "testsrc=duration=2.0:size=160x90:rate=20",
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:duration=2.0",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-c:a",
                "aac",
                "-shortest",
                str(source),
            ],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(create.returncode, 0, create.stderr)
        before = source.read_bytes()
        result = trim.trim_clip(source, start=0.4, end=1.4, duration=2.0)
        self.assertEqual(result, self.root / "RealSource-trimmed.mp4")
        self.assertTrue(result.is_file())
        self.assertGreater(result.stat().st_size, 0)
        self.assertEqual(result.stat().st_mode & 0o777, 0o600)
        self.assertEqual(source.read_bytes(), before)
        probe = subprocess.run(
            [
                shutil.which("ffprobe"),
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=nw=1:nk=1",
                str(result),
            ],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(probe.returncode, 0, probe.stderr)
        duration = float(probe.stdout.strip())
        self.assertGreater(duration, 0.6)
        self.assertLess(duration, 1.6)


if __name__ == "__main__":
    unittest.main()
