from __future__ import annotations

import unittest

from clippiz_win import hotkey


class HotkeyTests(unittest.TestCase):
    def test_parse_and_canonical_order(self) -> None:
        mods, vk, canonical = hotkey.parse_hotkey("shift + ctrl + s")
        self.assertEqual(mods, hotkey.MOD_CONTROL | hotkey.MOD_SHIFT)
        self.assertEqual(vk, ord("S"))
        self.assertEqual(canonical, "Ctrl+Shift+S")

        mods, vk, canonical = hotkey.parse_hotkey("win+alt+f12")
        self.assertEqual(mods, hotkey.MOD_WIN | hotkey.MOD_ALT)
        self.assertEqual(vk, 0x7B)
        self.assertEqual(canonical, "Alt+Win+F12")

        mods, vk, canonical = hotkey.parse_hotkey("PrintScreen")
        self.assertEqual(mods, 0)
        self.assertEqual(vk, 0x2C)
        self.assertEqual(canonical, "PrintScreen")

    def test_invalid_hotkeys(self) -> None:
        for value in ("", "S", "Ctrl+", "Ctrl+NotAKey", "Hyper+S"):
            with self.subTest(value=value):
                with self.assertRaises(ValueError):
                    hotkey.parse_hotkey(value)

    def test_normalize(self) -> None:
        self.assertEqual(hotkey.normalize_hotkey("control+shift+space"), "Ctrl+Shift+Space")
        self.assertEqual(hotkey.normalize_hotkey("alt+9"), "Alt+9")


if __name__ == "__main__":
    unittest.main()
