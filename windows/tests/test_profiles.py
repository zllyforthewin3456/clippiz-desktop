from __future__ import annotations

import datetime
import os
import tempfile
import unittest
from pathlib import Path

from clippiz_win import config, profiles, winutil


class TemplateAndConfigTests(unittest.TestCase):
    def test_template_validation_and_defaults(self) -> None:
        cfg = config.normalize_config({})
        self.assertEqual(cfg["clip_name_template"], "")
        self.assertTrue(cfg["app_profiles_enabled"])
        self.assertEqual(cfg["app_profiles"], [])
        template = "{app} {title} {date} {time} {profile}"
        self.assertEqual(
            config.validate_clip_name_template(template), template
        )
        self.assertEqual(config.validate_clip_name_template("  "), "")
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
            "{" + "a" * 500 + "}",
        ):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    config.validate_clip_name_template(bad)
        normalized = config.normalize_config(
            {"clip_name_template": "{nope}"}
        )
        self.assertEqual(normalized["clip_name_template"], "")
        valid = config.normalize_config(
            {"clip_name_template": " {profile} - {title} ", "app_profiles_enabled": "no"}
        )
        self.assertEqual(valid["clip_name_template"], "{profile} - {title}")
        self.assertFalse(valid["app_profiles_enabled"])

    def test_profile_normalization(self) -> None:
        raw = {
            "name": "  Minecraft  ",
            "match_process": r"C:\Games\javaw.exe",
            "match_title": "  My World ",
            "category": "Blocks",
            "buffer_seconds": 120,
            "capture_fps": "30",
            "capture_bitrate_kbps": 8000,
            "capture_audio_device": ' "Speakers" ',
            "capture_mic_device": "Microphone",
        }
        profile = config.normalize_app_profile(raw)
        assert profile is not None
        self.assertEqual(profile["name"], "Minecraft")
        self.assertEqual(profile["match_process"], "javaw.exe")
        self.assertEqual(profile["match_title"], "My World")
        self.assertEqual(profile["category"], "Blocks")
        self.assertEqual(profile["buffer_seconds"], 120)
        self.assertEqual(profile["capture_fps"], 30)
        self.assertEqual(profile["capture_bitrate_kbps"], 8000)
        self.assertEqual(profile["capture_audio_device"], "Speakers")
        self.assertEqual(profile["capture_mic_device"], "Microphone")
        extended = config.normalize_app_profile(
            {
                "match_process": "game.exe",
                "capture_quality": " Ultra ",
                "capture_rate_mode": "AUTO",
                "record_cursor": "off",
                "audio_output": "yes",
                "audio_mic": False,
            }
        )
        assert extended is not None
        self.assertEqual(extended["capture_quality"], "ultra")
        self.assertEqual(extended["capture_rate_mode"], "auto")
        self.assertIs(extended["record_cursor"], False)
        self.assertIs(extended["audio_output"], True)
        self.assertIs(extended["audio_mic"], False)

        self.assertIsNone(config.normalize_app_profile({"name": "No matcher"}))
        self.assertIsNone(config.normalize_app_profile("not a dict"))
        derived = config.normalize_app_profile(
            {"match_process": "Game*.exe"}
        )
        assert derived is not None
        self.assertEqual(derived["name"], "Game*.exe")
        fallback = config.normalize_app_profile(
            {
                "match_process": "*.exe",
                "category": "../escape",
                "buffer_seconds": "bad",
                "capture_fps": None,
                "capture_bitrate_kbps": "",
                "capture_audio_device": "-bad\x00",
            }
        )
        assert fallback is not None
        self.assertEqual(fallback["category"], "")
        self.assertIsNone(fallback["buffer_seconds"])
        self.assertIsNone(fallback["capture_fps"])
        self.assertIsNone(fallback["capture_bitrate_kbps"])
        self.assertIsNone(fallback["capture_audio_device"])
        clamped = config.normalize_app_profile(
            {
                "match_process": "*.exe",
                "buffer_seconds": 99999,
                "capture_fps": 1,
                "capture_bitrate_kbps": 50,
            }
        )
        assert clamped is not None
        self.assertEqual(clamped["buffer_seconds"], 600)
        self.assertEqual(clamped["capture_fps"], 15)
        self.assertEqual(clamped["capture_bitrate_kbps"], 1000)
        many = config.normalize_config(
            {
                "app_profiles": [
                    {"name": f"P{i}", "match_process": f"p{i}.exe"}
                    for i in range(60)
                ]
                + ["garbage", {"name": "missing matcher"}]
            }
        )
        self.assertEqual(len(many["app_profiles"]), 40)
        self.assertEqual(
            config.normalize_config({"app_profiles": "not a list"})[
                "app_profiles"
            ],
            [],
        )


class ProfileMatchingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.profiles = config.normalize_app_profiles(
            [
                {
                    "name": "Valorant",
                    "match_process": "VALORANT-Win64-Shipping.exe",
                    "match_title": "Valorant",
                    "category": "Clutch",
                    "capture_fps": 30,
                    "buffer_seconds": 90,
                },
                {
                    "name": "Minecraft",
                    "match_process": "javaw.exe",
                    "match_title": "minecraft",
                    "capture_fps": 45,
                },
                {
                    "name": "Any Game",
                    "match_process": "game*.exe",
                    "category": "Games",
                },
            ]
        )

    def test_matching_priority_case_and_title(self) -> None:
        first = profiles.find_profile(
            "VALORANT-WIN64-SHIPPING.EXE",
            "VALORANT — Ranked",
            self.profiles,
        )
        assert first is not None
        self.assertEqual(first["name"], "Valorant")
        mc = profiles.find_profile("javaw.exe", "Minecraft* 1.21", self.profiles)
        assert mc is not None
        self.assertEqual(mc["name"], "Minecraft")
        wildcard = profiles.find_profile(
            r"C:\Games\GameClient.exe", "Something", self.profiles
        )
        assert wildcard is not None
        self.assertEqual(wildcard["name"], "Any Game")
        self.assertIsNone(
            profiles.find_profile(
                "javaw.exe", "Minecraft", self.profiles, enabled=False
            )
        )
        self.assertIsNone(
            profiles.find_profile("javaw.exe", "Notepad", self.profiles)
        )
        self.assertIsNone(profiles.find_profile(None, None, self.profiles))

    def test_effective_config_and_capture_key(self) -> None:
        base = config.normalize_config(
            {
                "capture_fps": 60,
                "buffer_seconds": 60,
                "capture_bitrate_kbps": 12000,
                "capture_audio_device": "Base Audio",
            }
        )
        profile = profiles.find_profile(
            "VALORANT-Win64-Shipping.exe", "Valorant", self.profiles
        )
        effective = profiles.effective_config(base, profile)
        self.assertEqual(effective["capture_fps"], 30)
        self.assertEqual(effective["buffer_seconds"], 90)
        self.assertEqual(effective["capture_bitrate_kbps"], 12000)
        self.assertEqual(effective["capture_audio_device"], "Base Audio")
        self.assertEqual(base["capture_fps"], 60)
        self.assertEqual(
            profiles.effective_config(base, None)["capture_fps"], 60
        )

        metadata_only = config.normalize_app_profile(
            {
                "name": "Category only",
                "match_process": "foo.exe",
                "category": "Foo",
            }
        )
        assert metadata_only is not None
        self.assertEqual(profiles.profile_capture_key(metadata_only), "")
        self.assertEqual(profiles.profile_capture_key(None), "")
        self.assertEqual(profiles.profile_capture_key({}), "")
        self.assertNotEqual(
            profiles.profile_capture_key(profile),
            profiles.profile_capture_key(
                profiles.find_profile(
                    "javaw.exe", "Minecraft", self.profiles
                )
            ),
        )
        renamed = dict(profile)
        renamed["name"] = "Renamed"
        renamed["category"] = "Other"
        renamed["match_title"] = "Different"
        renamed["match_process"] = "other.exe"
        self.assertEqual(
            profiles.profile_capture_key(profile),
            profiles.profile_capture_key(renamed),
        )

    def test_profile_summary(self) -> None:
        profile = self.profiles[0]
        summary = profiles.profile_summary(profile)
        self.assertIn("process VALORANT-Win64-Shipping.exe", summary)
        self.assertIn('title ~ "Valorant"', summary)
        self.assertIn("category Clutch", summary)
        self.assertIn("90s buffer", summary)
        self.assertIn("30 fps", summary)
        metadata = config.normalize_app_profile(
            {"name": "Meta", "match_process": "x.exe"}
        )
        assert metadata is not None
        self.assertEqual(
            profiles.profile_summary(metadata),
            "process x.exe",
        )


class ClipNamingAndOrganizeTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.clips = self.root / "clips"
        self.clips.mkdir()
        self.now = datetime.datetime(2026, 1, 2, 3, 4, 5)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _clip(self, name: str, content: bytes = b"video") -> Path:
        path = self.clips / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    def test_render_clip_name(self) -> None:
        self.assertEqual(
            profiles.render_clip_name(
                "{app}-{title}-{profile}-{date}-{time}",
                app=r"C:\Games\Game.exe",
                title="Clutch: Round 1",
                profile="Valorant",
                now=self.now,
            ),
            "Game.exe-Clutch Round 1-Valorant-2026-01-02-030405.mp4",
        )
        self.assertEqual(
            profiles.render_clip_name(
                "{app}", extension=".mkv", now=self.now
            ),
            "clip.mkv",
        )
        self.assertEqual(
            profiles.render_clip_name(
                "{title}", title="CON", extension=".mp4", now=self.now
            ),
            "CON clip.mp4",
        )
        self.assertEqual(
            profiles.render_clip_name(
                "{title}", title="../bad\x00name", extension=".mp4", now=self.now
            ),
            "bad name.mp4",
        )
        with self.assertRaises(ValueError):
            profiles.render_clip_name("", now=self.now)
        with self.assertRaises(ValueError):
            profiles.render_clip_name("{app", now=self.now)

    def test_organize_template_category_collision_and_safety(self) -> None:
        clip = self._clip("Replay.mp4")
        cfg = config.normalize_config(
            {
                "clip_name_template": "{profile} {date} {time}",
                "auto_categorize": True,
            }
        )
        profile = config.normalize_app_profile(
            {
                "name": "Valorant",
                "match_process": "VALORANT.exe",
                "category": "Clutch",
            }
        )
        assert profile is not None
        moved = profiles.organize_saved_clip(
            clip,
            process_name="VALORANT.exe",
            title="Valorant",
            profile=profile,
            cfg=cfg,
            clips_dir=self.clips,
            now=self.now,
        )
        expected = self.clips / "Clutch" / "Valorant 2026-01-02 030405.mp4"
        self.assertEqual(moved, expected)
        self.assertTrue(moved.is_file())
        self.assertFalse(clip.exists())

        # Collision safely gets a numeric suffix instead of overwriting.
        second = self._clip("Replay.mp4", b"second")
        moved2 = profiles.organize_saved_clip(
            second,
            process_name="VALORANT.exe",
            title="Valorant",
            profile=profile,
            cfg=cfg,
            clips_dir=self.clips,
            now=self.now,
        )
        self.assertEqual(
            moved2,
            self.clips / "Clutch" / "Valorant 2026-01-02 030405 (2).mp4",
        )
        self.assertEqual(moved.read_bytes(), b"video")
        self.assertEqual(moved2.read_bytes(), b"second")

        # Without profile category, readable auto-category is used.
        third = self._clip("Raw.mp4", b"third")
        no_cat_profile = config.normalize_app_profile(
            {"name": "Meta", "match_process": "Game.exe"}
        )
        assert no_cat_profile is not None
        moved3 = profiles.organize_saved_clip(
            third,
            process_name="Game.exe",
            title="Game Title",
            profile=no_cat_profile,
            cfg=config.normalize_config(
                {"clip_name_template": "{app}", "auto_categorize": True}
            ),
            clips_dir=self.clips,
            now=self.now,
        )
        self.assertEqual(moved3, self.clips / "Game Title" / "Game.exe.mp4")

        # auto_categorize=false keeps root but template still renames.
        fourth = self._clip("Raw2.mp4", b"fourth")
        moved4 = profiles.organize_saved_clip(
            fourth,
            process_name="Game.exe",
            title="Game",
            profile=no_cat_profile,
            cfg=config.normalize_config(
                {"clip_name_template": "Custom {date}", "auto_categorize": False}
            ),
            clips_dir=self.clips,
            now=self.now,
        )
        self.assertEqual(moved4, self.clips / "Custom 2026-01-02.mp4")
        self.assertTrue(moved4.is_file())

        # Template failure preserves the source filename/category fallback.
        fifth = self._clip("Raw3.mp4", b"fifth")
        moved5 = profiles.organize_saved_clip(
            fifth,
            process_name="Game.exe",
            title="Game",
            profile=no_cat_profile,
            cfg={"clip_name_template": "{broken}", "auto_categorize": False},
            clips_dir=self.clips,
            now=self.now,
        )
        self.assertEqual(moved5, fifth)

        # Files outside the clips folder are never touched.
        outside = self.root / "outside.mp4"
        outside.write_bytes(b"outside")
        self.assertEqual(
            profiles.organize_saved_clip(
                outside,
                process_name="Game.exe",
                title="Game",
                profile=profile,
                cfg=cfg,
                clips_dir=self.clips,
            ),
            outside,
        )
        self.assertTrue(outside.exists())

        symlink = self.clips / "link.mp4"
        try:
            symlink.symlink_to(outside)
        except (OSError, NotImplementedError):
            symlink = None
        if symlink is not None:
            self.assertEqual(
                profiles.organize_saved_clip(
                    symlink,
                    process_name="Game.exe",
                    title="Game",
                    profile=profile,
                    cfg=cfg,
                    clips_dir=self.clips,
                ),
                symlink,
            )
            self.assertTrue(symlink.is_symlink())

        # A symlinked category folder is refused and falls back to root.
        (self.clips / "Funny").mkdir()
        evil = self.root / "evil"
        evil.mkdir()
        cat_link = self.clips / "LinkCat"
        try:
            cat_link.symlink_to(evil, target_is_directory=True)
        except (OSError, NotImplementedError):
            cat_link = None
        if cat_link is not None:
            sixth = self._clip("Sixth.mp4", b"sixth")
            link_profile = config.normalize_app_profile(
                {
                    "name": "Link",
                    "match_process": "link.exe",
                    "category": "LinkCat",
                }
            )
            assert link_profile is not None
            moved6 = profiles.organize_saved_clip(
                sixth,
                process_name="link.exe",
                title="Link",
                profile=link_profile,
                cfg=config.normalize_config({"auto_categorize": True}),
                clips_dir=self.clips,
            )
            self.assertEqual(moved6, sixth)
            self.assertTrue(sixth.exists())
            self.assertFalse((evil / "Sixth.mp4").exists())

    def test_same_name_is_noop(self) -> None:
        clip = self._clip("Same.mp4")
        result = profiles.organize_saved_clip(
            clip,
            process_name="",
            title="",
            profile=None,
            cfg=config.normalize_config({"auto_categorize": False}),
            clips_dir=self.clips,
        )
        self.assertEqual(result, clip)
        self.assertTrue(clip.is_file())


if __name__ == "__main__":
    unittest.main()
