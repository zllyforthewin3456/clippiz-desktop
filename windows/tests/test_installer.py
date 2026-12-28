from __future__ import annotations

import struct
import unittest
from pathlib import Path

WINDOWS_DIR = Path(__file__).resolve().parents[1]
ROOT = WINDOWS_DIR.parent


class WindowsInstallerTests(unittest.TestCase):
    def test_install_script_has_expected_auto_setup_steps(self) -> None:
        script = (WINDOWS_DIR / "install.ps1").read_text(encoding="utf-8")
        # Keep Windows PowerShell 5.1 safe without BOM/encoding surprises.
        script.encode("ascii")
        for needle in (
            "https://www.python.org/ftp/python/3.12.10/python-3.12.10-amd64.exe",
            "https://api.github.com/repos/obsproject/obs-studio/releases/latest",
            "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
            "Get-AuthenticodeSignature",
            "Get-FileHash",
            "InstallAllUsers=0",
            "-m venv",
            "pip install -r",
            "PySide6",
            "websocket",
            "Clippiz.lnk",
            "Clippiz Tray.lnk",
            "--minimized",
            "Programs\\Clippiz",
            "Videos\\Clippiz",
            "# __CLIPPIZ_EMBEDDED_PAYLOAD__",
            "FromBase64String",
            "StartWithWindows",
            "InstallObs",
            "NoFfmpeg",
            "NoLaunch",
            "safe_fs.py",
            "trim.py",
            "frame.py",
            "merge.py",
            "%~dp0.venv\\Scripts\\pythonw.exe",
            "%~dp0app\\windows\\run_clippiz.py",
            "HKCU:\\Software\\Microsoft\\Windows\\CurrentVersion\\Run",
            "New-ItemProperty",
            "Remove-Item -LiteralPath $legacyStartup",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, script)
        self.assertNotIn("-NoObs", script)
        # OBS is opt-in; built-in capture is the default.
        self.assertIn("if (-not $InstallObs)", script)
        self.assertEqual(script.count("# __CLIPPIZ_EMBEDDED_PAYLOAD__"), 1)
        # The installer must not depend on winget.
        self.assertNotIn("Install-WingetPackage", script)
        self.assertNotIn("Get-WingetPath", script)
        self.assertNotIn("--id", script)
        # Batch launchers use %~dp0 so ASCII content never encodes install paths.
        self.assertIn("setlocal`r`nstart", script)
        self.assertIn("%~dp0", script)
        # StartWithWindows uses the same HKCU Run mechanism as Settings.
        self.assertNotIn(
            "New-ClippizShortcut -LinkPath (Join-Path $startup", script
        )

    def test_checksum_is_fail_closed_and_startup_seeds_config(self) -> None:
        script = (WINDOWS_DIR / "install.ps1").read_text(encoding="utf-8")
        self.assertNotIn("continuing with the HTTPS download", script)
        self.assertIn(
            "Could not verify the FFmpeg SHA-256 checksum (fail-closed)",
            script,
        )
        self.assertIn('if ($expected -notmatch "^[0-9a-f]{64}$")', script)
        self.assertIn(
            '$configPath = Join-Path $configDir "config.json"', script
        )
        self.assertIn('$configObj["start_with_windows"] = $true', script)
        self.assertIn(
            "[System.IO.File]::WriteAllText($configPath, $configJson, $utf8NoBom)",
            script,
        )
        self.assertGreater(
            script.index('$configObj["start_with_windows"] = $true'),
            script.index("if ($StartWithWindows)"),
        )

    def test_double_click_cmd_launches_installer(self) -> None:
        cmd = (WINDOWS_DIR / "install.cmd").read_text(encoding="utf-8")
        self.assertIn("powershell.exe -NoProfile -ExecutionPolicy Bypass", cmd)
        self.assertIn("install.ps1", cmd)
        self.assertIn("pause", cmd)

    def test_installer_builder_embeds_all_runtime_files(self) -> None:
        builder = (WINDOWS_DIR / "build_installer.ps1").read_text(
            encoding="utf-8"
        )
        for needle in (
            "__CLIPPIZ_EMBEDDED_PAYLOAD__",
            "clippiz_win",
            "run_clippiz.py",
            "requirements.txt",
            "__init__.py",
            "categories.py",
            "paths.py",
            "safe_fs.py",
            "trim.py",
            "frame.py",
            "merge.py",
            "src\\clippiz\\assets",
            "Compress-Archive",
            "ToBase64String",
            "ps2exe",
            "Invoke-PS2EXE",
            "ClippizInstaller.exe",
            "ClippizInstaller.ps1",
            "ClippizInstaller.cmd",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, builder)
        # auto-category module is inside clippiz_win and copied recursively.
        self.assertTrue((WINDOWS_DIR / "clippiz_win" / "auto_category.py").is_file())
        # Built-in capture backend modules are inside clippiz_win too.
        self.assertTrue((WINDOWS_DIR / "clippiz_win" / "native_capture.py").is_file())
        self.assertTrue((WINDOWS_DIR / "clippiz_win" / "backend.py").is_file())
        self.assertTrue((WINDOWS_DIR / "clippiz_win" / "share.py").is_file())

    def test_icon_is_valid_multi_size_ico(self) -> None:
        ico = (WINDOWS_DIR / "clippiz.ico").read_bytes()
        reserved, image_type, count = struct.unpack_from("<HHH", ico, 0)
        self.assertEqual((reserved, image_type), (0, 1))
        self.assertGreaterEqual(count, 4)
        sizes = []
        for index in range(count):
            width, height, _colors, _reserved, _planes, _bpp, length, offset = (
                struct.unpack_from("<BBBBHHII", ico, 6 + index * 16)
            )
            sizes.append(256 if width == 0 else width)
            self.assertEqual(height, width)
            self.assertEqual(length, len(ico[offset : offset + length]))
            self.assertTrue(ico[offset : offset + 8] == b"\x89PNG\r\n\x1a\n")
        self.assertIn(16, sizes)
        self.assertIn(256, sizes)

    def test_exe_build_uses_shared_icon_and_bundles_ffmpeg(self) -> None:
        build = (WINDOWS_DIR / "build_windows.ps1").read_text(encoding="utf-8")
        self.assertIn("clippiz.ico", build)
        self.assertIn("--icon", build)
        for needle in (
            "ffmpeg.exe",
            "ffprobe.exe",
            "ffplay.exe",
            "--add-binary",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, build)


if __name__ == "__main__":
    unittest.main()
