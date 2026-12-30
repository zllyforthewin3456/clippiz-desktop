from __future__ import annotations

import os
import struct
import subprocess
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
            "theme_config.py",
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

    def test_exe_build_lists_all_runtime_hidden_imports(self) -> None:
        build = (WINDOWS_DIR / "build_windows.ps1").read_text(encoding="utf-8")
        self.assertIn("upgrades", build)
        for needle in (
            "clippiz.categories",
            "clippiz.paths",
            "clippiz.safe_fs",
            "clippiz.trim",
            "clippiz.frame",
            "clippiz.merge",
            "clippiz.theme_config",
            "clippiz_win.console",
            "clippiz_win.diagnostics",
            "clippiz_win.maintenance",
            "clippiz_win.native_capture",
            "clippiz_win.controller",
            "clippiz_win.backend",
            "clippiz_win.instance",
            "clippiz_win.library",
            "clippiz_win.profiles",
            "clippiz_win.share",
            "clippiz_win.sounds",
            "clippiz_win.obs",
            "clippiz_win.hotkey",
            "clippiz_win.trash",
            "clippiz_win.ui.clip_grid",
            "clippiz_win.ui.main_window",
            "clippiz_win.ui.message_dialogs",
            "clippiz_win.ui.player",
            "clippiz_win.ui.settings_dialog",
            "clippiz_win.ui.theme",
            "clippiz_win.ui.hotkey_filter",
            "websocket",
            "winreg",
            "winsound",
            "--collect-submodules",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, build)
        # New runtime helper modules must exist and be copied by installer dir copy.
        for name in ("console.py", "diagnostics.py"):
            self.assertTrue((WINDOWS_DIR / "clippiz_win" / name).is_file())
        installer = (WINDOWS_DIR / "install.ps1").read_text(encoding="utf-8")
        self.assertIn('Copy-Item -LiteralPath (Join-Path $SourceWindows "clippiz_win")', installer)
        self.assertIn('upgrades', installer)
        builder = (WINDOWS_DIR / "build_installer.ps1").read_text(encoding="utf-8")
        self.assertIn('upgrades', builder)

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
            "theme_config.py",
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

    def test_windows_one_command_bootstrap_and_launcher(self) -> None:
        bootstrap = (ROOT / "install-windows.ps1").read_text(encoding="utf-8")
        bootstrap.encode("ascii")
        for needle in (
            "zllyforthewin3456/clippiz-desktop",
            "ClippizInstaller.ps1",
            "SHA256SUMS-windows.txt",
            "Get-FileHash",
            "SHA256",
            "Checksum mismatch",
            "Refusing to run an unverified installer",
            "Invoke-WebRequest",
            "api.github.com",
            "releases/latest",
            "releases/download",
            "windows\\install.ps1",
            "-LocalSource",
            "-Version",
            "-Repo",
            "-BaseUrl",
            "-GitHubToken",
            "-InstallDir",
            "-InstallObs",
            "-NoFfmpeg",
            "-NoDesktopShortcut",
            "-NoStartMenuShortcut",
            "-NoLaunch",
            "-StartWithWindows",
            "windows\\clippiz_win",
            "powershell.exe",
            "Remove-Item -LiteralPath $temp -Recurse -Force",
        ):
            with self.subTest(needle=needle):
                self.assertIn(needle, bootstrap)
        self.assertIn("Invoke-PS2EXE", (WINDOWS_DIR / "build_installer.ps1").read_text(encoding="utf-8"))

        cmd = (ROOT / "install-windows.cmd").read_text(encoding="utf-8")
        cmd.encode("ascii")
        self.assertIn('%~dp0install-windows.ps1', cmd)
        self.assertIn("ExecutionPolicy Bypass", cmd)
        self.assertIn("install-windows.ps1", cmd)
        self.assertIn("pause", cmd)
        self.assertIn("releases/latest/download/install-windows.ps1", cmd)

    def test_windows_workflow_builds_one_step_installers(self) -> None:
        windows_workflow = (
            ROOT / ".github" / "workflows" / "windows.yml"
        ).read_text(encoding="utf-8")
        for needle in (
            "install-windows.ps1",
            "install-windows.cmd",
            "build_installer.ps1",
            "dist/windows/Clippiz.exe",
            "dist/windows/ClippizInstaller.exe",
            "dist/windows/ClippizInstaller.ps1",
            "dist/windows/ClippizInstaller.cmd",
        ):
            with self.subTest(windows_needle=needle):
                self.assertIn(needle, windows_workflow)

        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn("releases/latest/download/install-windows.ps1", readme)
        self.assertIn("ClippizInstaller.exe", readme)
        win_readme = (WINDOWS_DIR / "README.md").read_text(encoding="utf-8")
        self.assertIn("releases/latest/download/install-windows.ps1", win_readme)
        self.assertIn("ClippizInstaller.exe", win_readme)

    @unittest.skipUnless(os.name == "nt", "requires Windows PowerShell")
    def test_bootstrap_limits_authentication_to_github_api(self) -> None:
        result = subprocess.run(
            [
                "powershell.exe",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                """
                $ErrorActionPreference = "Stop"
                $parseErrors = $null
                $ast = [System.Management.Automation.Language.Parser]::ParseFile(
                    $env:CLIPPIZ_BOOTSTRAP_PATH, [ref]$null, [ref]$parseErrors
                )
                if ($parseErrors) { throw ($parseErrors -join "`n") }
                $definition = $ast.Find({
                    param($node)
                    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
                        $node.Name -eq "Get-ReleaseHeaders"
                }, $false)
                . ([scriptblock]::Create($definition.Extent.Text))

                $GitHubToken = "test-token"
                $BaseUrl = ""
                $api = "https://api.github.com/repos/example/clippiz/releases/latest"
                $headers = Get-ReleaseHeaders -Url $api -Accept "application/vnd.github+json"
                if ($headers.Authorization -ne "Bearer test-token" -or
                    $headers.Accept -ne "application/vnd.github+json") {
                    throw "GitHub API headers were not set"
                }

                $headers = Get-ReleaseHeaders -Url "https://github.com/example/clippiz"
                if ($headers.ContainsKey("Authorization")) {
                    throw "Browser download URL received GitHub credentials"
                }

                $BaseUrl = "https://mirror.example/clippiz"
                $headers = Get-ReleaseHeaders -Url "$BaseUrl/ClippizInstaller.ps1"
                if ($headers.ContainsKey("Authorization")) {
                    throw "Release mirror received GitHub credentials"
                }

                $definition = $ast.Find({
                    param($node)
                    $node -is [System.Management.Automation.Language.FunctionDefinitionAst] -and
                        $node.Name -eq "Invoke-ClippizInstaller"
                }, $false)
                . ([scriptblock]::Create($definition.Extent.Text))
                $installerArgs = @()
                $names = @("CLIPPIZ_GITHUB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN")
                foreach ($name in $names) {
                    [Environment]::SetEnvironmentVariable($name, "test-token", "Process")
                }
                $testScript = Join-Path ([IO.Path]::GetTempPath()) ("clippiz-test-" + [guid]::NewGuid() + ".ps1")
                try {
                    Set-Content -LiteralPath $testScript -Value `
                        'foreach ($name in @("CLIPPIZ_GITHUB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN")) { if ([Environment]::GetEnvironmentVariable($name, "Process")) { exit 1 } }'
                    Invoke-ClippizInstaller -ScriptPath $testScript
                    foreach ($name in $names) {
                        if ([Environment]::GetEnvironmentVariable($name, "Process") -ne "test-token") {
                            throw "Parent credentials were not restored"
                        }
                    }
                } finally {
                    Remove-Item -LiteralPath $testScript -ErrorAction SilentlyContinue
                }
                """,
            ],
            env={**os.environ, "CLIPPIZ_BOOTSTRAP_PATH": str(ROOT / "install-windows.ps1")},
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
