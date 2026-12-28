"""Unit tests for per-app intelligence: matching, naming, categories, config."""

from __future__ import annotations

import datetime
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

from clippiz import app_intelligence, config, window_capture  # noqa: E402

TESTS_TMP = PROJECT / "tests" / "tmp"


class ConfigAndMatchingTests(unittest.TestCase):
    def test_auto_categorize_default_and_game_names(self) -> None:
        self.assertTrue(config.DEFAULTS["auto_categorize"])
        self.assertTrue(config.normalize_config({})["auto_categorize"])
        self.assertFalse(
            config.normalize_config({"auto_categorize": False})[
                "auto_categorize"
            ]
        )
        self.assertEqual(
            app_intelligence.suggested_category_name(
                window_capture.WindowInfo(
                    1, "Valorant.exe", "Valorant", focused=True
                )
            ),
            "Valorant",
        )
        self.assertEqual(
            app_intelligence.suggested_category_name(
                window_capture.WindowInfo(
                    2, "steam_app_570", "Dota 2", focused=True
                )
            ),
            "Dota 2",
        )
        self.assertEqual(
            app_intelligence.suggested_category_name(
                window_capture.WindowInfo(
                    3, "Minecraft", "Minecraft 1.21", focused=True
                )
            ),
            "Minecraft",
        )
        self.assertEqual(
            app_intelligence.suggested_category_name(
                window_capture.WindowInfo(4, "", "Valorant", focused=True)
            ),
            "Valorant",
        )
        self.assertEqual(
            app_intelligence.suggested_category_name(
                window_capture.WindowInfo(
                    5, "org.mozilla.firefox", "Browser", focused=True
                )
            ),
            "org.mozilla.firefox",
        )
        self.assertEqual(app_intelligence.suggested_category_name(None), "")

    def test_template_validation(self) -> None:
        self.assertEqual(config.validate_clip_name_template(""), "")
        template = "{app} {title} {date} {time} {profile}"
        self.assertEqual(config.validate_clip_name_template(template), template)
        w = window_capture.WindowInfo(1, "app", "title")
        for bad in (
            "{unknown}",
            "{app",
            "app}",
            "{app:>10}",
            "{app!r}",
            "{{app}}",
            "a/b",
            "a\\b",
            "bad\x00name",
            42,
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    config.validate_clip_name_template(bad)
        normalized = config.normalize_config({"clip_name_template": "{nope}"})
        self.assertEqual(normalized["clip_name_template"], "")

    def test_profile_normalization(self) -> None:
        prof = config.normalize_app_profile(
            {
                "name": "  Minecraft  ",
                "match_app_id": "Minecraft*",
                "match_title": "  My World ",
                "category": "Blocks",
                "fps": 30,
                "buffer_seconds": 120,
                "bitrate_kbps": 8000,
                "encoder": "cpu",
                "codec": "av1",
                "audio_output": False,
                "audio_mic": "yes",
                "audio_output_device": "  alsa_output.pci.monitor ",
                "audio_input_device": "default_input",
            }
        )
        assert prof is not None
        self.assertEqual(prof["name"], "Minecraft")
        self.assertEqual(prof["match_app_id"], "Minecraft*")
        self.assertEqual(prof["match_title"], "My World")
        self.assertEqual(prof["category"], "Blocks")
        self.assertEqual(prof["fps"], 30)
        self.assertEqual(prof["buffer_seconds"], 120)
        self.assertEqual(prof["bitrate_kbps"], 8000)
        self.assertEqual(prof["encoder"], "cpu")
        self.assertEqual(prof["codec"], "h264")  # CPU forces H.264
        self.assertIs(prof["audio_output"], False)
        self.assertIs(prof["audio_mic"], True)
        self.assertEqual(
            prof["audio_output_device"], "alsa_output.pci.monitor"
        )

        # A profile without any matcher is discarded.
        self.assertIsNone(config.normalize_app_profile({"name": "Nope"}))
        self.assertIsNone(config.normalize_app_profile("not a dict"))
        # Bad values fall back to inherit (None).
        fallback = config.normalize_app_profile(
            {
                "match_app_id": "game",
                "category": "../escape",
                "fps": "abc",
                "encoder": "magic",
                "audio_output": "maybe",
                "audio_output_device": "-bad",
            }
        )
        assert fallback is not None
        self.assertEqual(fallback["category"], "")
        self.assertIsNone(fallback["fps"])
        self.assertIsNone(fallback["encoder"])
        self.assertIsNone(fallback["audio_output"])
        self.assertIsNone(fallback["audio_output_device"])

        normalized = config.normalize_config(
            {
                "auto_categorize": True,
                "app_profiles_enabled": False,
                "app_profiles": [
                    {"name": "bad"},
                    {"match_app_id": "game", "fps": 45},
                    "garbage",
                ],
            }
        )
        self.assertTrue(normalized["auto_categorize"])
        self.assertFalse(normalized["app_profiles_enabled"])
        self.assertEqual(len(normalized["app_profiles"]), 1)
        self.assertEqual(normalized["app_profiles"][0]["fps"], 45)
        self.assertIn("app_profiles", config.RESTART_KEYS)
        self.assertIn("app_profiles_enabled", config.RESTART_KEYS)
        self.assertNotIn("auto_categorize", config.RESTART_KEYS)
        self.assertNotIn("clip_name_template", config.RESTART_KEYS)

    def test_profile_matching_and_effective_config(self) -> None:
        profiles = config.normalize_app_profiles(
            [
                {
                    "name": "Minecraft",
                    "match_app_id": "minecraft*",
                    "category": "Blocks",
                    "fps": 30,
                    "buffer_seconds": 90,
                    "encoder": "cpu",
                    "codec": "h264",
                },
                {
                    "name": "Browser Video",
                    "match_app_id": "zen",
                    "match_title": "youtube",
                    "fps": 24,
                },
            ]
        )
        mc = window_capture.WindowInfo(
            1, "Minecraft", "Minecraft 1.21", focused=True
        )
        self.assertEqual(
            app_intelligence.find_profile(mc, profiles, enabled=True)["name"],
            "Minecraft",
        )
        self.assertIsNone(
            app_intelligence.find_profile(mc, profiles, enabled=False)
        )
        browser = window_capture.WindowInfo(2, "zen", "YouTube - Video")
        self.assertEqual(
            app_intelligence.find_profile(browser, profiles)["name"],
            "Browser Video",
        )
        other = window_capture.WindowInfo(3, "firefox", "News")
        self.assertIsNone(app_intelligence.find_profile(other, profiles))
        self.assertIsNone(app_intelligence.find_profile(None, profiles))

        base = config.normalize_config({})
        profile = app_intelligence.find_profile(mc, profiles)
        effective = app_intelligence.effective_config(base, profile)
        self.assertEqual(effective["fps"], 30)
        self.assertEqual(effective["buffer_seconds"], 90)
        self.assertEqual(effective["encoder"], "cpu")
        self.assertEqual(effective["codec"], "h264")
        self.assertEqual(base["fps"], 60)  # base config untouched
        self.assertEqual(
            app_intelligence.effective_config(base, None)["fps"], 60
        )
        self.assertEqual(app_intelligence.profile_key(None), "")
        # Profiles with only naming/category metadata do not affect capture
        # and must share the default profile key.
        metadata_only = config.normalize_app_profile(
            {
                "name": "Category only",
                "match_app_id": "game*",
                "category": "Gameplay",
            }
        )
        assert metadata_only is not None
        self.assertEqual(app_intelligence.profile_key(metadata_only), "")
        self.assertNotEqual(
            app_intelligence.profile_key(profile),
            app_intelligence.profile_key(
                app_intelligence.find_profile(browser, profiles)
            ),
        )
        # Metadata-only changes do not trigger a capture restart.
        renamed_profile = dict(profile)
        renamed_profile["name"] = "Renamed"
        renamed_profile["category"] = "Other"
        renamed_profile["match_title"] = "different"
        self.assertEqual(
            app_intelligence.profile_key(profile),
            app_intelligence.profile_key(renamed_profile),
        )
        # C1/bidi controls and oversized match text are cleaned/bounded.
        cleaned = config.normalize_app_profile(
            {
                "name": "Evil\u202ename\x85",
                "match_title": "x" * 10000 + "\u202e",
                "audio_output": "maybe",
            }
        )
        assert cleaned is not None
        self.assertNotIn("\u202e", cleaned["name"])
        self.assertLessEqual(len(cleaned["name"]), 64)
        self.assertEqual(len(cleaned["match_title"]), 256)
        self.assertNotIn("\u202e", cleaned["match_title"])
        # Derived fallback names also respect the 64-char limit.
        derived = config.normalize_app_profile(
            {"match_app_id": "a" * 128}
        )
        assert derived is not None
        self.assertEqual(len(derived["name"]), 64)

    def test_profile_summary(self) -> None:
        profile = config.normalize_app_profile(
            {
                "name": "Minecraft",
                "match_app_id": "minecraft*",
                "category": "Blocks",
                "fps": 30,
                "audio_output": False,
                "audio_mic": True,
            }
        )
        assert profile is not None
        summary = app_intelligence.profile_summary(profile)
        self.assertIn("app minecraft*", summary)
        self.assertIn("category Blocks", summary)
        self.assertIn("30 fps", summary)
        self.assertIn("desktop audio off", summary)
        self.assertIn("mic on", summary)


class NamingAndOrganizationTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(
            tempfile.mkdtemp(prefix="app_intel_", dir=TESTS_TMP)
        )
        self.clips = self.root / "clips"
        self.clips.mkdir()
        self.now = datetime.datetime(2026, 12, 28, 14, 5, 9)
        self.window = window_capture.WindowInfo(
            10, "Minecraft", "Minecraft 1.21", focused=True
        )
        self.profile = config.normalize_app_profile(
            {
                "name": "Minecraft",
                "match_app_id": "minecraft*",
                "category": "Blocks",
            }
        )

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_render_clip_name_sanitizes(self) -> None:
        name = app_intelligence.render_clip_name(
            "{app} - {title} - {date} - {time}",
            app="org.mozilla.firefox",
            title="../../A/B: C\x01",
            now=self.now,
        )
        self.assertEqual(
            name, "org.mozilla.firefox - A B C - 2026-12-28 - 140509.mp4"
        )
        self.assertEqual(
            app_intelligence.render_clip_name(
                "{app} {profile}",
                app="",
                profile="",
                extension=".mp4",
                now=self.now,
            ),
            "clip clip.mp4",
        )
        self.assertEqual(
            app_intelligence.render_clip_name(
                "{title}", title="Already.mp4", extension=".mp4", now=self.now
            ),
            "Already.mp4",
        )

    def test_auto_categorize_creates_game_category_by_default(self) -> None:
        source = self.clips / "Replay_Valorant.mp4"
        source.write_bytes(b"valorant-clip")
        valorant = window_capture.WindowInfo(
            20, "Valorant.exe", "Valorant", focused=True
        )
        result = app_intelligence.organize_saved_clip(
            source,
            window=valorant,
            profile=None,
            cfg=config.normalize_config({}),
            clips_dir=self.clips,
        )
        self.assertEqual(result, self.clips / "Valorant" / "Replay_Valorant.mp4")
        self.assertTrue((self.clips / "Valorant").is_dir())
        self.assertTrue(result.is_file())

    def test_organize_uses_profile_category_and_template(self) -> None:
        source = self.clips / "Replay_fake.mp4"
        source.write_bytes(b"clip")
        cfg = config.normalize_config(
            {
                "auto_categorize": True,
                "clip_name_template": "{profile} {app} {date} {time}",
            }
        )
        result = app_intelligence.organize_saved_clip(
            source,
            window=self.window,
            profile=self.profile,
            cfg=cfg,
            now=self.now,
            clips_dir=self.clips,
        )
        self.assertFalse(source.exists())
        self.assertEqual(result.parent, self.clips / "Blocks")
        self.assertEqual(
            result.name, "Minecraft Minecraft 2026-12-28 140509.mp4"
        )
        self.assertEqual(result.read_bytes(), b"clip")

        # A second clip with the same name never overwrites the first.
        source2 = self.clips / "Replay_fake2.mp4"
        source2.write_bytes(b"second")
        result2 = app_intelligence.organize_saved_clip(
            source2,
            window=self.window,
            profile=self.profile,
            cfg=cfg,
            now=self.now,
            clips_dir=self.clips,
        )
        self.assertEqual(
            result2.name, "Minecraft Minecraft 2026-12-28 140509 (2).mp4"
        )
        self.assertEqual(result.read_bytes(), b"clip")
        self.assertEqual(result2.read_bytes(), b"second")

    def test_auto_category_defaults_to_app_id_and_sanitizes_paths(self) -> None:
        source = self.clips / "clip.mp4"
        source.write_bytes(b"x")
        window = window_capture.WindowInfo(
            11, "org.mozilla.firefox", "Browser / Title", focused=True
        )
        result = app_intelligence.organize_saved_clip(
            source,
            window=window,
            profile=None,
            cfg={"auto_categorize": True, "clip_name_template": ""},
            clips_dir=self.clips,
        )
        self.assertEqual(result, self.clips / "org.mozilla.firefox" / "clip.mp4")
        self.assertTrue(result.is_file())

        # A hostile app id/title cannot escape the clips folder.
        source2 = self.clips / "clip2.mp4"
        source2.write_bytes(b"y")
        hostile = window_capture.WindowInfo(
            12, "../outside", "../../evil", focused=True
        )
        result2 = app_intelligence.organize_saved_clip(
            source2,
            window=hostile,
            profile=None,
            cfg={
                "auto_categorize": True,
                "clip_name_template": "{app}-{title}",
            },
            clips_dir=self.clips,
            now=self.now,
        )
        self.assertTrue(result2.resolve().is_relative_to(self.clips.resolve()))
        self.assertNotIn("..", result2.name)
        self.assertNotIn("/", result2.name)

    def test_configured_profile_category_is_not_rewritten(self) -> None:
        source = self.clips / "clip.mp4"
        source.write_bytes(b"x")
        profile = config.normalize_app_profile(
            {"match_app_id": "game", "category": "A:B"}
        )
        assert profile is not None
        self.assertEqual(profile["category"], "A:B")
        result = app_intelligence.organize_saved_clip(
            source,
            window=self.window,
            profile=profile,
            cfg={"auto_categorize": True, "clip_name_template": ""},
            clips_dir=self.clips,
        )
        self.assertEqual(result, self.clips / "A:B" / "clip.mp4")
        self.assertTrue(result.is_file())

    def test_template_only_and_auto_categorize_off(self) -> None:
        source = self.clips / "clip.mp4"
        source.write_bytes(b"z")
        result = app_intelligence.organize_saved_clip(
            source,
            window=self.window,
            profile=self.profile,
            cfg={
                "auto_categorize": False,
                "clip_name_template": "{app} {date}",
            },
            clips_dir=self.clips,
            now=self.now,
        )
        self.assertEqual(result, self.clips / "Minecraft 2026-12-28.mp4")

    def test_outside_or_symlink_source_is_untouched(self) -> None:
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"keep")
        result = app_intelligence.organize_saved_clip(
            outside,
            window=self.window,
            profile=self.profile,
            cfg={"auto_categorize": True, "clip_name_template": "{app}"},
            clips_dir=self.clips,
            now=self.now,
        )
        self.assertEqual(result, outside)
        self.assertTrue(outside.exists())

        target = self.clips / "target.mp4"
        target.write_bytes(b"target")
        link = self.clips / "link.mp4"
        link.symlink_to(target)
        result = app_intelligence.organize_saved_clip(
            link,
            window=self.window,
            profile=self.profile,
            cfg={"auto_categorize": True, "clip_name_template": "{app}"},
            clips_dir=self.clips,
            now=self.now,
        )
        self.assertEqual(result, link)
        self.assertTrue(link.is_symlink())


