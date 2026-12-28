"""Unit tests for clipboard sharing (MP4 copy/conversion helpers)."""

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

from clippiz import share  # noqa: E402

TESTS_TMP = PROJECT / "tests" / "tmp"

FAKE_FFMPEG = r'''#!{python}
import json, os, sys
argv = sys.argv[1:]
log = os.environ.get("FAKE_FFMPEG_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(argv) + "\n")
if os.environ.get("FAKE_FFMPEG_FAIL") == "1":
    print("simulated ffmpeg failure", file=sys.stderr)
    sys.exit(3)
out = argv[-1]
with open(out, "wb") as fh:
    fh.write(b"fake-converted-mp4")
'''


class ShareTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(
            tempfile.mkdtemp(prefix="share_tests_", dir=TESTS_TMP)
        )
        self.share_dir = self.root / "cache" / "share"

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def _fake_ffmpeg(self) -> Path:
        script = self.root / "fake-ffmpeg"
        script.write_text(
            FAKE_FFMPEG.replace("{python}", sys.executable), encoding="utf-8"
        )
        script.chmod(0o755)
        return script

    def test_file_uri_and_clipboard_payloads(self) -> None:
        clip = self.root / "My Clip é.mp4"
        clip.write_bytes(b"x")
        uri = clip.resolve().as_uri()
        self.assertTrue(uri.startswith("file://"))
        self.assertIn("%20", uri)
        payloads = dict(share.clipboard_mime_data(clip))
        self.assertEqual(payloads["text/uri-list"], (uri + "\r\n").encode())
        self.assertEqual(
            payloads["x-special/gnome-copied-files"],
            ("copy\n" + uri).encode(),
        )
        second = self.root / "Second.mp4"
        second.write_bytes(b"y")
        second_uri = second.resolve().as_uri()
        multi = dict(share.clipboard_mime_data_many([clip, second]))
        self.assertEqual(
            multi["text/uri-list"],
            (uri + "\r\n" + second_uri + "\r\n").encode(),
        )
        self.assertEqual(
            multi["x-special/gnome-copied-files"],
            ("copy\n" + uri + "\n" + second_uri).encode(),
        )
        with self.assertRaises(ValueError):
            share.clipboard_mime_data_many([])

    def test_mp4_is_returned_as_is_without_ffmpeg(self) -> None:
        clip = self.root / "Already.mp4"
        clip.write_bytes(b"original-mp4")
        with mock.patch(
            "clippiz.share.shutil.which",
            side_effect=AssertionError("ffmpeg should not be needed"),
        ):
            result = share.prepare_mp4_for_paste(clip, share_dir=self.share_dir)
        self.assertEqual(result, clip)
        self.assertEqual(clip.read_bytes(), b"original-mp4")
        self.assertFalse(self.share_dir.exists())

    def test_non_mp4_converts_privately_and_reuses_cache(self) -> None:
        source = self.root / "clip ; name.mkv"
        source.write_bytes(b"source-video")
        fake_ffmpeg = self._fake_ffmpeg()
        log = self.root / "ffmpeg.log"
        env = {**os.environ, "FAKE_FFMPEG_LOG": str(log)}
        with mock.patch.dict(os.environ, env), mock.patch(
            "clippiz.share.shutil.which", return_value=str(fake_ffmpeg)
        ):
            result = share.prepare_mp4_for_paste(
                source, share_dir=self.share_dir
            )
            self.assertTrue(result.is_file())
            self.assertEqual(result.parent, self.share_dir)
            self.assertEqual(result.suffix, ".mp4")
            self.assertEqual(result.read_bytes(), b"fake-converted-mp4")
            self.assertEqual(result.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.share_dir.stat().st_mode & 0o777, 0o700)
            self.assertEqual(source.read_bytes(), b"source-video")
            lines = log.read_text(encoding="utf-8").splitlines()
            self.assertEqual(len(lines), 1)
            argv = json.loads(lines[0])
            self.assertIn(str(source), argv)  # path with spaces/semicolon intact
            self.assertIn("libx264", argv)
            self.assertIn("+faststart", argv)
            output_arg = Path(argv[-1])
            self.assertEqual(output_arg.parent, self.share_dir)
            self.assertEqual(output_arg.suffix, ".mp4")
            self.assertNotEqual(output_arg, result)  # ffmpeg writes a temp file

            # Reusing the cached conversion does not run ffmpeg again and
            # re-tightens permissive cache permissions.
            result.chmod(0o644)
            again = share.prepare_mp4_for_paste(
                source, share_dir=self.share_dir
            )
            self.assertEqual(again, result)
            self.assertEqual(again.stat().st_mode & 0o777, 0o600)
            self.assertEqual(
                len(log.read_text(encoding="utf-8").splitlines()), 1
            )

            # Changing the source creates a separate conversion.
            source.write_bytes(b"changed-source-video")
            changed = share.prepare_mp4_for_paste(
                source, share_dir=self.share_dir
            )
            self.assertNotEqual(changed, result)
            self.assertEqual(
                len(log.read_text(encoding="utf-8").splitlines()), 2
            )

    def test_conversion_failure_cleans_temp_files(self) -> None:
        source = self.root / "broken.mkv"
        source.write_bytes(b"not-video")
        fake_ffmpeg = self._fake_ffmpeg()
        env = {**os.environ, "FAKE_FFMPEG_FAIL": "1"}
        with mock.patch.dict(os.environ, env), mock.patch(
            "clippiz.share.shutil.which", return_value=str(fake_ffmpeg)
        ):
            with self.assertRaises(share.ShareError) as ctx:
                share.prepare_mp4_for_paste(source, share_dir=self.share_dir)
            self.assertIn("simulated ffmpeg failure", str(ctx.exception))
        self.assertEqual(list(self.share_dir.glob("*")), [])
        self.assertTrue(source.exists())

    def test_missing_ffmpeg_and_timeout(self) -> None:
        source = self.root / "clip.mkv"
        source.write_bytes(b"x")
        with mock.patch("clippiz.share.shutil.which", return_value=None):
            with self.assertRaises(share.ShareError) as ctx:
                share.prepare_mp4_for_paste(source, share_dir=self.share_dir)
            self.assertIn("ffmpeg is not installed", str(ctx.exception))
        with mock.patch(
            "clippiz.share.shutil.which", return_value="/usr/bin/ffmpeg"
        ), mock.patch(
            "clippiz.share.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd=["ffmpeg"], timeout=1),
        ):
            with self.assertRaises(share.ShareError) as ctx:
                share.prepare_mp4_for_paste(
                    source, share_dir=self.share_dir, timeout=1
                )
            self.assertIn("timed out", str(ctx.exception))
        self.assertEqual(list(self.share_dir.glob("*")), [])
        missing = self.root / "missing.mp4"
        with self.assertRaises(share.ShareError):
            share.prepare_mp4_for_paste(missing, share_dir=self.share_dir)

    def test_prune_share_cache_limits_age_count_and_symlinks(self) -> None:
        self.share_dir.mkdir(parents=True)
        now = 1_800_000_000.0
        files = {}
        for name, age_days in (
            ("old.mp4", 10),
            ("newer.mp4", 2),
            ("newest.mp4", 0.5),
            ("extra.mp4", 3),
        ):
            path = self.share_dir / name
            path.write_bytes(b"x")
            stamp = now - age_days * 86400
            os.utime(path, (stamp, stamp))
            files[name] = path
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"target")
        link = self.share_dir / "link.mp4"
        link.symlink_to(outside)
        keep = files["old.mp4"]
        with mock.patch("clippiz.share.time.time", return_value=now):
            removed = share.prune_share_cache(
                self.share_dir,
                keep=keep,
                max_files=2,
                max_age_days=0,
            )
            removed_names = {p.name for p in removed}
            self.assertEqual(removed_names, {"extra.mp4"})
            self.assertTrue(files["newest.mp4"].exists())
            self.assertTrue(files["newer.mp4"].exists())
            self.assertTrue(files["old.mp4"].exists())
            removed_old = share.prune_share_cache(
                self.share_dir,
                max_files=10,
                max_age_days=7,
            )
            self.assertEqual({p.name for p in removed_old}, {"old.mp4"})
            self.assertFalse(files["old.mp4"].exists())
            self.assertTrue(files["newer.mp4"].exists())
        self.assertTrue(link.is_symlink())
        self.assertTrue(outside.exists())

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg is required")
    def test_real_ffmpeg_conversion(self) -> None:
        source = self.root / "RealSource.mkv"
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
                "testsrc=duration=0.6:size=160x90:rate=15",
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
        result = share.prepare_mp4_for_paste(source, share_dir=self.share_dir)
        self.assertNotEqual(result, source)
        self.assertTrue(result.is_file())
        self.assertGreater(result.stat().st_size, 0)
        self.assertTrue(source.exists())
        self.assertEqual(result.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
