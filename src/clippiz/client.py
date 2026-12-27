"""Tiny JSON-over-unix-socket client for the Clippiz daemon."""
from __future__ import annotations

import json
import logging
import os
import socket
import subprocess
import sys
import time

from . import paths

log = logging.getLogger("clippiz.client")


class DaemonError(Exception):
    pass


class DaemonUnavailable(DaemonError):
    pass


def request(cmd: str, payload: dict | None = None, timeout: float = 5.0) -> dict:
    """Send a command to the daemon. Returns the reply's ``data`` field."""
    body: dict = {"cmd": cmd}
    if payload:
        body["data"] = payload
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    buffer = b""
    try:
        try:
            sock.connect(str(paths.DAEMON_SOCK))
        except (FileNotFoundError, ConnectionRefusedError, OSError) as exc:
            raise DaemonUnavailable("Clippiz daemon is not running") from exc
        try:
            sock.sendall((json.dumps(body) + "\n").encode("utf-8"))
            while b"\n" not in buffer:
                chunk = sock.recv(65536)
                if not chunk:
                    break
                buffer += chunk
                if len(buffer) > 4 * 1024 * 1024:
                    raise DaemonError("Reply from daemon is too large")
        except socket.timeout as exc:
            raise DaemonError(f"Daemon timed out answering '{cmd}'") from exc
        except OSError as exc:
            # The daemon can close the socket mid-request (e.g. while shutting
            # down); surface a DaemonError, never a raw OSError, to callers.
            raise DaemonUnavailable("Clippiz daemon closed the connection") from exc
    finally:
        sock.close()

    line = buffer.split(b"\n", 1)[0].strip()
    if not line:
        raise DaemonError("Daemon closed the connection without a reply")
    try:
        reply = json.loads(line.decode("utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise DaemonError("Invalid reply from daemon") from exc
    if not isinstance(reply, dict):
        raise DaemonError("Invalid reply from daemon")
    if not reply.get("ok"):
        raise DaemonError(str(reply.get("error") or "Daemon reported an error"))
    data = reply.get("data")
    return data if isinstance(data, dict) else {"value": data}


def daemon_status(timeout: float = 0.7) -> dict | None:
    """Return daemon status dict or None if the daemon is unreachable."""
    try:
        return request("status", timeout=timeout)
    except DaemonError:
        return None


def daemon_online() -> bool:
    return daemon_status(timeout=0.3) is not None


def _log_tail(lines: int = 12) -> str:
    try:
        with open(paths.DAEMON_LOG, "r", encoding="utf-8", errors="replace") as fh:
            content = fh.read()[-8000:]
        tail = [ln for ln in content.splitlines() if ln.strip()][-lines:]
        return "\n".join(tail)
    except OSError:
        return ""


def ensure_daemon(wait: float = 10.0, start_capture: bool = True) -> dict:
    """Start the daemon in the background if it isn't already running.

    A daemon that is in the middle of shutting down is not considered ready:
    a fresh daemon is spawned and allowed to wait for the old one to release
    its single-instance lock (the old daemon keeps it until gsr has exited).
    When *start_capture* is false a freshly spawned daemon comes up with
    capture stopped (the gallery uses this so opening the app never starts
    recording on its own). An already-running daemon keeps its current state.
    """
    status = daemon_status(timeout=0.4)
    if status is not None and not status.get("shutting_down"):
        return status
    paths.ensure_dirs()
    if not paths.ENTRYPOINT.exists():
        raise DaemonError(f"Entrypoint missing: {paths.ENTRYPOINT}")
    wait = max(float(wait), 1.0)
    deadline = time.monotonic() + wait
    spawned = False
    while time.monotonic() < deadline:
        status = daemon_status(timeout=0.4)
        if status is not None and not status.get("shutting_down"):
            return status
        if not spawned:
            log_fh = None
            try:
                log_fh = open(paths.DAEMON_LOG, "ab", buffering=0)
                os.fchmod(log_fh.fileno(), 0o600)
            except OSError as exc:
                if log_fh is not None:
                    try:
                        log_fh.close()
                    except OSError:
                        pass
                raise DaemonError(f"Cannot open daemon log: {exc}") from exc
            try:
                # Never unlink an existing socket here: the daemon may be in the
                # middle of starting up. The daemon removes stale sockets itself
                # while holding the single-instance flock, so concurrent callers
                # are safe.
                subprocess.Popen(
                    [sys.executable, str(paths.ENTRYPOINT), "daemon"],
                    stdin=subprocess.DEVNULL,
                    stdout=log_fh,
                    stderr=subprocess.STDOUT,
                    cwd=str(paths.ROOT),
                    env={
                        **os.environ,
                        "PYTHONUNBUFFERED": "1",
                        "CLIPPIZ_ROOT": str(paths.ROOT),
                        # If an old daemon is still shutting down (stopping gsr
                        # while holding the lock), the new process waits for it
                        # instead of giving up as "already running".
                        "CLIPPIZ_DAEMON_WAIT_LOCK": f"{wait + 2.0:.1f}",
                        "CLIPPIZ_START_CAPTURE": "1" if start_capture else "0",
                    },
                    start_new_session=True,
                    close_fds=True,
                )
            except OSError as exc:
                raise DaemonError(f"Could not start daemon: {exc}") from exc
            finally:
                try:
                    log_fh.close()
                except OSError:
                    pass
            spawned = True
            time.sleep(0.05)
            continue
        time.sleep(0.15)
    tail = _log_tail()
    if status is not None and status.get("shutting_down"):
        raise DaemonError("Daemon is still shutting down" + (f":\n{tail}" if tail else ""))
    raise DaemonError("Daemon did not start" + (f":\n{tail}" if tail else ""))


def wait_until_capturing(timeout: float = 10.0) -> dict | None:
    """Wait until daemon state leaves 'starting' (running or error) or timeout."""
    deadline = time.monotonic() + timeout
    status = None
    while time.monotonic() < deadline:
        status = daemon_status(timeout=0.5)
        if status is not None and status.get("state") in ("running", "error"):
            return status
        time.sleep(0.2)
    return status