class FocusedWindowTests(unittest.TestCase):
    def test_focused_window_parsing_and_timeout(self) -> None:
        payload = [
            {
                "id": 44,
                "app_id": "zen",
                "title": "Browser",
                "pid": 222,
                "is_focused": False,
            },
            {
                "id": 42,
                "app_id": "game",
                "title": "My Game",
                "pid": 111,
                "is_focused": True,
            },
        ]
        with mock.patch.object(
            window_capture, "_niri_json", return_value=payload
        ) as mocked:
            windows = window_capture.list_windows()
            self.assertEqual([w.id for w in windows], [42, 44])
            self.assertTrue(windows[0].focused)
            self.assertFalse(windows[1].focused)
            focused = window_capture.focused_window()
            self.assertIsNotNone(focused)
            assert focused is not None
            self.assertEqual(focused.id, 42)
            self.assertEqual(focused.app_id, "game")

        with mock.patch.object(
            window_capture, "_niri_json", return_value=[]
        ):
            self.assertIsNone(window_capture.focused_window())
            self.assertEqual(
                window_capture.query_focused_window(), (None, True)
            )
        with mock.patch.object(
            window_capture,
            "_niri_json",
            side_effect=window_capture.WindowCaptureError("no niri"),
        ):
            self.assertIsNone(window_capture.focused_window())
            self.assertEqual(
                window_capture.query_focused_window(), (None, False)
            )

        payload_with_ts = [
            {
                "id": 9,
                "app_id": "game",
                "title": "Game",
                "pid": 1,
                "is_focused": False,
                "focus_timestamp": 123456789,
            }
        ]
        with mock.patch.object(
            window_capture, "_niri_json", return_value=payload_with_ts
        ):
            parsed = window_capture.list_windows()[0]
            self.assertEqual(parsed.focus_timestamp, 123456789)


if __name__ == "__main__":
    unittest.main()
