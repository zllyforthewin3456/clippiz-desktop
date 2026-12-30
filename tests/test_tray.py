"""Tests for the StatusNotifierItem system tray integration."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from fake_engine import install_fake_gsr  # noqa: E402
from temp_roots import make_test_root  # noqa: E402


class TrayIconTests(unittest.TestCase):
    def test_plain_and_recording_icons(self) -> None:
        from clippiz import tray

        plain = tray.tray_pixmaps(False)
        recording = tray.tray_pixmaps(True)
        self.assertEqual([item[0] for item in plain], list(tray.ICON_SIZES))
        self.assertEqual([item[1] for item in plain], list(tray.ICON_SIZES))
        by_size_plain = {w: bytes(data) for w, _h, data in plain}
        by_size_rec = {w: bytes(data) for w, _h, data in recording}
        self.assertEqual(len(by_size_plain[64]), 64 * 64 * 4)
        self.assertNotEqual(by_size_plain[64], by_size_rec[64])

        def pixel(data: bytes, x: int, y: int) -> tuple[int, int, int, int]:
            # StatusNotifierItem IconPixmap: network-byte-order ARGB32.
            idx = (y * 64 + x) * 4
            return tuple(data[idx : idx + 4])  # type: ignore[return-value]

        # Corner is transparent; play glyph centre is opaque white.
        self.assertEqual(pixel(by_size_plain[64], 0, 0)[0], 0)
        self.assertEqual(pixel(by_size_plain[64], 31, 34), (255, 255, 255, 255))
        # Bottom-right recording badge: green when recording, dark plain tile otherwise.
        plain_badge = pixel(by_size_plain[64], 51, 51)
        rec_badge = pixel(by_size_rec[64], 51, 51)
        self.assertNotEqual(plain_badge, rec_badge)
        self.assertGreater(rec_badge[2], 150)  # green channel
        self.assertLess(rec_badge[1], 100)     # red channel
        self.assertEqual(rec_badge[0], 255)
        self.assertLess(plain_badge[2], 100)


class GalleryProcessMatchTests(unittest.TestCase):
    def test_matches_default_install_without_root_env(self) -> None:
        from clippiz import daemon

        entry = str((PROJECT / "clippiz").resolve())
        root = str(PROJECT.resolve())
        self.assertTrue(
            daemon.gallery_process_matches(
                ["python3", entry], None, None, entry, root, root
            )
        )
        # Regression: package code lives in src/, while the data/install root is
        # its parent. Without CLIPPIZ_ROOT the installed desktop launcher must
        # still be matched and closed on tray Quit.
        self.assertFalse(
            daemon.gallery_process_matches(
                ["python3", entry],
                None,
                None,
                entry,
                root,
                str((PROJECT / "src").resolve()),
            )
        )
        self.assertTrue(
            daemon.gallery_process_matches(
                ["python3", "clippiz", "gui"],
                root,
                None,
                entry,
                root,
                root,
            )
        )
        self.assertTrue(
            daemon.gallery_process_matches(
                ["python3", entry],
                None,
                root,
                entry,
                root,
                str((PROJECT / "src").resolve()),
            )
        )
        self.assertFalse(
            daemon.gallery_process_matches(
                ["python3", entry],
                None,
                "/tmp/other-clippiz-root",
                entry,
                root,
                root,
            )
        )
        self.assertFalse(
            daemon.gallery_process_matches(
                ["python3", entry, "save"], None, None, entry, root, root
            )
        )
        self.assertFalse(
            daemon.gallery_process_matches(
                ["python3", "not-clippiz"], root, None, entry, root, root
            )
        )


@unittest.skipUnless(shutil.which("dbus-run-session"), "dbus-run-session is required")
class TrayServiceTests(unittest.TestCase):
    def test_sni_registers_and_updates_green_dot(self) -> None:
        script = r"""
