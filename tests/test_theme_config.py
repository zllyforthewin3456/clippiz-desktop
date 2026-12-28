"""Tests for folder-based app theme personalization."""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))

from clippiz import theme_config  # noqa: E402

TESTS_TMP = PROJECT / "tests" / "tmp"


class ThemeConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="theme_tests_", dir=TESTS_TMP))
        self.folder = self.root / "theme"
        self.folder.mkdir()

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def test_defaults_and_derived_palette(self) -> None:
        palette = theme_config.load_theme(self.folder)
        self.assertEqual(palette["app_name"], "Clippiz")
        self.assertEqual(palette["accent"], "#2f69ad")
        self.assertTrue(palette["accent_bright"].startswith("#"))
        self.assertTrue(palette["accent_text"].startswith("#"))
        self.assertEqual(palette["icon_path"], "")
        self.assertFalse(palette["manifest_exists"])

        (self.folder / "theme.json").write_text(
            json.dumps(
                {
                    "name": "Ocean",
                    "app_name": "My Clips!",
                    "accent": "#1ea8d8",
                    "background": "#061018",
                    "surface": "#0b1723",
                    "text": "#eaf7ff",
                }
            ),
            encoding="utf-8",
        )
        palette = theme_config.load_theme(self.folder)
        self.assertEqual(palette["name"], "Ocean")
        self.assertEqual(palette["app_name"], "My Clips!")
        self.assertEqual(palette["accent"], "#1ea8d8")
        self.assertEqual(palette["background"], "#061018")
        self.assertEqual(palette["surface"], "#0b1723")
        self.assertEqual(palette["text"], "#eaf7ff")
        # Derived values follow the custom accent/background.
        self.assertNotEqual(palette["accent_bright"], "#4b8dd4")
        self.assertTrue(palette["manifest_exists"])

    def test_invalid_values_fall_back_and_paths_stay_inside_folder(self) -> None:
        (self.folder / "icon.svg").write_text("<svg/>", encoding="utf-8")
        (self.folder / "background.png").write_bytes(b"png")
        outside = self.root / "outside.svg"
        outside.write_text("<svg/>", encoding="utf-8")
        link = self.folder / "link.svg"
        link.symlink_to(outside)
        (self.folder / "theme.json").write_text(
            json.dumps(
                {
                    "accent": "not-a-color",
                    "background": "#12345",
                    "app_name": "   ",
                    "icon": "../outside.svg",
                    "background_image": "link.svg",
                }
            ),
            encoding="utf-8",
        )
        palette = theme_config.load_theme(self.folder)
        self.assertEqual(palette["accent"], "#2f69ad")
        self.assertEqual(palette["background"], "#070a0f")
        self.assertEqual(palette["app_name"], "Clippiz")
        self.assertEqual(palette["icon_path"], "")
        self.assertEqual(palette["background_image"], "")

        (self.folder / "theme.json").write_text(
            json.dumps(
                {
                    "icon": "icon.svg",
                    "background_image": "background.png",
                }
            ),
            encoding="utf-8",
        )
        palette = theme_config.load_theme(self.folder)
        self.assertEqual(Path(palette["icon_path"]), (self.folder / "icon.svg").resolve())
        self.assertEqual(
            Path(palette["background_image"]),
            (self.folder / "background.png").resolve(),
        )
        # Corrupt JSON returns defaults cleanly.
        (self.folder / "theme.json").write_text("{broken", encoding="utf-8")
        self.assertEqual(theme_config.load_theme(self.folder)["app_name"], "Clippiz")

    def test_ensure_folder_creates_templates_without_overwriting(self) -> None:
        self.assertTrue(theme_config.ensure_theme_folder(self.folder))
        manifest = self.folder / "theme.json"
        readme = self.folder / "README.md"
        self.assertTrue(manifest.is_file())
        self.assertTrue(readme.is_file())
        self.assertIn("app_name", manifest.read_text(encoding="utf-8"))
        manifest.write_text('{"app_name":"Custom"}', encoding="utf-8")
        readme.write_text("mine", encoding="utf-8")
        self.assertTrue(theme_config.ensure_theme_folder(self.folder))
        self.assertEqual(manifest.read_text(encoding="utf-8"), '{"app_name":"Custom"}')
        self.assertEqual(readme.read_text(encoding="utf-8"), "mine")
        self.assertEqual(
            theme_config.contrast_text("#000000"),
            "#ffffff",
        )
        self.assertEqual(theme_config.contrast_text("#ffffff"), "#0a111a")
        self.assertEqual(theme_config.rgba("#ff0000", 0.5), "rgba(255, 0, 0, 0.500)")


if __name__ == "__main__":
    unittest.main()
