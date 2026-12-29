"""Shared fake gpu-screen-recorder engine for tests.

Implements just enough of gsr replay-mode behaviour: prints the portal-ready
log marker, listens on the -ipc socket, records received JSON requests and
answers save-replay by writing a file into the -o directory.
"""

from __future__ import annotations

import os
from pathlib import Path

FAKE_GSR = r'''#!/usr/bin/env python3
import json, os, signal, socket, sys, time

args = sys.argv[1:]
if "--version" in args:
    print("gpu-screen-recorder 6.2.4 (amd)")
    sys.exit(0)
if "--list-monitors" in args:
    print("HDMI-A-1|1920x1080")
    sys.exit(0)
if "--list-audio-devices" in args:
    print("default_output|Default output")
    print("default_input|Default input")
    print("alsa_output.pci.monitor|Monitor of Built-in Audio")
    print("alsa_input.pci|Built-in Microphone")
    sys.exit(0)
if "--info" in args:
    print("section=video_codecs")
    for codec in ("h264", "hevc", "av1", "h264_software"):
        print(codec)
    sys.exit(0)

def opt(name):
    for i, a in enumerate(args):
        if a == name and i + 1 < len(args):
            return args[i + 1]
    return None

outdir = opt("-o") or "."
ipc = opt("-ipc")
os.makedirs(outdir, exist_ok=True)

args_log = os.environ.get("FAKE_GSR_ARGS_LOG")
if args_log:
    with open(args_log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(args) + "\n")

crash_after = None
crash_marker = os.environ.get("FAKE_GSR_CRASH_ONCE_FILE")
if crash_marker:
    os.makedirs(os.path.dirname(crash_marker), exist_ok=True)
    try:
        fd = os.open(crash_marker, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        os.write(fd, b"first fake capture should crash")
        os.close(fd)
        crash_after = time.monotonic() + 3.5
    except FileExistsError:
        pass

srv = None
if ipc:
    try:
        os.unlink(ipc)
    except FileNotFoundError:
        pass
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(ipc)
    srv.listen(8)
    srv.settimeout(0.2)

running = True
def stop(*_a):
    global running
    running = False
signal.signal(signal.SIGTERM, stop)
signal.signal(signal.SIGINT, stop)

portal = opt("-w") == "portal"
if portal:
    print("gsr info: gsr_capture_portal_start: pipewire negotiation finished", flush=True)
if portal and os.environ.get("FAKE_GSR_WRITE_PORTAL_TOKEN") == "1":
    token_path = opt("-portal-session-token-filepath")
    if token_path:
        try:
            os.makedirs(os.path.dirname(token_path), exist_ok=True)
            with open(token_path, "wb") as fh:
                fh.write(b"fake-portal-restore-token")
        except OSError:
            pass
counter = 0
while running:
    if crash_after is not None and time.monotonic() >= crash_after:
        break
    if srv is None:
        time.sleep(0.1)
        continue
    try:
        conn, _ = srv.accept()
    except socket.timeout:
        continue
    except OSError:
        break
    data = b""
    conn.settimeout(2.0)
    try:
        while b"\n" not in data:
            chunk = conn.recv(65536)
            if not chunk:
                break
            data += chunk
    except OSError:
        pass
    try:
        req = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
    except Exception:
        req = {}
    req_log = os.environ.get("FAKE_GSR_REQUEST_LOG")
    if req_log:
        with open(req_log, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(req) + "\n")
    if req.get("name") == "save-replay":
        counter += 1
        path = os.path.join(outdir, "Replay_fake_%d_%d.mp4" % (int(time.time()), counter))
        with open(path, "wb") as fh:
            fh.write(b"fake-mp4-data" * 128)
        reply = {"id": req.get("id"), "result": "ok", "data": path}
    else:
        reply = {"id": req.get("id"), "result": "ok", "data": "ok"}
    try:
        conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))
        conn.close()
    except OSError:
        pass
if srv is not None:
    try:
        srv.close()
    except OSError:
        pass
if ipc:
    try:
        os.unlink(ipc)
    except OSError:
        pass
if crash_after is not None:
    sys.exit(23)
'''


def install_fake_gsr(root: Path) -> Path:
    """Install the fake engine under <root>/vendor/usr/bin/gpu-screen-recorder."""
    bindir = root / "vendor" / "usr" / "bin"
    bindir.mkdir(parents=True, exist_ok=True)
    fake = bindir / "gpu-screen-recorder"
    fake.write_text(FAKE_GSR, encoding="utf-8")
    fake.chmod(0o755)
    return fake
