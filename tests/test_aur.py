"""Tests for the Arch/AUR system-package launcher."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
WRAPPER = PROJECT / "packaging" / "aur" / "clippiz"
TESTS_TMP = PROJECT / "tests" / "tmp"


class AurWrapperTests(unittest.TestCase):
    def test_wrapper_uses_package_code_and_user_data_root(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        root = Path(tempfile.mkdtemp(prefix="aur_wrapper_", dir=TESTS_TMP))
        try:
            env = {
                **os.environ,
                "CLIPPIZ_SYSTEM_PACKAGE_DIR": str(PROJECT),
                "CLIPPIZ_ROOT": str(root / "data"),
                "CLIPPIZ_ENTRYPOINT": str(WRAPPER),
                "CLIPPIZ_VENDOR_PACKAGE": "1",
                "HOME": str(root / "home"),
                "XDG_CONFIG_HOME": str(root / "xdg-config"),
                "CLIPPIZ_NO_AUTOSTART": "1",
                "CLIPPIZ_NO_TRAY": "1",
                "CLIPPIZ_NO_SOUND": "1",
            }
            version = subprocess.run(
                [sys.executable, str(WRAPPER), "--version"],
                cwd=str(root),
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(version.returncode, 0, version.stderr)
            self.assertIn("Clippiz", version.stdout)

            clips = subprocess.run(
                [sys.executable, str(WRAPPER), "clips", "--json"],
                cwd=str(root),
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(clips.returncode, 0, clips.stderr)
            self.assertEqual(clips.stdout.strip(), "[]")

            include = subprocess.run(
                [sys.executable, str(WRAPPER), "include-line"],
                cwd=str(root),
                env=env,
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            self.assertEqual(include.returncode, 0, include.stderr)
            self.assertTrue((root / "data").is_dir())
            self.assertTrue((root / "data" / "integrations" / "niri-binds.kdl").is_file())
            self.assertFalse((PROJECT / "clips").exists())
        finally:
            shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