import os, sys, threading, time, traceback
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
import gi
gi.require_version("Gio", "2.0")
gi.require_version("GLib", "2.0")
from gi.repository import Gio, GLib
from clippiz.tray import (
    TrayService, IFACE, OBJECT_PATH, MENU_ITEM_SAVE, MENU_ITEM_CAPTURE,
    MENU_ITEM_OPEN_FOLDER, MENU_ITEM_SAVE_30, MENU_ITEM_SAVE_60,
)

WATCHER_XML = '''
<node>
  <interface name="org.kde.StatusNotifierWatcher">
    <method name="RegisterStatusNotifierItem">
      <arg name="service" type="s" direction="in"/>
    </method>
    <property name="IsStatusNotifierHostRegistered" type="b" access="read"/>
    <property name="ProtocolVersion" type="i" access="read"/>
    <property name="RegisteredStatusNotifierItems" type="as" access="read"/>
  </interface>
</node>
'''

flags = (
    Gio.DBusConnectionFlags.AUTHENTICATION_CLIENT
    | Gio.DBusConnectionFlags.MESSAGE_BUS_CONNECTION
)
address = Gio.dbus_address_get_for_bus_sync(Gio.BusType.SESSION, None)
registered = []
watcher_error = []
watcher_ready = threading.Event()
watcher_state = {"loop": None, "ctx": None}

def watcher_thread():
    try:
        ctx = GLib.MainContext.new()
        ctx.push_thread_default()
        conn = Gio.DBusConnection.new_for_address_sync(address, flags, None, None)
        info = Gio.DBusNodeInfo.new_for_xml(WATCHER_XML).interfaces[0]

        def method(c, sender, path, iface, name, params, invocation):
            item = params.unpack()[0]
            registered.append(item)
            invocation.return_value(None)

        def getprop(c, sender, path, iface, prop):
            if prop == "IsStatusNotifierHostRegistered":
                return GLib.Variant("b", True)
            if prop == "ProtocolVersion":
                return GLib.Variant("i", 0)
            if prop == "RegisteredStatusNotifierItems":
                return GLib.Variant("as", list(registered))
            return None

        conn.register_object("/StatusNotifierWatcher", info, method, getprop, None)
        reply = conn.call_sync(
            "org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus",
            "RequestName", GLib.Variant("(su)", ("org.kde.StatusNotifierWatcher", 0)),
            GLib.VariantType.new("(u)"), Gio.DBusCallFlags.NONE, 2000, None,
        )
        assert reply.unpack()[0] in (1, 4), reply.unpack()
        loop = GLib.MainLoop.new(ctx, False)
        watcher_state["loop"] = loop
        watcher_ready.set()
        loop.run()
        try:
            conn.close_sync(None)
        except Exception:
            pass
        ctx.pop_thread_default()
    except Exception:
        watcher_error.append(traceback.format_exc())
        watcher_ready.set()

w = threading.Thread(target=watcher_thread, daemon=True)
w.start()
if not watcher_ready.wait(5) or watcher_error:
    print("WATCHER_ERROR", watcher_error, flush=True)
    sys.exit(2)

client = Gio.DBusConnection.new_for_address_sync(address, flags, None, None)
activated = []

def call(service, iface, method, params=None, reply_type="()", timeout=3000):
    return client.call_sync(
        service, OBJECT_PATH, iface, method,
        params if params is not None else GLib.Variant("()", ()),
        GLib.VariantType.new(reply_type), Gio.DBusCallFlags.NONE, timeout, None,
    )

def menu_call(service, method, params=None, reply_type="()", timeout=3000):
    return client.call_sync(
        service, "/MenuBar", "com.canonical.dbusmenu", method,
        params if params is not None else GLib.Variant("()", ()),
        GLib.VariantType.new(reply_type), Gio.DBusCallFlags.NONE, timeout, None,
    )

def menu_labels(raw):
    def unwrap(value):
        return value.unpack() if hasattr(value, "unpack") else value
    node = unwrap(raw)
    if isinstance(node, tuple) and len(node) == 2 and isinstance(node[1], tuple):
        node = node[1]
    _id, props, children = node
    out = []
    if isinstance(props, dict) and "label" in props:
        out.append(unwrap(props["label"]))
    for child in children:
        out.extend(menu_labels(child))
    return out

