"""Wrapper around the vendored gpu-screen-recorder (gsr) binary."""
from __future__ import annotations

import json
import logging
import os
import pwd
import re
import shutil
import socket
import subprocess
import time
from datetime import datetime, timedelta
from pathlib import Path

from . import desktop, paths

log = logging.getLogger("clippiz.gsr")


def capture_source(cfg: dict) -> str:
    if cfg.get("capture_mode") == "window":
        return "portal"
    source = cfg.get("capture_source") or "auto"
    # Older configs defaulted to "portal", which GSR does not support on X11.
    if source in ("auto", "portal") and desktop.session_type() == "x11":
        return "screen"
    return "portal" if source == "auto" else source


def capture_source_label(cfg: dict) -> str:
    source = capture_source(cfg)
    if source == "portal":
        return "Portal picker"
    if source == "screen":
        return "First monitor (screen)"
    if source.startswith("monitor:"):
        return f"Monitor {source.split(':', 1)[1]}"
    return source


def capture_mode_label(cfg: dict) -> str:
    """Human-readable recording source for status/UI."""
    if cfg.get("capture_mode") == "window":
        app = str(cfg.get("capture_window_app_id") or "").strip()
        title = str(cfg.get("capture_window_title") or "").strip()
        if app and title and title.casefold() != app.casefold():
            target = f"{app} — {title}"
        else:
            target = title or app
        return f"Specific App/Game ({target})" if target else "Specific App/Game"
    return f"Full Screen ({capture_source_label(cfg)})"


def build_command(cfg: dict) -> list[str]:
    """Translate config into the gpu-screen-recorder command line."""
    mode = cfg.get("capture_mode", "fullscreen")
    source = capture_source(cfg)
    cmd: list[str] = [str(paths.GSR_BIN)]
    token_file = paths.PORTAL_TOKEN_FILE

    if mode == "window":
        # Specific App/Game on niri: capture niri's Dynamic Cast Target through
        # the portal, then point that target at the chosen window via IPC. A
        # separate restore token avoids mixing Full Screen and window pickers.
        cmd += ["-w", "portal", "-restore-portal-session", "yes"]
        token_file = paths.WINDOW_PORTAL_TOKEN_FILE
    elif source == "portal":
        cmd += ["-w", "portal", "-restore-portal-session", "yes"]
    elif source == "screen":
        cmd += ["-w", "screen"]
    elif source.startswith("monitor:"):
        cmd += ["-w", source.split(":", 1)[1]]
    else:
        cmd += ["-w", "portal", "-restore-portal-session", "yes"]

    # Output/container and replay buffer.
    cmd += [
        "-c", "mp4",
        "-o", str(paths.CLIPS_DIR),
        "-r", str(int(cfg["buffer_seconds"])),
        "-replay-storage", "ram",
        "-restart-replay-on-save", "no",
        "-f", str(int(cfg["fps"])),
        "-cursor", "yes" if cfg["cursor"] else "no",
    ]

    # Encoder + codec.
    if cfg["encoder"] == "cpu":
        cmd += ["-encoder", "cpu", "-k", "h264"]
    else:
        cmd += ["-encoder", "gpu", "-k", cfg["codec"]]

    # Rate control.
    if cfg["rate_mode"] == "cbr":
        cmd += ["-bm", "cbr", "-q", str(int(cfg["bitrate_kbps"]))]
    else:
        cmd += ["-bm", "auto", "-q", cfg["quality"]]

    # Audio: desktop output and/or microphone. AAC in MP4 is broadly compatible
    # (gsr's default Opus-in-MP4 is not supported by every player/editor).
    if cfg["audio_output"]:
        cmd += ["-a", str(cfg.get("audio_output_device") or "default_output")]
    if cfg["audio_mic"]:
        cmd += ["-a", str(cfg.get("audio_input_device") or "default_input")]
    if cfg["audio_output"] or cfg["audio_mic"]:
        cmd += ["-ac", "aac", "-ab", "160"]

    # Control socket, portal token inside the project folder, quiet stats output,
    # and no personal metadata (device names etc.) embedded in clips.
    cmd += [
        "-ipc", str(paths.GSR_SOCK),
        "-portal-session-token-filepath", str(token_file),
        "-exclude-metadata", "yes",
        "-v", "no",
    ]
    return cmd



