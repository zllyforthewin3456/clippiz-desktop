"""All filesystem locations used by Clippiz.

Everything the app creates lives inside the project folder ("the main folder").
Nothing is installed or written outside of it by design.
"""
from __future__ import annotations

import os
from pathlib import Path

# Folder that holds code + runtime state. Tests can point this at a temp folder
# inside the project via CLIPPIZ_ROOT without touching the real data.
_PACKAGE_ROOT = Path(__file__).resolve().parent.parent.parent
ROOT = Path(os.environ.get("CLIPPIZ_ROOT", str(_PACKAGE_ROOT))).resolve()

# The launcher always lives next to the package in the real project folder,
# even when ROOT is redirected for tests. niri binds spawn this path.
ENTRYPOINT = _PACKAGE_ROOT / "clippiz"

# Vendored gpu-screen-recorder (extracted from the Arch package into vendor/)
VENDOR_BIN = ROOT / "vendor" / "usr" / "bin"
GSR_BIN = VENDOR_BIN / "gpu-screen-recorder"
GSR_CLI = VENDOR_BIN / "gsr-cli"
GSR_KMS_SERVER = VENDOR_BIN / "gsr-kms-server"

CLIPS_DIR = ROOT / "clips"
CONFIG_DIR = ROOT / "config"
CONFIG_FILE = CONFIG_DIR / "config.json"
XDG_CONFIG_DIR = CONFIG_DIR / "xdg"
PORTAL_TOKEN_FILE = CONFIG_DIR / "portal_token"
WINDOW_PORTAL_TOKEN_FILE = CONFIG_DIR / "portal_token_window"

LOG_DIR = ROOT / "logs"
DAEMON_LOG = LOG_DIR / "daemon.log"
GSR_LOG = LOG_DIR / "gsr.log"
GUI_LOG = LOG_DIR / "gui.log"

RUN_DIR = ROOT / "run"
DAEMON_SOCK = RUN_DIR / "daemon.sock"
DAEMON_PID = RUN_DIR / "daemon.pid"
DAEMON_LOCK = RUN_DIR / "daemon.lock"
GSR_SOCK = RUN_DIR / "gsr.sock"

CACHE_DIR = ROOT / "cache"
XDG_CACHE_DIR = CACHE_DIR / "xdg"
THUMB_DIR = CACHE_DIR / "thumbs"

INTEGRATIONS_DIR = ROOT / "integrations"
NIRI_BINDS_FILE = INTEGRATIONS_DIR / "niri-binds.kdl"

BUGS_DIR = ROOT / "bugs"

# Tools that are expected to be installed on the system (read-only use).
FFMPEG = "ffmpeg"
FFPROBE = "ffprobe"


def ensure_dirs() -> None:
    directories = (
        CLIPS_DIR,
        CONFIG_DIR,
        XDG_CONFIG_DIR,
        LOG_DIR,
        RUN_DIR,
        CACHE_DIR,
        XDG_CACHE_DIR,
        THUMB_DIR,
        INTEGRATIONS_DIR,
        BUGS_DIR,
    )
    for d in directories:
        mode = 0o700 if d in (CONFIG_DIR, LOG_DIR, RUN_DIR) else 0o755
        d.mkdir(parents=True, exist_ok=True, mode=mode)

    # Portal restore tokens are session-sensitive, and gpu-screen-recorder
    # includes them verbatim in logs. Tighten these app-private directories
    # even when they were created by an earlier version under umask 022.
    for d in (CONFIG_DIR, LOG_DIR, RUN_DIR):
        try:
            if not d.is_symlink():
                d.chmod(0o700)
        except OSError:
            pass

    # Likewise tighten existing files (e.g. logs created before the daemon
    # switched to umask 077). Never follow a user-provided symlink here.
    for p in (
        CONFIG_FILE,
        PORTAL_TOKEN_FILE,
        WINDOW_PORTAL_TOKEN_FILE,
        DAEMON_LOG,
        GSR_LOG,
    ):
        try:
            if p.is_file() and not p.is_symlink():
                p.chmod(0o600)
        except OSError:
            pass


def child_env() -> dict[str, str]:
    """Environment for gpu-screen-recorder subprocesses.

    Redirects XDG config/cache into the project folder so gsr never writes
    outside it. XDG_RUNTIME_DIR and WAYLAND_DISPLAY are kept so it can talk
    to the running compositor.
    """
    env = os.environ.copy()
    env["XDG_CONFIG_HOME"] = str(XDG_CONFIG_DIR)
    env["XDG_CACHE_HOME"] = str(XDG_CACHE_DIR)
    return env


def user_niri_config_dir() -> Path:
    base = os.environ.get("XDG_CONFIG_HOME")
    if base:
        return Path(base) / "niri"
    return Path.home() / ".config" / "niri"


def user_niri_config_file() -> Path:
    return user_niri_config_dir() / "config.kdl"
