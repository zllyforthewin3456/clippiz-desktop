from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from clippiz_win import paths

try:
    from clippiz_win.ui import theme
except Exception:  # pragma: no cover - optional Qt dependency
    theme = None  # type: ignore[assignment]


SVG_ICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64">'
    '<rect width="64" height="64" rx="12" fill="#e11d48"/>'
    '<circle cx="32" cy="32" r="14" fill="#ffffff"/></svg>'
)


@unittest.skipUnless(theme is not None, "PySide6 is not installed")
class WindowsThemeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        try:
            from PySide6.QtWidgets import QApplication

            cls.app = QApplication.instance() or QApplication(["theme-test"])
        except Exception as exc:  # pragma: no cover
            raise unittest.SkipTest(f"Qt could not start: {exc}")

    def setUp(self) -> None:
        self._saved_sheet = self.app.styleSheet()
        self._saved_palette = self.app.palette()
        self._saved_icon = self.app.windowIcon()
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.data = self.root / "data"
        self.theme_dir = self.data / "theme"
        self.env = mock.patch.dict(
            os.environ, {"CLIPPIZ_WIN_DATA_DIR": str(self.data)}
        )
        self.env.start()
        theme._ACTIVE_PALETTE = None
        theme._ACTIVE_PALETTE_KEY = None
        theme._BACKGROUND_PIXMAP_CACHE = None

    def tearDown(self) -> None:
        theme._ACTIVE_PALETTE = None
        theme._ACTIVE_PALETTE_KEY = None
        theme._BACKGROUND_PIXMAP_CACHE = None
        if hasattr(theme, "_DEFAULT_PALETTE_CACHE"):
            theme._DEFAULT_PALETTE_CACHE = None
        self.app.setStyleSheet(self._saved_sheet)
        self.app.setPalette(self._saved_palette)
        self.app.setWindowIcon(self._saved_icon)
        self.env.stop()
        self.tmp.cleanup()

    def test_defaults_and_theme_folder_creation_do_not_overwrite(self) -> None:
        self.assertEqual(
            theme.WINDOWS_THEME_DEFAULTS,
            {
                "name": "Default",
                "app_name": "Clippiz",
                "accent": "#355c87",
                "background": "#0d1117",
                "background_alt": "#0c1524",
                "surface": "#151b23",
                "surface_alt": "#1c2430",
                "text": "#e7edf5",
            },
        )
        self.assertTrue(theme.ensure_theme_folder())
        manifest = self.theme_dir / "theme.json"
        readme = self.theme_dir / "README.md"
        self.assertTrue(manifest.is_file())
        self.assertTrue(readme.is_file())
        data = json.loads(manifest.read_text(encoding="utf-8"))
        for key, value in theme.WINDOWS_THEME_DEFAULTS.items():
            self.assertEqual(data[key], value)
        self.assertEqual(theme.active_theme()["accent"], "#355c87")
        self.assertEqual(theme.active_app_name(), "Clippiz")

        manifest.write_text('{"name": "Custom"}', encoding="utf-8")
        readme.write_text("my notes", encoding="utf-8")
        self.assertTrue(theme.ensure_theme_folder())
        self.assertEqual(manifest.read_text(encoding="utf-8"), '{"name": "Custom"}')
        self.assertEqual(readme.read_text(encoding="utf-8"), "my notes")

    def test_custom_palette_icon_background_and_safe_invalid_values(self) -> None:
        theme.ensure_theme_folder()
        icon = self.theme_dir / "icon.svg"
        icon.write_text(SVG_ICON, encoding="utf-8")
        background = self.theme_dir / "bg.png"
        background.write_bytes(b"\x89PNG\r\n\x1a\nfake")
        outside = self.root / "outside.svg"
        outside.write_text(SVG_ICON, encoding="utf-8")
        manifest = self.theme_dir / "theme.json"
        manifest.write_text(
            json.dumps(
                {
                    "name": "Ocean",
                    "app_name": "My Clippiz",
                    "accent": "#e11d48",
                    "background": "#081018",
                    "background_alt": "#12233a",
                    "surface": "#101828",
                    "surface_alt": "#17233a",
                    "text": "#f0f9ff",
                    "icon": "icon.svg",
                    "background_image": "bg.png",
                }
            ),
            encoding="utf-8",
        )
        palette = theme.reload_theme()
        self.assertEqual(palette["name"], "Ocean")
        self.assertEqual(palette["app_name"], "My Clippiz")
        self.assertEqual(theme.active_app_name(), "My Clippiz")
        self.assertEqual(palette["accent"], "#e11d48")
        self.assertEqual(palette["background"], "#081018")
        self.assertEqual(Path(palette["icon_path"]), icon.resolve())
        self.assertEqual(Path(palette["background_image"]), background.resolve())
        self.assertEqual(Path(theme.active_icon_path()), icon.resolve())
        self.assertFalse(theme.app_icon().isNull())
        self.assertFalse(theme.logo_pixmap(32).isNull())
        self.assertFalse(theme.brand_pixmap(42).isNull())
        self.assertFalse(theme.category_swatch_icon("blue", "folder").isNull())
        custom_qss = theme.active_stylesheet()
        self.assertIn("#e11d48", custom_qss)
        self.assertIn("#081018", custom_qss)
        self.assertIn("My Clippiz", theme.active_app_name())
        # Default palette keeps the exact original refined stylesheet.
        default_palette = theme._default_palette()
        self.assertEqual(theme.stylesheet_for_palette(default_palette), theme.STYLESHEET)

        manifest.write_text(
            json.dumps(
                {
                    "name": 123,
                    "app_name": "  My   Clippiz  ",
                    "accent": "not-a-color",
                    "background": "#xyzxyz",
                    "surface": 42,
                    "text": None,
                    "icon": "../outside.svg",
                    "background_image": "../outside.svg",
                }
            ),
            encoding="utf-8",
        )
        palette = theme.reload_theme()
        self.assertEqual(palette["name"], "Default")
        self.assertEqual(palette["app_name"], "My Clippiz")
        self.assertEqual(palette["accent"], "#355c87")
        self.assertEqual(palette["background"], "#0d1117")
        self.assertEqual(palette["surface"], "#151b23")
        self.assertEqual(palette["text"], "#e7edf5")
        self.assertEqual(palette["icon_path"], "")
        self.assertEqual(palette["background_image"], "")
        self.assertEqual(Path(theme.active_icon_path()), theme.paths.assets_dir() / "clippiz.svg")

        # Malformed JSON falls back to Windows defaults instead of crashing.
        manifest.write_text("{ not json", encoding="utf-8")
        palette = theme.reload_theme()
        self.assertEqual(palette["app_name"], "Clippiz")
        self.assertEqual(palette["accent"], "#355c87")

    def test_symlink_theme_assets_are_rejected_when_supported(self) -> None:
        theme.ensure_theme_folder()
        outside = self.root / "outside.svg"
        outside.write_text(SVG_ICON, encoding="utf-8")
        link = self.theme_dir / "linked.svg"
        try:
            link.symlink_to(outside)
        except (OSError, NotImplementedError):
            self.skipTest("symlinks are not supported in this environment")
        (self.theme_dir / "theme.json").write_text(
            json.dumps({"icon": "linked.svg"}), encoding="utf-8"
        )
        palette = theme.reload_theme()
        self.assertEqual(palette["icon_path"], "")

    def test_windows_theme_path_follows_data_dir_override(self) -> None:
        self.assertEqual(paths.theme_dir(), self.data / "theme")
        self.assertEqual(paths.THEME_DIR, self.data / "theme")

    def test_icons_rendering_widgets_and_background_cache(self) -> None:
        from PySide6.QtCore import QSize
        from PySide6.QtGui import QImage, QPainter

        names = (
            "refresh",
            "folder",
            "settings",
            "record",
            "play",
            "stage-play",
            "pause",
            "skip-back",
            "skip-forward",
            "frame-back",
            "frame-forward",
            "copy",
            "camera",
            "loop",
            "fullscreen",
            "volume",
            "mute",
            "trash",
            "scissors",
            "more",
            "search",
            "plus",
            "minus",
            "close",
            "check",
            "chevron-down",
            "import",
            "external",
            "details",
            "star",
            "star-filled",
            "check-square",
            "keyboard",
            "download",
            "grid",
            "clock",
            "video",
            "game",
            "flag",
            "bookmark",
            "music",
        )
        for name in names:
            with self.subTest(icon=name):
                icon = theme.icon(name, "#ffffff", 18)
                self.assertFalse(icon.isNull())
                pixmap = icon.pixmap(QSize(18, 18))
                self.assertFalse(pixmap.isNull())
                image = pixmap.toImage()
                points = [
                    (x, y)
                    for y in range(image.height())
                    for x in range(image.width())
                    if image.pixelColor(x, y).alpha() > 0
                ]
                self.assertTrue(points, f"{name} drew no visible pixels")
                width = max(x for x, _ in points) - min(x for x, _ in points) + 1
                height = max(y for _, y in points) - min(y for _, y in points) + 1
                self.assertGreaterEqual(max(width, height), image.width() // 2)
        unknown = theme.icon("not-an-icon-name", None, 16)
        self.assertFalse(unknown.isNull())

        theme.add_shadow(object())
        widget = theme.AmbientWidget()
        widget.resize(120, 80)
        widget.show()
        self.app.processEvents()
        pixmap = widget.grab()
        self.assertEqual((pixmap.width(), pixmap.height()), (120, 80))
        switch = theme.ToggleSwitch(checked=True)
        switch.show()
        self.app.processEvents()
        self.assertFalse(switch.grab().isNull())
        switch.setChecked(False)
        switch.repaint()
        self.app.processEvents()
        self.assertFalse(switch.grab().isNull())
        widget.close()
        switch.close()

        # Repolish / dynamic property swallow failures for odd objects.
        theme.repolish(object())
        theme.set_dynamic_property(object(), "state", "running")

        # Invalid/missing background image returns None; valid image is cached.
        self.assertIsNone(theme._background_pixmap(""))
        self.assertIsNone(
            theme._background_pixmap(str(self.root / "missing.png"))
        )
        image_path = self.root / "background.png"
        image = QImage(64, 64, QImage.Format.Format_ARGB32)
        image.fill(0xFF112233)
        self.assertTrue(image.save(str(image_path)))
        theme.ensure_theme_folder()
        theme_bg = self.theme_dir / "background.png"
        self.assertTrue(image.save(str(theme_bg)))
        first = theme._background_pixmap(str(image_path))
        second = theme._background_pixmap(str(image_path))
        self.assertIsNotNone(first)
        self.assertIs(first, second)
        invalid = self.root / "bad.png"
        invalid.write_bytes(b"not png")
        self.assertIsNone(theme._background_pixmap(str(invalid)))

        # Custom background image is painted and overlay works without errors.
        manifest = self.theme_dir / "theme.json"
        manifest.write_text(
            json.dumps(
                {
                    "name": "Background",
                    "background_image": "background.png",
                }
            ),
            encoding="utf-8",
        )
        palette = theme.reload_theme()
        self.assertEqual(Path(palette["background_image"]), theme_bg.resolve())
        widget2 = theme.AmbientWidget()
        widget2.resize(100, 100)
        widget2.show()
        self.app.processEvents()
        self.assertFalse(widget2.grab().isNull())
        widget2.close()

    def test_logo_custom_icon_and_missing_assets_fallback(self) -> None:
        from PySide6.QtGui import QColor, QImage

        theme.ensure_theme_folder()
        icon = self.theme_dir / "icon.png"
        image = QImage(64, 64, QImage.Format.Format_ARGB32)
        image.fill(0xFF00FF00)
        self.assertTrue(image.save(str(icon)))
        (self.theme_dir / "theme.json").write_text(
            json.dumps({"name": "Custom", "icon": "icon.png"}),
            encoding="utf-8",
        )
        theme.reload_theme()
        self.assertEqual(Path(theme.active_icon_path()), icon.resolve())
        logo = theme.logo_pixmap(32)
        self.assertFalse(logo.isNull())
        self.assertEqual((logo.width(), logo.height()), (32, 32))
        self.assertFalse(theme.app_icon().isNull())
        self.assertFalse(theme.brand_pixmap(42).isNull())

        # Missing asset files fall back to painted icon instead of returning null.
        with (
            mock.patch.object(theme, "_custom_icon_path", return_value=None),
            mock.patch.object(theme.paths, "assets_dir", return_value=self.root / "missing-assets"),
        ):
            icon = theme.app_icon()
            self.assertFalse(icon.isNull())
            logo = theme.logo_pixmap(24)
            self.assertFalse(logo.isNull())

    def test_fallback_helpers_without_shared_theme_module(self) -> None:
        with mock.patch.object(theme, "_theme_config", None):
            palette = theme._fallback_palette()
            self.assertEqual(palette["accent"], "#355c87")
            self.assertEqual(theme._blend("#000000", "#ffffff", 0.5), "#808080")
            self.assertEqual(theme._blend("#fff", "#000", 0.0), "#ffffff")
            self.assertEqual(
                theme._rgba("#112233", 0.5), "rgba(17, 34, 51, 0.500)"
            )
            self.assertEqual(theme._rgba("zzzzzz", 0.5), "zzzzzz")
            self.assertEqual(theme._blend("zzzzzz", "#fff", 0.5), "zzzzzz")
            saved = theme._DEFAULT_PALETTE_CACHE
            try:
                theme._DEFAULT_PALETTE_CACHE = None
                self.assertIsNotNone(theme._default_palette())
                self.assertFalse(theme.ensure_theme_folder())
            finally:
                theme._DEFAULT_PALETTE_CACHE = saved
            key = theme._palette_cache_key(self.root / "missing")
            self.assertEqual(key[1:], (0, 0))


if __name__ == "__main__":
    unittest.main()