def get_prop(service, prop):
    return call(
        service, "org.freedesktop.DBus.Properties", "Get",
        GLib.Variant("(ss)", (IFACE, prop)), "(v)",
    ).unpack()[0]

def pixel(data, x, y):
    raw = bytes(data)
    idx = (y * 64 + x) * 4
    return tuple(raw[idx:idx + 4])

def icon64(data):
    for w, h, raw in list(data):
        if w == 64 and h == 64:
            return bytes(raw)
    raise AssertionError("64x64 icon pixel missing")

failed = []
def fail(msg):
    failed.append(msg)
    print("FAIL:", msg, flush=True)

tray = TrayService(
    on_activate=lambda: activated.append("activate"),
    on_quit=lambda: activated.append("quit"),
    on_save=lambda: activated.append("save"),
    on_toggle_capture=lambda: activated.append("capture"),
    on_save_seconds=lambda seconds: activated.append("save:%d" % seconds),
    on_open_folder=lambda: activated.append("open-folder"),
)
try:
    tray.set_capture_state("stopped", "Capture stopped")
    tray.start()
    deadline = time.monotonic() + 5.0
    while not registered and time.monotonic() < deadline:
        time.sleep(0.05)
    if not registered:
        fail("TrayService did not call RegisterStatusNotifierItem")
        raise RuntimeError("not registered")
    service = registered[0]
    print("registered_service=", service, flush=True)

    title = get_prop(service, "Title")
    if title != "Clippiz — Stopped":
        fail("stopped title wrong: %r" % title)
    status = get_prop(service, "Status")
    if status != "Active":
        fail("stopped status not Active: %r" % status)
    plain_icon = icon64(get_prop(service, "IconPixmap"))
    if pixel(plain_icon, 51, 51)[2] > 150:
        fail("plain tray icon unexpectedly has green badge")

    tray.set_capture_state("running", "Capturing")
    deadline = time.monotonic() + 3.0
    title = ""
    while time.monotonic() < deadline:
        title = get_prop(service, "Title")
        if title == "Clippiz — Recording":
            break
        time.sleep(0.05)
    if title != "Clippiz — Recording":
        fail("recording title did not update: %r" % title)
    rec_icon = icon64(get_prop(service, "IconPixmap"))
    rec_badge = pixel(rec_icon, 51, 51)
    if not (rec_badge[0] == 255 and rec_badge[2] > 150 and rec_badge[1] < 100):
        fail("recording tray icon has no green badge: %r" % (rec_badge,))
    if plain_icon == rec_icon:
        fail("icon pixmap did not change between stopped and recording")

    call(service, IFACE, "Activate", GLib.Variant("(ii)", (0, 0)))
    deadline = time.monotonic() + 2.0
    while not activated and time.monotonic() < deadline:
        time.sleep(0.05)
    if activated != ["activate"]:
        fail("tray Activate did not call callback: %r" % (activated,))

    tray.set_capture_state("stopped", "Capture stopped")
    deadline = time.monotonic() + 3.0
    while time.monotonic() < deadline:
        title = get_prop(service, "Title")
        if title == "Clippiz — Stopped":
            break
        time.sleep(0.05)
    if title != "Clippiz — Stopped":
        fail("stopped title did not update back: %r" % title)
    plain2 = icon64(get_prop(service, "IconPixmap"))
    if pixel(plain2, 51, 51)[2] > 150:
        fail("green badge stayed after recording stopped")

    # Right-click menu (DBusMenu): Open and Quit actions.
    menu_path = get_prop(service, "Menu")
    if menu_path != "/MenuBar":
        fail("SNI Menu property wrong: %r" % (menu_path,))
    layout = menu_call(
        service, "GetLayout", GLib.Variant("(iias)", (0, -1, [])), "(u(ia{sv}av))"
    )
    labels = menu_labels(layout.unpack())
    print("menu_labels=", labels, flush=True)
    if "Open Clippiz" not in labels or "Quit Clippiz" not in labels:
        fail("DBusMenu layout missing actions: %r" % (labels,))
    if "Save Clip" not in labels or "Start Capture" not in labels:
        fail("DBusMenu layout missing quick actions: %r" % (labels,))
    if "Save last 30 seconds" not in labels or "Save last 60 seconds" not in labels:
        fail("DBusMenu layout missing save-duration submenu: %r" % (labels,))
    if "Save last" not in labels:
        fail("DBusMenu save-duration submenu parent has no label: %r" % (labels,))
    if "Open clips folder" not in labels:
        fail("DBusMenu layout missing open-folder action: %r" % (labels,))
    menu_call(service, "Event", GLib.Variant("(isvu)", (3, "clicked", GLib.Variant("s", ""), 0)))
    deadline = time.monotonic() + 2.0
    while "quit" not in activated and time.monotonic() < deadline:
        time.sleep(0.05)
    if "quit" not in activated:
        fail("Quit menu action did not call on_quit: %r" % (activated,))
    menu_call(service, "Event", GLib.Variant("(isvu)", (1, "clicked", GLib.Variant("s", ""), 0)))
    deadline = time.monotonic() + 2.0
    while "activate" not in activated and time.monotonic() < deadline:
        time.sleep(0.05)
    if "activate" not in activated:
        fail("Open menu action did not call on_activate: %r" % (activated,))

    # Quick actions: Save Clip and Start/Stop Capture; capture label follows state.
    tray.set_capture_state("running", "Capturing")
    layout = menu_call(
        service, "GetLayout", GLib.Variant("(iias)", (0, -1, [])), "(u(ia{sv}av))"
    )
    labels = menu_labels(layout.unpack())
    if "Stop Capture" not in labels:
        fail("capture menu label did not switch to Stop Capture: %r" % (labels,))
    menu_call(service, "Event", GLib.Variant("(isvu)", (MENU_ITEM_SAVE, "clicked", GLib.Variant("s", ""), 0)))
    deadline = time.monotonic() + 2.0
    while "save" not in activated and time.monotonic() < deadline:
        time.sleep(0.05)
    if "save" not in activated:
        fail("Save Clip menu action did not call on_save: %r" % (activated,))
    menu_call(service, "Event", GLib.Variant("(isvu)", (MENU_ITEM_CAPTURE, "clicked", GLib.Variant("s", ""), 0)))
    deadline = time.monotonic() + 2.0
    while "capture" not in activated and time.monotonic() < deadline:
        time.sleep(0.05)
    if "capture" not in activated:
        fail("Capture menu action did not call on_toggle_capture: %r" % (activated,))
    menu_call(service, "Event", GLib.Variant("(isvu)", (MENU_ITEM_SAVE_30, "clicked", GLib.Variant("s", ""), 0)))
    menu_call(service, "Event", GLib.Variant("(isvu)", (MENU_ITEM_SAVE_60, "clicked", GLib.Variant("s", ""), 0)))
    menu_call(service, "Event", GLib.Variant("(isvu)", (MENU_ITEM_OPEN_FOLDER, "clicked", GLib.Variant("s", ""), 0)))
    deadline = time.monotonic() + 2.0
    while time.monotonic() < deadline:
        if all(x in activated for x in ("save:30", "save:60", "open-folder")):
            break
        time.sleep(0.05)
    if "save:30" not in activated or "save:60" not in activated:
        fail("save-duration actions did not call on_save_seconds: %r" % (activated,))
    if "open-folder" not in activated:
        fail("Open clips folder action did not call on_open_folder: %r" % (activated,))
    tray.set_last_clip("Replay_2026-12-28.mp4")
    deadline = time.monotonic() + 2.0
    tooltip = ""
    while time.monotonic() < deadline:
        tooltip = str(get_prop(service, "ToolTip"))
        if "Replay_2026-12-28.mp4" in tooltip:
            break
        time.sleep(0.05)
    if "Replay_2026-12-28.mp4" not in tooltip:
        fail("recent clip name missing from tray tooltip: %r" % tooltip)
