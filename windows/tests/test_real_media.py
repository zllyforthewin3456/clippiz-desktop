from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from clippiz_win import config, library, player_utils, share, winutil
from clippiz_win.native_capture import NativeController


class _RunningProcess:
    def poll(self):
        return None

    def terminate(self):
        pass

    def wait(self, timeout=None):
        return 0

    def kill(self):
        pass


class RealMediaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.ffmpeg = winutil.find_ffmpeg_executable()
        if cls.ffmpeg is None:
            raise unittest.SkipTest("FFmpeg is not discoverable")
        cls.ffprobe = winutil.find_sibling_tool(cls.ffmpeg, "ffprobe")
        if cls.ffprobe is None:
            raise unittest.SkipTest("ffprobe is not discoverable")
        cls.tmp = tempfile.TemporaryDirectory(prefix="Clippiz real ")
        cls.root = Path(cls.tmp.name)
        cls.clips = cls.root / "Clips ünicode & space"
        cls.clips.mkdir()
        cls.media_a = cls.clips / "Replay ünicode & space.mp4"
        cls.media_b = cls.clips / "Clutch 2.mp4"
        cls.media_convert = cls.clips / "Convert me.mkv"
        cls._make_clip(cls.ffmpeg, cls.media_a, audio=True, duration=0.8)
        cls._make_clip(cls.ffmpeg, cls.media_b, audio=False, duration=0.6)
        cls._make_clip(cls.ffmpeg, cls.media_convert, audio=True, duration=0.7)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    @staticmethod
    def _digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    @classmethod
    def _run_ffmpeg(cls, args: list[str], *, timeout: float = 60.0) -> None:
        result = winutil.run_hidden([str(cls.ffmpeg), *args], timeout=timeout)
        if result.returncode != 0:
            raise AssertionError(
                f"ffmpeg failed ({result.returncode}): {result.stderr}"
            )

    @classmethod
    def _make_clip(
        cls, _ffmpeg: Path, path: Path, *, audio: bool, duration: float
    ) -> None:
        args = [
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=size=160x90:rate=15",
        ]
        if audio:
            args += [
                "-f",
                "lavfi",
                "-i",
                "sine=frequency=440:sample_rate=48000",
            ]
        args += [
            "-t",
            f"{duration:.2f}",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-pix_fmt",
            "yuv420p",
        ]
        if audio:
            args += ["-c:a", "aac", "-b:a", "64k"]
        args += ["-metadata", "artist=Synthetic demo creator", str(path)]
        cls._run_ffmpeg(args)

    def test_real_scan_duration_thumbnail_and_frame(self) -> None:
        clips = library.scan_clips(self.clips, include_metadata=True)
        by_name = {clip.name: clip for clip in clips}
        self.assertIn(self.media_a.name, by_name)
        self.assertIn(self.media_b.name, by_name)
        self.assertIn(self.media_convert.name, by_name)
        self.assertIsNotNone(by_name[self.media_a.name].duration)
        self.assertGreater(by_name[self.media_a.name].duration, 0.4)

        thumbs = self.root / "thumbs"
        thumb = library.thumbnail_path(self.media_a, thumbs, width=160)
        self.assertIsNotNone(thumb)
        self.assertTrue(thumb and thumb.is_file())
        self.assertGreater(thumb.stat().st_size, 100)
        self.assertEqual(thumb.read_bytes()[:2], b"\xff\xd8")
        # Cached path is reused.
        self.assertEqual(library.thumbnail_path(self.media_a, thumbs, width=160), thumb)

        before = self._digest(self.media_a)
        frame = library.extract_frame(self.media_a, 0.2)
        self.assertTrue(frame.is_file())
        self.assertGreater(frame.stat().st_size, 100)
        self.assertEqual(frame.read_bytes()[:2], b"\xff\xd8")
        self.assertEqual(self._digest(self.media_a), before)

    def test_real_trim_and_merge_normalize_and_preserve_sources(self) -> None:
        before_a = self._digest(self.media_a)
        before_b = self._digest(self.media_b)
        duration = library.probe_duration(self.media_a)
        self.assertIsNotNone(duration)
        assert duration is not None
        trimmed = library.trim_clip(
            self.media_a,
            start=0.05,
            end=min(0.55, duration - 0.05),
            duration=duration,
        )
        self.assertTrue(trimmed.is_file())
        self.assertIn("-trimmed", trimmed.name)
        info = player_utils.probe_media(trimmed)
        self.assertEqual((info["width"], info["height"]), (160, 90))
        self.assertGreater(info["duration"], 0.2)

        merged = library.merge_clips([self.media_a, self.media_b])
        self.assertTrue(merged.is_file())
        self.assertIn("-merged", merged.name)
        merged_info = player_utils.probe_media(merged)
        self.assertEqual((merged_info["width"], merged_info["height"]), (160, 90))
        self.assertGreater(merged_info["duration"], 0.8)
        self.assertEqual(self._digest(self.media_a), before_a)
        self.assertEqual(self._digest(self.media_b), before_b)

    def test_real_share_conversion_reuses_cache_without_touching_source(self) -> None:
        before = self._digest(self.media_convert)
        share_dir = self.root / "share"
        converted = share.prepare_mp4_for_paste(
            self.media_convert, share_dir=share_dir
        )
        self.assertEqual(converted.suffix.lower(), ".mp4")
        self.assertTrue(converted.is_file())
        self.assertGreater(converted.stat().st_size, 100)
        info = player_utils.probe_media(converted)
        self.assertEqual((info["width"], info["height"]), (160, 90))
        self.assertEqual(
            share.prepare_mp4_for_paste(self.media_convert, share_dir=share_dir),
            converted,
        )
        self.assertEqual(self._digest(self.media_convert), before)
        for source in (self.media_a, self.media_convert):
            with self.subTest(source=source.suffix):
                prepared = share.prepare_mp4_for_paste(source, share_dir=share_dir)
                result = winutil.run_hidden(
                    [str(self.ffprobe), "-v", "error", "-show_entries",
                     "format_tags=artist", "-of", "default=nw=1", str(prepared)]
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("Synthetic demo creator", result.stdout)

    def test_real_native_controller_save_concats_ts_segments(self) -> None:
        ring_root = self.root / "ring"
        session = ring_root / "session_test"
        session.mkdir(parents=True)
        for index in range(3):
            segment = session / f"seg_{index:05d}.ts"
            self._run_ffmpeg(
                [
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-y",
                    "-f",
                    "lavfi",
                    "-i",
                    "testsrc2=size=160x90:rate=15",
                    "-f",
                    "lavfi",
                    "-i",
                    "sine=frequency=550:sample_rate=48000",
                    "-t",
                    "0.3",
                    "-c:v",
                    "libx264",
                    "-preset",
                    "ultrafast",
                    "-pix_fmt",
                    "yuv420p",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "64k",
                    "-f",
                    "mpegts",
                    str(segment),
                ]
            )
        clips_dir = self.root / "saved clips"
        cfg = config.normalize_config(
            {
                "clips_dir": str(clips_dir),
                "buffer_seconds": 30,
                "capture_fps": 60,
                "capture_bitrate_kbps": 12000,
            }
        )
        controller = NativeController(
            ffmpeg_finder=lambda _configured: self.ffmpeg,
            ring_root_factory=lambda: ring_root,
            sleep=lambda _seconds: None,
            startup_check_seconds=0.0,
            segment_seconds=0.3,
        )
        controller._cfg = dict(cfg)
        controller._process = _RunningProcess()
        controller._session_dir = session
        controller._ffmpeg_path = str(self.ffmpeg)
        controller._state = "running"
        controller._message = "running"
        try:
            saved = Path(controller.save(cfg))
            self.assertTrue(saved.is_file())
            self.assertGreater(saved.stat().st_size, 100)
            info = player_utils.probe_media(saved)
            self.assertEqual((info["width"], info["height"]), (160, 90))
            self.assertGreater(info["duration"], 0.2)
            status = controller.status()
            self.assertEqual(status["saved_counter"], 1)
            self.assertEqual(status["last_saved_path"], str(saved))
        finally:
            controller.disconnect()


if __name__ == "__main__":
    unittest.main()
