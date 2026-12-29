from __future__ import annotations

import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from clippiz_win import library, player_state, player_utils, winutil


class PlayerStateTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.positions = self.root / "player_positions.json"
        self.clip = self.root / "clips" / "Replay.mp4"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_resume_position_thresholds(self) -> None:
        self.assertEqual(player_state.resume_position(12.0, 60.0), 12.0)
        self.assertEqual(player_state.resume_position(0.5, 60.0), 0.0)
        self.assertEqual(player_state.resume_position(59.0, 60.0), 0.0)
        self.assertEqual(player_state.resume_position(float("nan"), 60.0), 0.0)
        self.assertEqual(player_state.resume_position(2.0, 0.0), 0.0)
        self.assertEqual(player_state.resume_position("bad", 60.0), 0.0)

    def test_roundtrip_clear_validation_and_bound(self) -> None:
        self.assertTrue(
            player_state.save_position(self.clip, 12.5, self.positions)
        )
        self.assertEqual(
            player_state.get_position(self.clip, self.positions), 12.5
        )
        self.assertEqual(
            player_state.resume_position_for(self.clip, 60.0, self.positions),
            12.5,
        )
        if os.name != "nt":
            self.assertEqual(
                self.positions.stat().st_mode & 0o777, 0o600
            )
        self.assertTrue(player_state.clear_position(self.clip, self.positions))
        self.assertEqual(
            player_state.get_position(self.clip, self.positions), 0.0
        )
        # Invalid entries are ignored and invalid saves rejected.
        self.assertFalse(
            player_state.save_position(self.clip, "bad", self.positions)
        )
        self.assertFalse(
            player_state.save_position(self.clip, float("inf"), self.positions)
        )
        self.assertFalse(
            player_state.save_position(self.clip, -1, self.positions)
        )
        self.positions.write_text(
            '{"ok.mp4": 3.0, "bool.mp4": true, "bad.mp4": "x", "neg.mp4": -2}',
            encoding="utf-8",
        )
        self.assertEqual(
            player_state.load_positions(self.positions), {"ok.mp4": 3.0}
        )
        self.positions.write_text("{broken", encoding="utf-8")
        self.assertEqual(player_state.load_positions(self.positions), {})
        for index in range(player_state.MAX_POSITIONS + 5):
            self.assertTrue(
                player_state.save_position(
                    self.root / f"clip{index}.mp4",
                    float(index + 1),
                    self.positions,
                )
            )
        saved = player_state.load_positions(self.positions)
        self.assertEqual(len(saved), player_state.MAX_POSITIONS)
        self.assertNotIn(str(self.root / "clip0.mp4"), saved)
        self.assertIn(
            str(self.root / f"clip{player_state.MAX_POSITIONS + 4}.mp4"),
            saved,
        )

    def test_move_remap_prefix_clear_and_prune_helpers(self) -> None:
        old = self.root / "clips" / "Old.mp4"
        moved = self.root / "clips" / "Funny" / "New.mp4"
        other = self.root / "clips" / "Other.mp4"
        player_state.save_position(old, 5.0, self.positions)
        player_state.save_position(other, 9.0, self.positions)
        self.assertTrue(player_state.move_position(old, moved, self.positions))
        self.assertEqual(player_state.get_position(old, self.positions), 0.0)
        self.assertEqual(player_state.get_position(moved, self.positions), 5.0)

        category_old = self.root / "clips" / "Funny"
        category_new = self.root / "clips" / "Clutch"
        remapped = self.root / "clips" / "Clutch" / "New.mp4"
        self.assertEqual(
            player_state.remap_prefix_positions(
                category_old, category_new, self.positions
            ),
            1,
        )
        self.assertEqual(player_state.get_position(remapped, self.positions), 5.0)
        stale = player_state.prune_missing_positions(
            [remapped], self.positions
        )
        self.assertEqual(stale, [str(other)])
        self.assertEqual(player_state.load_positions(self.positions), {str(remapped): 5.0})
        self.assertEqual(player_state.clear_all_positions(self.positions), 1)
        self.assertEqual(player_state.load_positions(self.positions), {})