finally:
    tray.stop()
    try:
        watcher_state["loop"].quit()
    except Exception:
        pass
    w.join(timeout=2.0)
    try:
        client.close_sync(None)
    except Exception:
        pass

if watcher_error:
    print("WATCHER_ERROR", watcher_error, flush=True)
    failed.append("watcher thread error")
if failed:
    print("TRAY_TEST_FAILED", failed, flush=True)
    sys.exit(1)
print("TRAY_TEST_OK", flush=True)
"""
        result = subprocess.run(
            ["dbus-run-session", "--", sys.executable, "-u", "-c", script],
            cwd=str(PROJECT),
            env={**os.environ, "CLIPPIZ_NO_TRAY": "0"},
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("TRAY_TEST_OK", result.stdout, details)
        self.assertIn("registered_service= org.kde.StatusNotifierItem-", result.stdout, details)


@unittest.skipUnless(shutil.which("dbus-run-session"), "dbus-run-session is required")
@unittest.skipUnless(shutil.which("gdbus"), "gdbus is required")
class TrayDaemonTests(unittest.TestCase):
    def setUp(self) -> None:
        self.root = make_test_root("tray_daemon_")
        install_fake_gsr(self.root)
        self.env = {
            **os.environ,
            "CLIPPIZ_ROOT": str(self.root),
            "XDG_CONFIG_HOME": str(self.root / "xdg-config"),
            "XDG_CACHE_HOME": str(self.root / "xdg-cache"),
            "CLIPPIZ_NO_TRAY": "0",
            "CLIPPIZ_NO_AUTOSTART": "1",
            "CLIPPIZ_NO_SOUND": "1",
            "FAKE_GSR_ARGS_LOG": str(self.root / "gsr-args.log"),
            "FAKE_GSR_REQUEST_LOG": str(self.root / "gsr-requests.log"),
        }

    def tearDown(self) -> None:
        try:
            subprocess.run(
                [str(PROJECT / "clippiz"), "stop-daemon"],
                cwd=str(PROJECT),
                env={**self.env, "CLIPPIZ_NO_TRAY": "1"},
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)

    def test_daemon_tray_icon_follows_capture_state(self) -> None:
        script = r"""
