"""Regression tests for isolated test-root paths and Unix sockets."""

from __future__ import annotations

import shutil
import socket
import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
TESTS_DIR = PROJECT / "tests"
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from temp_roots import make_test_root  # noqa: E402


class TempRootTests(unittest.TestCase):
    def test_long_base_falls_back_to_a_short_socket_root(self) -> None:
        long_base = Path("/tmp") / ("deep-checkout-directory-" * 8)
        root = make_test_root("window_capture_", base=long_base)
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.assertNotIn(str(long_base), str(root))
        sock_path = root / "run" / "daemon.sock"
        sock_path.parent.mkdir()
        self.assertLessEqual(len(str(sock_path)), 107)
        sock = socket.socket(socket.AF_UNIX)
        try:
            sock.bind(str(sock_path))
        finally:
            sock.close()


if __name__ == "__main__":
    unittest.main()