class PlayerUtilsTests(unittest.TestCase):
    def test_frame_rate_and_media_info_formatting(self) -> None:
        self.assertAlmostEqual(
            player_utils.parse_frame_rate("30000/1001"), 29.97, places=2
        )
        self.assertEqual(player_utils.parse_frame_rate("60"), 60.0)
        self.assertEqual(player_utils.parse_frame_rate("0/0"), 0.0)
        self.assertEqual(player_utils.parse_frame_rate("bogus"), 0.0)
        self.assertEqual(
            player_utils.format_media_info(
                {
                    "width": 1920,
                    "height": 1080,
                    "fps": 59.94,
                    "video_codec": "h264",
                    "audio_codec": "aac",
                }
            ),
            "1920×1080 · 59.94 fps · H.264 · AAC",
        )
        self.assertEqual(player_utils.format_media_info({}), "")
        self.assertEqual(
            player_utils.format_playback_speed(0.25), "0.25×"
        )
        self.assertEqual(player_utils.next_playback_speed(1.0), 1.5)
        self.assertEqual(player_utils.next_playback_speed(2.0), 0.25)

    def test_probe_media_with_runner_and_finder(self) -> None:
        payload = (
            '{"streams":['
            '{"codec_type":"video","codec_name":"h264","width":1280,"height":720,'
            '"avg_frame_rate":"60/1","duration":"2.0"},'
            '{"codec_type":"audio","codec_name":"aac","duration":"2.0"}'
            '],"format":{"duration":"2.5"}}'
        )
        calls: list[list[str]] = []

        def runner(cmd, timeout=0):
            calls.append(list(cmd))
            return SimpleNamespace(returncode=0, stdout=payload, stderr="")

        info = player_utils.probe_media(
            Path("C:/Clips/Clip.mp4"),
            ffprobe_finder=lambda _configured: Path("C:/Tools/ffprobe.exe"),
            run_command=runner,
        )
        self.assertEqual(info["width"], 1280)
        self.assertEqual(info["height"], 720)
        self.assertEqual(info["fps"], 60.0)
        self.assertEqual(info["video_codec"], "h264")
        self.assertEqual(info["audio_codec"], "aac")
        self.assertTrue(info["has_audio"])
        self.assertEqual(info["duration"], 2.5)
        self.assertEqual(Path(calls[0][0]), Path("C:/Tools/ffprobe.exe"))

        with self.assertRaises(RuntimeError):
            player_utils.probe_media(
                Path("C:/Clips/Clip.mp4"),
                ffprobe_finder=lambda _configured: None,
                run_command=runner,
            )
        with self.assertRaises(RuntimeError):
            player_utils.probe_media(
                Path("C:/Clips/Clip.mp4"),
                ffprobe_finder=lambda _configured: Path("C:/Tools/ffprobe.exe"),
                run_command=lambda cmd, timeout=0: SimpleNamespace(
                    returncode=1, stdout="", stderr="bad input"
                ),
            )


class FrameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_frame_output_name_and_shared_extract(self) -> None:
        source = self.root / "Clip.mkv"
        source.write_bytes(b"video")
        self.assertEqual(
            library.frame_output_name(source, 65.9), "Clip-frame-1m05s.jpg"
        )
        calls: list[list[str]] = []

        def fake_run(cmd, timeout=None):
            calls.append(list(cmd))
            Path(cmd[-1]).write_bytes(b"\xff\xd8\xff\xd9fake-jpeg")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        with mock.patch.object(
            winutil,
            "find_ffmpeg_executable",
            return_value=Path("C:/Tools/ffmpeg.exe"),
        ):
            first = library.extract_frame(
                source, 1.5, run_command=fake_run
            )
            second = library.extract_frame(
                source, 1.5, run_command=fake_run
            )
        self.assertEqual(first, self.root / "Clip-frame-0m01s.jpg")
        self.assertEqual(second, self.root / "Clip-frame-0m01s (2).jpg")
        self.assertTrue(first.read_bytes().startswith(b"\xff\xd8"))
        self.assertEqual(source.read_bytes(), b"video")
        cmd = calls[0]
        self.assertEqual(Path(cmd[0]), Path("C:/Tools/ffmpeg.exe"))
        self.assertEqual(cmd[cmd.index("-ss") + 1], "1.500")
        self.assertEqual(cmd[cmd.index("-frames:v") + 1], "1")
        self.assertIn("-an", cmd)
        self.assertEqual(list(self.root.glob(".frame-*")), [])

    def test_frame_failure_missing_ffmpeg_and_symlink(self) -> None:
        source = self.root / "Clip.mp4"
        source.write_bytes(b"video")
        with mock.patch.object(
            winutil,
            "find_ffmpeg_executable",
            return_value=Path("C:/Tools/ffmpeg.exe"),
        ):
            with self.assertRaises(Exception) as ctx:
                library.extract_frame(
                    source,
                    1.0,
                    run_command=lambda cmd, timeout=None: SimpleNamespace(
                        returncode=2, stdout="", stderr="boom"
                    ),
                )
            self.assertIn("boom", str(ctx.exception))
            # Exit code 0 with no output (e.g. seeking past the last frame)
            # reports a friendly no-frame error.
            with self.assertRaises(Exception) as ctx:
                library.extract_frame(
                    source,
                    99.0,
                    run_command=lambda cmd, timeout=None: SimpleNamespace(
                        returncode=0, stdout="", stderr=""
                    ),
                )
            self.assertIn(
                "No video frame is available at that position.",
                str(ctx.exception),
            )
        self.assertEqual(source.read_bytes(), b"video")
        self.assertEqual(list(self.root.glob(".frame-*")), [])

        with mock.patch.object(
            winutil, "find_ffmpeg_executable", return_value=None
        ):
            with self.assertRaises(Exception):
                library.extract_frame(source, 0.5)
        link = self.root / "link.mp4"
        try:
            link.symlink_to(source)
        except (OSError, NotImplementedError):
            return
        with mock.patch.object(
            winutil,
            "find_ffmpeg_executable",
            return_value=Path("C:/Tools/ffmpeg.exe"),
        ):
            with self.assertRaises(Exception):
                library.extract_frame(link, 0.5)


if __name__ == "__main__":
    unittest.main()