import json, os, subprocess, time
import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib
root = os.environ["CLIPPIZ_ROOT"]
repo = os.getcwd()
env = {**os.environ, "CLIPPIZ_NO_TRAY": "0"}

def cli(*args):
    return subprocess.run(
        [repo + "/clippiz", *args], cwd=repo, env=env,
        capture_output=True, text=True, timeout=30,
    )

def prop(name, prop_name):
    return subprocess.run(
        ["gdbus", "call", "--session", "--dest", name,
         "--object-path", "/StatusNotifierItem", "--method",
         "org.freedesktop.DBus.Properties.Get", "org.kde.StatusNotifierItem", prop_name],
        capture_output=True, text=True, timeout=10, check=False,
    )

try:
    start = cli("start-daemon", "--json")
    assert start.returncode == 0, start.stderr
    deadline = time.monotonic() + 10
    state = {}
    while time.monotonic() < deadline:
        res = cli("status", "--json")
        try:
            state = json.loads(res.stdout)
        except ValueError:
            state = {}
        if state.get("state") == "running":
            break
        time.sleep(0.2)
    assert state.get("state") == "running", state
    daemon_pid = int((open(root + "/run/daemon.pid").read()).strip())
    name = f"org.kde.StatusNotifierItem-{daemon_pid}-1"
    time.sleep(0.5)
    title = prop(name, "Title")
    assert title.returncode == 0, title.stderr
    assert "Recording" in title.stdout, title.stdout
    icon = prop(name, "IconPixmap")
    assert icon.returncode == 0 and len(icon.stdout) > 1000, icon.stdout

    stopped = cli("stop-capture")
    assert stopped.returncode == 0, stopped.stderr
    time.sleep(0.7)
    title = prop(name, "Title")
    assert "Stopped" in title.stdout, title.stdout

    resumed = cli("start-capture")
    assert resumed.returncode == 0, resumed.stderr
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        res = cli("status", "--json")
        try:
            state = json.loads(res.stdout)
        except ValueError:
            state = {}
        if state.get("state") == "running":
            break
        time.sleep(0.2)
    time.sleep(0.7)
    title = prop(name, "Title")
    assert "Recording" in title.stdout, title.stdout

    # Right-click menu quick actions must control the real daemon.
    conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)

    def menu_event(item_id):
        conn.call_sync(
            name, "/MenuBar", "com.canonical.dbusmenu", "Event",
            GLib.Variant("(isvu)", (item_id, "clicked", GLib.Variant("s", ""), 0)),
            GLib.VariantType.new("()"), Gio.DBusCallFlags.NONE, 3000, None,
        )

    def menu_text():
        raw = conn.call_sync(
            name, "/MenuBar", "com.canonical.dbusmenu", "GetLayout",
            GLib.Variant("(iias)", (0, -1, [])),
            GLib.VariantType.new("(u(ia{sv}av))"),
            Gio.DBusCallFlags.NONE, 3000, None,
        )
        def unwrap(value):
            return value.unpack() if hasattr(value, "unpack") else value
        def collect(raw_node):
            node = unwrap(raw_node)
            if isinstance(node, tuple) and len(node) == 2 and isinstance(node[1], tuple):
                node = node[1]
            _id, props, children = node
            out = []
            if isinstance(props, dict) and "label" in props:
                label = unwrap(props["label"])
                out.append(label if isinstance(label, str) else str(label))
            for child in children:
                out.extend(collect(child))
            return out
        return " ".join(collect(raw))

    def wait_state(wanted, timeout=10.0):
        deadline = time.monotonic() + timeout
        current = {}
        while time.monotonic() < deadline:
            res = cli("status", "--json")
            try:
                current = json.loads(res.stdout)
            except ValueError:
                current = {}
            if current.get("state") == wanted:
                return current
            time.sleep(0.15)
        raise AssertionError("daemon did not reach %s: %r" % (wanted, current))

    def wait_label(label, timeout=8.0):
        deadline = time.monotonic() + timeout
        text = ""
        while time.monotonic() < deadline:
            text = menu_text()
            if label in text:
                return text
            time.sleep(0.15)
        raise AssertionError("menu label %r missing: %s" % (label, text))

    def wait_save_idle(timeout=8.0):
        deadline = time.monotonic() + timeout
        current = {}
        while time.monotonic() < deadline:
            res = cli("status", "--json")
            try:
                current = json.loads(res.stdout)
            except ValueError:
                current = {}
            if current.get("state") == "running" and not current.get("save_in_progress"):
                return current
            time.sleep(0.1)
        raise AssertionError("tray save did not finish: %r" % (current,))

    labels = wait_label("Stop Capture")
    assert "Save Clip" in labels, labels
    menu_event(5)  # Stop Capture
    wait_state("stopped")
    wait_label("Start Capture")
    menu_event(5)  # Start Capture
    wait_state("running")
    wait_label("Stop Capture")
    menu_event(4)  # Save Clip
    clips_dir = os.path.join(root, "clips")
    deadline = time.monotonic() + 8.0
    while time.monotonic() < deadline and not os.listdir(clips_dir):
        time.sleep(0.1)
    assert os.listdir(clips_dir), "tray Save Clip did not create a clip"
    wait_save_idle()
    menu_event(9)  # Save last 30 seconds
    req_log = os.path.join(root, "gsr-requests.log")
    deadline = time.monotonic() + 8.0
    found_30 = False
    while time.monotonic() < deadline:
        try:
            lines = open(req_log, encoding="utf-8").read().splitlines()
        except OSError:
            lines = []
        for line in lines:
            try:
                req = json.loads(line)
            except ValueError:
                continue
            if req.get("name") == "save-replay" and (req.get("data") or {}).get("seconds") == 30:
                found_30 = True
                break
        if found_30:
            break
        time.sleep(0.1)
    assert found_30, "tray Save last 30 seconds did not send seconds=30"
    wait_save_idle()
    labels = menu_text()
    assert "Replay_" in (prop(name, "ToolTip").stdout or ""), prop(name, "ToolTip").stdout

    # Right-click menu "Quit Clippiz" must shut the daemon down.
    menu_event(3)
    sock = os.path.join(root, "run", "daemon.sock")
    deadline = time.monotonic() + 10.0
    while os.path.exists(sock) and time.monotonic() < deadline:
        time.sleep(0.1)
    assert not os.path.exists(sock), "daemon did not stop after tray Quit"
    print("TRAY_DAEMON_OK", flush=True)
