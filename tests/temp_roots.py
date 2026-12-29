"""Create isolated test roots that leave room for Unix daemon sockets.

Linux limits ``sun_path`` to 108 bytes including the trailing NUL. GitHub's
checkout path plus longer test prefixes can exceed that, so fall back to the
system temp directory when a project-local root would be too long.
"""

from __future__ import annotations

import tempfile
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
TESTS_TMP = PROJECT / "tests" / "tmp"
_SOCKET_PATH = "/run/daemon.sock"
# Keep headroom below the 108-byte AF_UNIX limit, including a trailing NUL.
_MAX_SOCKET_PATH = 100
_RANDOM_SUFFIX_LEN = 8


def _root_path_length(base: Path, prefix: str) -> int:
    return len(str(base)) + 1 + len(prefix) + _RANDOM_SUFFIX_LEN + len(_SOCKET_PATH)


def make_test_root(prefix: str, base: Path | None = None) -> Path:
    base = base or TESTS_TMP
    if _root_path_length(base, prefix) > _MAX_SOCKET_PATH:
        candidates = [Path(tempfile.gettempdir()), Path("/tmp")]
        base = min(
            (path for path in candidates if path.is_dir()),
            key=lambda path: len(str(path)),
        )
    base.mkdir(parents=True, exist_ok=True, mode=0o700)
    return Path(tempfile.mkdtemp(prefix=prefix, dir=base))
