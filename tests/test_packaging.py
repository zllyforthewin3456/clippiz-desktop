"""Packaging and installer regression tests.

Builds the downloadable artifacts, installs them into an isolated HOME under
``tests/tmp``, checks the generated desktop entry and installer update/uninstall
behavior, and verifies the portable archive's checksums. No real user home,
desktop session, or niri configuration is modified.
"""

from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import tempfile
import textwrap
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
TESTS_TMP = PROJECT / "tests" / "tmp"
VERSION = (PROJECT / "src" / "clippiz" / "__init__.py").read_text(encoding="utf-8")


def _app_version() -> str:
    for line in VERSION.splitlines():
        if line.startswith("__version__"):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise AssertionError("version not found")


class PackagingTests(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(tempfile.mkdtemp(prefix="packaging_", dir=TESTS_TMP))
        self.version = _app_version()
        self.bundle = f"clippiz-{self.version}-archlinux-x86_64"
        self.dist = PROJECT / "dist"
        self.run_file = self.dist / f"{self.bundle}.run"
        self.archive = self.dist / f"{self.bundle}.tar.gz"
        self.home = self.root / "home"
        self.env = {
            **os.environ,
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.home / ".local" / "share"),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "CLIPPIZ_NO_KMS_PERMISSION": "1",
        }
        self.env.pop("CLIPPIZ_ROOT", None)

    def tearDown(self) -> None:
        shutil.rmtree(self.root, ignore_errors=True)

    def _run(self, *args: str, env: dict | None = None, timeout: float = 30.0):
        return subprocess.run(
            [str(self.run_file), *args],
            cwd=str(PROJECT),
            env=self.env if env is None else env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def test_downloadables_build_and_installer_lifecycle(self) -> None:
        build = subprocess.run(
            [str(PROJECT / "packaging" / "portable" / "build.sh")],
            cwd=str(PROJECT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(build.returncode, 0, build.stderr + build.stdout)
        for name in (
            f"{self.bundle}.run",
            f"{self.bundle}.run.sha256",
            f"{self.bundle}.tar.gz",
            f"{self.bundle}.tar.gz.sha256",
            "gpu-screen-recorder-6.2.4-source.tar.gz",
            "gpu-screen-recorder-6.2.4-source.tar.gz.sha256",
            "SHA256SUMS",
            "download.sh",
            "install.sh",
        ):
            path = self.dist / name
            self.assertTrue(path.is_file(), name)
            self.assertGreater(path.stat().st_size, 0, name)
        self.assertTrue(os.access(self.run_file, os.X_OK))
        self.assertTrue(os.access(self.dist / "download.sh", os.X_OK))
        self.assertTrue(os.access(self.dist / "install.sh", os.X_OK))

        sums = subprocess.run(
            ["sha256sum", "-c", "SHA256SUMS"],
            cwd=str(self.dist),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(sums.returncode, 0, sums.stderr + sums.stdout)

        version = self._run("--version")
        self.assertEqual(version.returncode, 0, version.stderr)
        self.assertIn(f"Clippiz installer {self.version}", version.stdout)

        original = self.home / ".local" / "share" / "clippiz"
        original.mkdir(parents=True)
        original_clip = original / "keep.mp4"
        original_clip.write_text("original clip", encoding="utf-8")

        install = self._run()
        self.assertEqual(install.returncode, 0, install.stderr + install.stdout)
        install_dir = self.home / ".local" / "share" / "clippiz-arch-desktops"
        self.assertTrue((install_dir / "clippiz").is_file())
        self.assertTrue((self.home / ".local" / "bin" / "clippiz-arch-desktops").is_symlink())
        desktop = self.home / ".local" / "share" / "applications" / "app.clippiz.ArchDesktops.desktop"
        icon = (
            self.home
            / ".local"
            / "share"
            / "icons"
            / "hicolor"
            / "scalable"
            / "apps"
            / "clippiz-arch-desktops.svg"
        )
        self.assertTrue(desktop.is_file())
        self.assertEqual(
            icon.read_bytes(),
            (install_dir / "src" / "clippiz" / "assets" / "clippiz.svg").read_bytes(),
        )
        desktop_text = desktop.read_text(encoding="utf-8")
        self.assertIn(f'Exec="{install_dir}/clippiz"', desktop_text)
        self.assertIn(f"Icon={install_dir}/clippiz.svg\n", desktop_text)
        if shutil.which("desktop-file-validate"):
            valid = subprocess.run(
                ["desktop-file-validate", str(desktop)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(valid.returncode, 0, valid.stderr + valid.stdout)
            self.assertNotIn("hint:", valid.stdout + valid.stderr)

        # The installed launcher resolves its own package root, not the repo.
        installed_version = subprocess.run(
            [str(self.home / ".local" / "bin" / "clippiz-arch-desktops"), "--version"],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(installed_version.returncode, 0, installed_version.stderr)
        self.assertIn(f"Clippiz {self.version}", installed_version.stdout)

        # Re-running the installer updates code but keeps user data.
        clips_dir = install_dir / "clips"
        config_dir = install_dir / "config"
        clips_dir.mkdir(parents=True, exist_ok=True)
        config_dir.mkdir(parents=True, exist_ok=True)
        (clips_dir / "keep.mp4").write_text("keep-clip", encoding="utf-8")
        (config_dir / "config.json").write_text('{"fps": 42}\n', encoding="utf-8")
        update = self._run()
        self.assertEqual(update.returncode, 0, update.stderr + update.stdout)
        self.assertEqual((clips_dir / "keep.mp4").read_text(encoding="utf-8"), "keep-clip")
        self.assertEqual(
            (config_dir / "config.json").read_text(encoding="utf-8"), '{"fps": 42}\n'
        )

        # Normal uninstall keeps a backup of config/clips and removes shortcuts.
        uninstall = self._run("--uninstall")
        self.assertEqual(uninstall.returncode, 0, uninstall.stderr + uninstall.stdout)
        self.assertFalse(install_dir.exists())
        self.assertFalse(desktop.exists())
        self.assertFalse(icon.exists())
        self.assertFalse((self.home / ".local" / "bin" / "clippiz-arch-desktops").exists())
        self.assertEqual(original_clip.read_text(encoding="utf-8"), "original clip")
        backups = list((self.home / ".local" / "share").glob("clippiz-arch-desktops.backup-*"))
        self.assertEqual(len(backups), 1)
        self.assertEqual((backups[0] / "clips" / "keep.mp4").read_text(encoding="utf-8"), "keep-clip")
        self.assertTrue((backups[0] / "config" / "config.json").is_file())

        # Custom install path with spaces, skipping links/desktop files.
        custom = self.root / "dir with spaces" / "clippiz"
        custom_home = self.root / "custom-home"
        custom_env = {
            **self.env,
            "HOME": str(custom_home),
            "XDG_DATA_HOME": str(custom_home / ".local" / "share"),
        }
        custom_install = self._run(
            "--install-dir", str(custom), "--no-links", "--no-desktop", env=custom_env
        )
        self.assertEqual(
            custom_install.returncode, 0, custom_install.stderr + custom_install.stdout
        )
        self.assertTrue((custom / "launch.sh").is_file())
        run = subprocess.run(
            [str(custom / "launch.sh"), "--version"],
            env={**custom_env, "HOME": str(custom_home)},
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertIn(f"Clippiz {self.version}", run.stdout)
        self.assertFalse((custom_home / ".local" / "bin" / "clippiz-arch-desktops").exists())
        self.assertFalse(
            (custom_home / ".local" / "share" / "applications" / "app.clippiz.ArchDesktops.desktop").exists()
        )

        # Purge removes app data without creating a backup.
        (custom / "clips").mkdir(parents=True, exist_ok=True)
        (custom / "clips" / "a.mp4").write_text("x", encoding="utf-8")
        purge = self._run(
            "--install-dir",
            str(custom),
            "--no-links",
            "--no-desktop",
            "--uninstall",
            "--purge",
            env=custom_env,
        )
        self.assertEqual(purge.returncode, 0, purge.stderr + purge.stdout)
        self.assertFalse(custom.exists())
        self.assertEqual(list(custom.parent.glob("clippiz.backup-*")), [])

        # Portable archive is relocatable and has the expected executable bits.
        extract = self.root / "portable"
        extract.mkdir()
        tar = subprocess.run(
            ["tar", "-xzf", str(self.archive), "-C", str(extract)],
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(tar.returncode, 0, tar.stderr)
        port_root = extract / self.bundle
        self.assertTrue(os.access(port_root / "launch.sh", os.X_OK))
        portable_version = subprocess.run(
            [str(port_root / "launch.sh"), "--version"],
            env={**self.env, "HOME": str(self.root / "portable-home")},
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(portable_version.returncode, 0, portable_version.stderr)
        self.assertIn(f"Clippiz {self.version}", portable_version.stdout)

        # The portable archive carries the corresponding source and build files.
        gsr_source = port_root / "third_party" / "gpu-screen-recorder"
        self.assertTrue((gsr_source / "gpu-screen-recorder-6.2.4.tar.gz").is_file())
        self.assertTrue((gsr_source / "SOURCE.md").is_file())
        self.assertTrue((gsr_source / "arch" / "PKGBUILD").is_file())

    def test_source_downloader_prefers_built_local_dist(self) -> None:
        if not shutil.which("curl") and not shutil.which("wget"):
            self.skipTest("curl or wget is required for the downloader test")
        build = subprocess.run(
            [str(PROJECT / "packaging" / "portable" / "build.sh")],
            cwd=str(PROJECT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(build.returncode, 0, build.stderr + build.stdout)

        checkout = self.root / "source checkout"
        (checkout / "src" / "clippiz").mkdir(parents=True)
        shutil.copy2(
            PROJECT / "src" / "clippiz" / "__init__.py",
            checkout / "src" / "clippiz" / "__init__.py",
        )
        source_script = checkout / "download.sh"
        shutil.copy2(PROJECT / "download.sh", source_script)
        source_script.chmod(0o755)
        (checkout / "dist").symlink_to(self.dist, target_is_directory=True)

        bin_dir = self.root / "downloader-bin"
        bin_dir.mkdir()
        git_marker = self.root / "git-was-called"
        git_stub = bin_dir / "git"
        git_stub.write_text(
            f"#!/bin/sh\n: > {shlex.quote(str(git_marker))}\n"
            "printf '%s\\n' https://github.com/example/private-clippiz\n",
            encoding="utf-8",
        )
        git_stub.chmod(0o755)
        for tool in ("curl", "wget"):
            real = shutil.which(tool)
            if not real:
                continue
            stub = bin_dir / tool
            stub.write_text(
                "#!/bin/sh\n"
                "for arg in \"$@\"; do\n"
                "  case \"$arg\" in https://*) exit 22 ;; esac\n"
                "done\n"
                f"exec {shlex.quote(real)} \"$@\"\n",
                encoding="utf-8",
            )
            stub.chmod(0o755)

        dest = self.root / "source-download"
        env = {
            **self.env,
            "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
        }
        for key in (
            "CLIPPIZ_VERSION",
            "CLIPPIZ_REPO",
            "CLIPPIZ_DOWNLOAD_BASE_URL",
            "CLIPPIZ_DOWNLOAD_DIR",
        ):
            env.pop(key, None)
        result = subprocess.run(
            [str(source_script), "--dir", str(dest)],
            cwd=str(checkout),
            env=env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertTrue((dest / f"{self.bundle}.run").is_file())
        self.assertTrue((dest / f"{self.bundle}.tar.gz").is_file())
        self.assertIn("Source: file://", result.stdout)
        self.assertFalse(git_marker.exists(), "local dist should not query git remote")

    def test_download_script_downloads_verifies_and_installs(self) -> None:
        if not shutil.which("curl") and not shutil.which("wget"):
            self.skipTest("curl or wget is required for the downloader test")
        build = subprocess.run(
            [str(PROJECT / "packaging" / "portable" / "build.sh")],
            cwd=str(PROJECT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(build.returncode, 0, build.stderr + build.stdout)

        script = self.dist / "download.sh"
        self.assertTrue(script.is_file())
        self.assertTrue(os.access(script, os.X_OK))
        self.assertTrue(os.access(PROJECT / "download.sh", os.X_OK))

        help_result = subprocess.run(
            [str(script), "--help"],
            cwd=str(self.root),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(help_result.returncode, 0, help_result.stderr)
        self.assertIn("Clippiz downloader", help_result.stdout)
        self.assertIn("--base-url", help_result.stdout)

        base_url = f"file://{self.dist}"
        downloads = self.root / "downloads"
        downloads.mkdir(parents=True, exist_ok=True)
        victim = self.root / "victim.txt"
        victim.write_text("do-not-touch", encoding="utf-8")
        part_link = downloads / "SHA256SUMS.part"
        part_link.symlink_to(victim)
        result = subprocess.run(
            [
                str(script),
                "--version",
                self.version,
                "--base-url",
                base_url,
                "--dir",
                str(downloads),
            ],
            cwd=str(self.root),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        self.assertTrue((downloads / f"{self.bundle}.run").is_file())
        self.assertTrue((downloads / f"{self.bundle}.tar.gz").is_file())
        self.assertTrue((downloads / "SHA256SUMS").is_file())
        self.assertIn(f"Verified {self.bundle}.run", result.stdout)
        self.assertIn(f"Verified {self.bundle}.tar.gz", result.stdout)
        # A pre-existing predictable .part symlink is neither removed nor
        # followed (mktemp creates a unique temporary file instead).
        self.assertTrue(part_link.is_symlink())
        self.assertEqual(victim.read_text(encoding="utf-8"), "do-not-touch")

        # Plain HTTP mirrors are refused unless explicitly opted in.
        insecure = subprocess.run(
            [
                str(script),
                "--version",
                self.version,
                "--base-url",
                "http://127.0.0.1:9",
                "--dir",
                str(self.root / "insecure-download"),
            ],
            cwd=str(self.root),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertNotEqual(insecure.returncode, 0)
        self.assertIn(
            "Refusing insecure http://", insecure.stderr + insecure.stdout
        )

        # Selecting only the portable archive downloads just that file.
        archive_only = self.root / "archive-only"
        archive_result = subprocess.run(
            [
                str(script),
                "--version",
                self.version,
                "--base-url",
                base_url,
                "--dir",
                str(archive_only),
                "--archive",
            ],
            cwd=str(self.root),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertEqual(archive_result.returncode, 0, archive_result.stderr + archive_result.stdout)
        self.assertTrue((archive_only / f"{self.bundle}.tar.gz").is_file())
        self.assertFalse((archive_only / f"{self.bundle}.run").exists())

        # A modified asset is rejected and not left behind in the destination.
        bad_mirror = self.root / "bad-mirror"
        shutil.copytree(self.dist, bad_mirror)
        with open(bad_mirror / f"{self.bundle}.run", "ab") as fh:
            fh.write(b"corrupt")
        bad_dest = self.root / "bad-download"
        bad = subprocess.run(
            [
                str(script),
                "--version",
                self.version,
                "--base-url",
                f"file://{bad_mirror}",
                "--dir",
                str(bad_dest),
                "--installer",
            ],
            cwd=str(self.root),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        self.assertNotEqual(bad.returncode, 0, bad.stdout)
        self.assertIn("Checksum mismatch", bad.stderr + bad.stdout)
        self.assertFalse((bad_dest / f"{self.bundle}.run").exists())

        # --install verifies and runs the installer with forwarded arguments.
        install_home = self.root / "download-home"
        install_dir = self.root / "downloaded-install" / "clippiz"
        install_env = {
            **self.env,
            "HOME": str(install_home),
            "XDG_DATA_HOME": str(install_home / ".local" / "share"),
        }
        install = subprocess.run(
            [
                str(script),
                "--version",
                self.version,
                "--base-url",
                base_url,
                "--dir",
                str(self.root / "install-download"),
                "--install",
                "--",
                "--install-dir",
                str(install_dir),
                "--no-links",
                "--no-desktop",
            ],
            cwd=str(self.root),
            env=install_env,
            capture_output=True,
            text=True,
            timeout=40,
            check=False,
        )
        self.assertEqual(install.returncode, 0, install.stderr + install.stdout)
        self.assertTrue((install_dir / "clippiz").is_file())
        self.assertIn("Clippiz", install.stdout)
        self.assertFalse((install_home / ".local" / "bin" / "clippiz-arch-desktops").exists())
        self.assertFalse(
            (install_home / ".local" / "share" / "applications" / "app.clippiz.ArchDesktops.desktop").exists()
        )

        # One-command GitHub bootstrap verifies and installs with the safe default.
        bootstrap_script = self.dist / "install.sh"
        self.assertTrue(bootstrap_script.is_file())
        self.assertTrue(os.access(bootstrap_script, os.X_OK))
        bootstrap_help = subprocess.run(
            [str(bootstrap_script), "--help"],
            cwd=str(self.root),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        self.assertEqual(bootstrap_help.returncode, 0, bootstrap_help.stderr)
        self.assertIn("Clippiz installer bootstrap", bootstrap_help.stdout)
        self.assertIn("--kms-permission", bootstrap_help.stdout)
        bootstrap_home = self.root / "bootstrap-home"
        bootstrap_dir = self.root / "bootstrap-install" / "clippiz"
        bootstrap_env = {
            **self.env,
            "HOME": str(bootstrap_home),
            "XDG_DATA_HOME": str(bootstrap_home / ".local" / "share"),
        }
        bootstrap_env.pop("CLIPPIZ_NO_KMS_PERMISSION", None)
        bootstrap = subprocess.run(
            [
                str(bootstrap_script),
                "--version",
                self.version,
                "--base-url",
                base_url,
                "--",
                "--install-dir",
                str(bootstrap_dir),
                "--no-links",
                "--no-desktop",
            ],
            cwd=str(self.root),
            env=bootstrap_env,
            capture_output=True,
            text=True,
            timeout=40,
            check=False,
        )
        self.assertEqual(bootstrap.returncode, 0, bootstrap.stderr + bootstrap.stdout)
        self.assertTrue((bootstrap_dir / "clippiz").is_file())
        self.assertIn(f"Verified {self.bundle}.run", bootstrap.stdout)
        self.assertIn("Skipped direct monitor permission", bootstrap.stdout)

        bad_bootstrap_dir = self.root / "bad-bootstrap-install" / "clippiz"
        bad_bootstrap = subprocess.run(
            [
                str(bootstrap_script),
                "--version",
                self.version,
                "--base-url",
                f"file://{bad_mirror}",
                "--",
                "--install-dir",
                str(bad_bootstrap_dir),
                "--no-links",
                "--no-desktop",
            ],
            cwd=str(self.root),
            env=bootstrap_env,
            capture_output=True,
            text=True,
            timeout=40,
            check=False,
        )
        self.assertNotEqual(bad_bootstrap.returncode, 0, bad_bootstrap.stdout)
        self.assertIn("Checksum mismatch", bad_bootstrap.stderr + bad_bootstrap.stdout)
        self.assertFalse(bad_bootstrap_dir.exists())

    def test_authenticated_bootstrap_keeps_token_out_of_argv_and_child_env(self) -> None:
        fake_bin = self.root / "fake-bin"
        fake_bin.mkdir()
        curl = fake_bin / "curl"
        curl.write_text(textwrap.dedent("""\
            #!/usr/bin/env python3
            import hashlib, json, os, sys
            from pathlib import Path
            args = sys.argv[1:]
            token_names = ("CLIPPIZ_GITHUB_TOKEN", "GITHUB_TOKEN", "GH_TOKEN")
            assert all(name not in os.environ for name in token_names)
            assert all("sample_token" not in arg for arg in args)
            assert args[0] == "-q" and args[args.index("--proto-redir") + 1] == "=https"
            assert sys.stdin.read() == "Authorization: Bearer sample_token\\n"
            endpoint = args[-1]
            assert endpoint.startswith("https://api.github.com/repos/example/clippiz/releases/")
            name = os.environ["TEST_INSTALLER"]
            script = b'''#!/usr/bin/env bash
            for name in CLIPPIZ_GITHUB_TOKEN GITHUB_TOKEN GH_TOKEN; do
                [[ ! -v "$name" ]] || exit 1
            done
            printf 'isolated installer\\\\n'
            '''
            if "/tags/" in endpoint:
                print(json.dumps({"assets": [
                    {"name": "SHA256SUMS", "id": 1},
                    {"name": name, "id": 2},
                ]}))
            else:
                target = Path(args[args.index("-o") + 1])
                if endpoint.endswith("/1"):
                    target.write_text(hashlib.sha256(script).hexdigest() + "  " + name + "\\n")
                else:
                    assert endpoint.endswith("/2")
                    target.write_bytes(script)
            """), encoding="utf-8")
        curl.chmod(0o755)
        result = subprocess.run(
            [str(PROJECT / "install.sh"), "--repo", "example/clippiz", "--version", self.version],
            env={
                **self.env,
                "PATH": str(fake_bin) + os.pathsep + self.env["PATH"],
                "CLIPPIZ_GITHUB_TOKEN": "sample_token",
                "GITHUB_TOKEN": "unused_github_token",
                "GH_TOKEN": "unused_gh_token",
                "TEST_INSTALLER": self.run_file.name,
            },
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("isolated installer", result.stdout)

    def test_installer_requests_direct_monitor_permission_once(self) -> None:
        build = subprocess.run(
            [str(PROJECT / "packaging" / "portable" / "build.sh")],
            cwd=str(PROJECT),
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        self.assertEqual(build.returncode, 0, build.stderr + build.stdout)

        stub = self.root / "stub-bin"
        stub.mkdir()
        marker = self.root / "kms-cap-granted"
        pkexec_log = self.root / "pkexec.log"
        getcap = stub / "getcap"
        getcap.write_text(
            "#!/bin/sh\n"
            f"if [ -f {shlex.quote(str(marker))} ]; then echo \"$1 cap_sys_admin=ep\"; fi\n",
            encoding="utf-8",
        )
        getcap.chmod(0o755)
        pkexec = stub / "pkexec"
        pkexec.write_text(
            "#!/bin/sh\n"
            f"printf '%s\\n' \"$*\" >> {shlex.quote(str(pkexec_log))}\n"
            f": > {shlex.quote(str(marker))}\n"
            "exit 0\n",
            encoding="utf-8",
        )
        pkexec.chmod(0o755)
        setcap = stub / "setcap"
        setcap.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        setcap.chmod(0o755)

        env = dict(self.env)
        env.pop("CLIPPIZ_NO_KMS_PERMISSION", None)
        env["PATH"] = str(stub) + os.pathsep + os.environ.get("PATH", "")
        install_dir = self.root / "permission-install" / "clippiz"
        first = self._run(
            "--install-dir", str(install_dir), "--no-links", "--no-desktop", env=env
        )
        self.assertEqual(first.returncode, 0, first.stderr + first.stdout)
        self.assertIn("Direct monitor permission granted.", first.stdout)
        self.assertTrue(marker.exists())
        logged = pkexec_log.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(logged), 1, logged)
        self.assertIn("setcap cap_sys_admin+ep", logged[0])
        self.assertIn(str(install_dir / "vendor" / "usr" / "bin" / "gsr-kms-server"), logged[0])

        # Re-running sees the existing capability and does not prompt again.
        second = self._run(
            "--install-dir", str(install_dir), "--no-links", "--no-desktop", env=env
        )
        self.assertEqual(second.returncode, 0, second.stderr + second.stdout)
        self.assertIn("Direct monitor permission already granted.", second.stdout)
        logged2 = pkexec_log.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(logged2), 1, logged2)

        # Explicit opt-out skips the prompt entirely.
        optout_dir = self.root / "permission-skip" / "clippiz"
        skip = self._run(
            "--install-dir",
            str(optout_dir),
            "--no-links",
            "--no-desktop",
            "--no-kms-permission",
            env=env,
        )
        self.assertEqual(skip.returncode, 0, skip.stderr + skip.stdout)
        self.assertIn("Skipped direct monitor permission", skip.stdout)
        self.assertEqual(pkexec_log.read_text(encoding="utf-8").strip().splitlines(), logged2)