finally:
    try:
        cli("stop-daemon")
    except Exception:
        pass
"""
        result = subprocess.run(
            ["dbus-run-session", "--", sys.executable, "-u", "-c", script],
            cwd=str(PROJECT),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("TRAY_DAEMON_OK", result.stdout, details)

    @unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run is required")
    def test_tray_quit_closes_gallery_and_daemon(self) -> None:
        script = r"""
import json, os, subprocess, sys, time
import gi
gi.require_version("Gio", "2.0")
from gi.repository import Gio, GLib
root = os.environ["CLIPPIZ_ROOT"]
repo = os.getcwd()
env = {
    **os.environ,
    "CLIPPIZ_NO_TRAY": "0",
    "CLIPPIZ_NO_AUTOSTART": "1",
    "CLIPPIZ_NO_SOUND": "1",
    "CLIPPIZ_NON_UNIQUE": "1",
    "GDK_BACKEND": "x11",
    "GSK_RENDERER": "cairo",
    "GSETTINGS_BACKEND": "memory",
}
def cli(*args):
    return subprocess.run(
        [repo + "/clippiz", *args], cwd=repo, env=env,
        capture_output=True, text=True, timeout=30,
    )
gui = None
try:
    start = cli("start-daemon", "--json")
    assert start.returncode == 0, start.stderr
    deadline = time.monotonic() + 10
    state = {}
    while time.monotonic() < deadline:
        res = cli("status", "--json")
        try:
            state = json.loads(res.stdout)
        except ValueError:
            state = {}
        if state.get("state") == "running":
            break
        time.sleep(0.2)
    assert state.get("state") == "running", state
    gui = subprocess.Popen(
        [repo + "/clippiz", "gui"], cwd=repo, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    time.sleep(2.0)
    assert gui.poll() is None, "gallery exited before tray Quit"
    daemon_pid = int((open(root + "/run/daemon.pid").read()).strip())
    name = f"org.kde.StatusNotifierItem-{daemon_pid}-1"
    conn = Gio.bus_get_sync(Gio.BusType.SESSION, None)
    conn.call_sync(
        name, "/MenuBar", "com.canonical.dbusmenu", "Event",
        GLib.Variant("(isvu)", (3, "clicked", GLib.Variant("s", ""), 0)),
        GLib.VariantType.new("()"), Gio.DBusCallFlags.NONE, 3000, None,
    )
    deadline = time.monotonic() + 10.0
    while time.monotonic() < deadline:
        if gui.poll() is not None and not os.path.exists(root + "/run/daemon.sock"):
            break
        time.sleep(0.1)
    assert gui.poll() is not None, "gallery did not exit on tray Quit"
    assert not os.path.exists(root + "/run/daemon.sock"), "daemon did not stop"
    print("TRAY_QUIT_GUI_OK", flush=True)
finally:
    if gui is not None and gui.poll() is None:
        gui.terminate()
    try:
        cli("stop-daemon")
    except Exception:
        pass
"""
        result = subprocess.run(
            ["dbus-run-session", "--", "xvfb-run", "-a", sys.executable, "-u", "-c", script],
            cwd=str(PROJECT),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=50,
            check=False,
        )
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("TRAY_QUIT_GUI_OK", result.stdout, details)


if __name__ == "__main__":
    unittest.main()