def parse_audio_devices(text: str) -> list[tuple[str, str]]:
    """Parse `gpu-screen-recorder --list-audio-devices` output."""
    devices: list[tuple[str, str]] = []
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line or "|" not in line:
            continue
        name, _, description = line.partition("|")
        name = name.strip()
        if not name:
            continue
        devices.append((name, description.strip() or name))
    return devices


def list_audio_devices() -> list[tuple[str, str]]:
    """Return [(device_name, description), ...]. Never raises."""
    if not paths.GSR_BIN.exists():
        return []
    try:
        result = subprocess.run(
            [str(paths.GSR_BIN), "--list-audio-devices"],
            capture_output=True,
            text=True,
            timeout=10,
            env=paths.child_env(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("--list-audio-devices failed: %s", exc)
        return []
    return parse_audio_devices(result.stdout or "")


def audio_device_options(
    devices: list[tuple[str, str]], kind: str, current: str = ""
) -> list[tuple[str, str]]:
    """Build [(device_id, label)] choices for output or input selection.

    gsr lists the default pseudo-devices plus PulseAudio/PipeWire sources;
    monitor sources (``*.monitor``) are output choices, the rest are inputs.
    """
    if kind == "output":
        default_id, default_label, want_monitor = (
            "default_output",
            "Default output",
            True,
        )
    else:
        default_id, default_label, want_monitor = (
            "default_input",
            "Default input",
            False,
        )
    options: list[tuple[str, str]] = [(default_id, default_label)]
    for name, description in devices:
        if name in ("default_output", "default_input"):
            continue
        is_monitor = name.endswith(".monitor")
        if is_monitor != want_monitor:
            continue
        label = (
            f"{description} ({name})"
            if description and description != name
            else name
        )
        if not any(existing == name for existing, _ in options):
            options.append((name, label))
    if current and not any(existing == current for existing, _ in options):
        options.append((current, f"{current} (saved / custom)"))
    return options


def requires_kms_server(cfg: dict) -> bool:
    """Whether to require the one-time KMS grant before starting capture."""
    if desktop.session_type() == "x11":
        # GSR chooses the backend for the X11 GPU (NvFBC or DRM). Let GSR
        # request authorization itself if it needs the KMS helper.
        return False
    source = capture_source(cfg)
    return source == "screen" or source.startswith("monitor:")


def kms_server_has_capability(path: Path | None = None) -> bool:
    """Return True if the bundled gsr-kms-server has effective CAP_SYS_ADMIN."""
    target = Path(path) if path is not None else paths.GSR_KMS_SERVER
    getcap = shutil.which("getcap")
    if not getcap or not target.is_file():
        return False
    try:
        result = subprocess.run(
            [getcap, str(target)],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    match = re.search(r"cap_sys_admin=([a-z]+)", result.stdout or "")
    return bool(match and "e" in match.group(1))


def _faillock_setting(key: str, default: int) -> int:
    """Read a numeric setting from faillock.conf (commented defaults ignored)."""
    try:
        with open("/etc/security/faillock.conf", encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                match = re.match(rf"{re.escape(key)}\s*=\s*(\d+)\s*$", line)
                if match:
                    return int(match.group(1))
    except OSError:
        pass
    return default


def faillock_lockout_status() -> dict | None:
    """Return lockout details if PAM faillock currently blocks this user.

    Only report a lockout while the configured unlock_time after the latest
    recorded failure has not yet elapsed. Returns None when faillock is
    unavailable, the user is not locked, or the tally cannot be parsed.
    """
    faillock = shutil.which("faillock")
    if not faillock:
        return None
    try:
        username = pwd.getpwuid(os.getuid()).pw_name
    except (KeyError, OSError):
        return None
    try:
        result = subprocess.run(
            [faillock, "--user", username, "--legacy-output"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
            env={**os.environ, "LC_ALL": "C"},
        )
    except (OSError, subprocess.SubprocessError):
        return None
    failures = 0
    latest: datetime | None = None
    source = ""
    for line in (result.stdout or "").splitlines():
        parts = line.split()
        if len(parts) < 5 or parts[0] != username:
            continue
        try:
            failures = int(parts[1])
            latest = datetime.strptime(f"{parts[2]} {parts[3]}", "%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
        source = " ".join(parts[4:])
        break
    if latest is None or failures <= 0:
        return None
    deny = max(1, _faillock_setting("deny", 3))
    if failures < deny:
        return None
    unlock_time = max(0, _faillock_setting("unlock_time", 600))
    now = datetime.now()
    if unlock_time == 0:
        remaining: int | None = None
        unlock_at = "until reset"
    else:
        elapsed = (now - latest).total_seconds()
        if elapsed >= unlock_time:
            return None
        remaining = max(1, int(unlock_time - elapsed))
        unlock_at = (latest + timedelta(seconds=unlock_time)).strftime("%H:%M:%S")
    return {
        "user": username,
        "failures": failures,
        "latest": latest.strftime("%Y-%m-%d %H:%M:%S"),
        "source": source,
        "remaining": remaining,
        "unlock_at": unlock_at,
    }


def faillock_lockout_message(status: dict) -> str:
    """Human-readable lockout explanation with unlock/reset instructions."""
    user = status.get("user") or "your user"
    remaining = status.get("remaining")
    if remaining is None:
        duration = "until reset by an administrator"
    else:
        minutes = max(1, (int(remaining) + 59) // 60)
        duration = f"until {status.get('unlock_at')} (~{minutes} min left)"
    failures = status.get("failures")
    count = f" after {failures} failed authentication attempts" if failures else ""
    return (
        f"Account {user} is temporarily locked by PAM faillock {duration}{count}. "
        "Passwords are not checked while locked — wait, reboot, or run as root: "
        f"sudo faillock --user {user} --reset"
    )


def grant_kms_server_capability(
    path: Path | None = None, timeout: float = 180.0
) -> tuple[bool, str]:
    """Ask for admin authentication once and setcap gsr-kms-server.

    Uses pkexec + setcap (no shell), so the user sees the normal polkit prompt
    once; afterwards direct monitor capture no longer triggers authentication
    per Start capture.
    """
    target = Path(path) if path is not None else paths.GSR_KMS_SERVER
    if target.is_symlink() or not target.is_file():
        return False, f"gsr-kms-server not found: {target}"
    if kms_server_has_capability(target):
        return True, "Direct monitor permission is already granted"
    lockout = faillock_lockout_status()
    if lockout:
        return False, faillock_lockout_message(lockout)
    pkexec = shutil.which("pkexec")
    setcap = shutil.which("setcap")
    if not pkexec or not setcap:
        return (
            False,
            "pkexec/setcap not available; run this once in a terminal: "
            f'sudo setcap cap_sys_admin+ep "{target}"',
        )
    try:
        result = subprocess.run(
            [pkexec, setcap, "cap_sys_admin+ep", str(target)],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Could not request permission: {exc}"
    if result.returncode != 0:
        lockout = faillock_lockout_status()
        if lockout:
            return False, faillock_lockout_message(lockout)
        detail = (result.stderr or result.stdout or "").strip()
        if detail:
            detail = detail.splitlines()[-1][:240]
        else:
            detail = f"exit code {result.returncode}"
        manual = f'sudo setcap cap_sys_admin+ep "{target}"'
        if (
            result.returncode in (126, 127)
            or "dismiss" in detail.lower()
            or "authentic" in detail.lower()
        ):
            return (
                False,
                "Permission not granted: authentication was cancelled or failed. "
                "Use your own Linux account password (not the root password); if "
                "the account is temporarily locked after failed attempts, wait a "
                f"few minutes or run `sudo faillock --user $USER --reset`. "
                f"Manual fallback: {manual}",
            )
        return False, f"Permission not granted: {detail}. Manual fallback: {manual}"
    if not kms_server_has_capability(target):
        return False, "setcap finished but CAP_SYS_ADMIN was not detected on gsr-kms-server"
    return True, "Direct monitor permission granted"


def list_monitors() -> list[tuple[str, str]]:
    """Return [(name, 'WxH'), ...] from gsr --list-monitors. Never raises."""
    if not paths.GSR_BIN.exists():
        return []
    try:
        result = subprocess.run(
            [str(paths.GSR_BIN), "--list-monitors"],
            capture_output=True, text=True, timeout=10, env=paths.child_env(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("--list-monitors failed: %s", exc)
        return []
    monitors: list[tuple[str, str]] = []
    for line in result.stdout.splitlines():
        line = line.strip()
        if not line or "|" not in line:
            continue
        name, _, resolution = line.partition("|")
        name = name.strip()
        if name:
            monitors.append((name, resolution.strip() or "?"))
    return monitors


def gsr_version() -> str:
    try:
        result = subprocess.run(
            [str(paths.GSR_BIN), "--version"],
            capture_output=True, text=True, timeout=5, env=paths.child_env(),
        )
        text = (result.stdout or result.stderr).strip().splitlines()
        return text[0].strip() if text else "unknown"
    except (OSError, subprocess.SubprocessError):
        return "not available"


def gsr_info() -> dict:
    """Parse gsr --info into a dict of sections. Never raises."""
    info: dict = {}
    if not paths.GSR_BIN.exists():
        return info
    try:
        result = subprocess.run(
            [str(paths.GSR_BIN), "--info"],
            capture_output=True, text=True, timeout=30, env=paths.child_env(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        log.warning("--info failed: %s", exc)
        return info
    section = None
    for raw in result.stdout.splitlines():
        line = raw.strip()
        if not line:
            continue
        if line.startswith("section="):
            section = line.split("=", 1)[1]
            info[section] = []
        elif section is not None:
            info[section].append(line)
    return info


def ipc_connect_alive() -> bool:
    """True if gsr is listening on its IPC socket."""
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(0.25)
    try:
        sock.connect(str(paths.GSR_SOCK))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def save_replay(seconds: int | None = None, restart_replay: bool | None = None,
                timeout: float = 180.0) -> str:
    """Ask gsr to save the replay buffer. Returns the saved file path."""
    request: dict = {"id": 1, "name": "save-replay"}
    data: dict = {}
    if seconds is not None:
        if int(seconds) <= 0:
            raise ValueError("seconds must be greater than 0")
        data["seconds"] = int(seconds)
    if restart_replay is not None:
        data["restart-replay"] = bool(restart_replay)
    if data:
        request["data"] = data

    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        try:
            sock.connect(str(paths.GSR_SOCK))
        except OSError as exc:
            raise RuntimeError("Capture is not running (gsr socket unavailable)") from exc
        payload = (json.dumps(request) + "\n").encode("utf-8")
        sock.sendall(payload)
        buffer = b""
        while b"\n" not in buffer:
            chunk = sock.recv(65536)
            if not chunk:
                break
            buffer += chunk
            if len(buffer) > 1024 * 1024:
                raise RuntimeError("Invalid reply from gsr (too large)")
    except socket.timeout as exc:
        raise RuntimeError("Timed out waiting for gsr to save the replay") from exc
    finally:
        sock.close()

    line = buffer.split(b"\n", 1)[0].strip()
    if not line:
        raise RuntimeError("gsr closed the connection without replying")
    try:
        reply = json.loads(line.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"Invalid reply from gsr: {line[:200]!r}") from exc
    if not isinstance(reply, dict):
        raise RuntimeError(f"Invalid reply from gsr: {line[:200]!r}")

    if reply.get("result") != "ok":
        message = reply.get("data") or "gsr failed to save the replay"
        raise RuntimeError(str(message))
    path = reply.get("data")
    if not isinstance(path, str) or not path:
        raise RuntimeError("gsr did not return a file path")
    return path


def read_new_log(offset: int) -> tuple[str, int]:
    """Read bytes appended to logs/gsr.log since offset. Returns (text, new_offset)."""
    path = paths.GSR_LOG
    try:
        size = path.stat().st_size
    except OSError:
        return "", offset
    if size < offset:
        offset = 0  # log was truncated/replaced
    if size == offset:
        return "", offset
    try:
        with open(path, "rb") as fh:
            fh.seek(offset)
            data = fh.read(min(size - offset, 256 * 1024))
    except OSError:
        return "", offset
    return data.decode("utf-8", errors="replace"), offset + len(data)


def log_tail_lines(offset: int = 0, max_lines: int = 30) -> list[str]:
    text, _ = read_new_log(offset)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[-max_lines:]


def find_error_line(text: str) -> str:
    """Extract the most useful error message from a chunk of gsr log text."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    for line in reversed(lines):
        lowered = line.lower()
        if "error" in lowered or "failed" in lowered:
            if line.startswith("gsr error:"):
                line = line[len("gsr error:"):].strip()
            return line
    return lines[-1] if lines else ""


def download_hint() -> str:
    """Human-readable help if gsr is missing/broken."""
    return (
        f"gpu-screen-recorder binary not found at {paths.GSR_BIN}. "
        "It must stay vendored inside the project folder (see README.md)."
    )
