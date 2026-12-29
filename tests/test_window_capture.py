"""Tests for Specific App/Game (niri Dynamic Cast Target) capture."""

from __future__ import annotations

import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

PROJECT = Path(__file__).resolve().parent.parent
if str(PROJECT / "src") not in sys.path:
    sys.path.insert(0, str(PROJECT / "src"))
TESTS_TMP = PROJECT / "tests" / "tmp"
TESTS_DIR = Path(__file__).resolve().parent
if str(TESTS_DIR) not in sys.path:
    sys.path.insert(0, str(TESTS_DIR))

from clippiz import config, window_capture  # noqa: E402
from fake_engine import install_fake_gsr  # noqa: E402

FAKE_NIRI = r'''#!{python}
import json, os, sys
from pathlib import Path
root = Path(os.environ["FAKE_NIRI_ROOT"])
args = sys.argv[1:]

def read(name, default):
    try:
        return json.loads((root / name).read_text(encoding="utf-8"))
    except Exception:
        return default

def write(name, value):
    (root / name).write_text(json.dumps(value), encoding="utf-8")

if args == ["msg", "--json", "windows"]:
    print(json.dumps(read("niri_windows.json", [])))
    sys.exit(0)
if args == ["msg", "--json", "casts"]:
    print(json.dumps(read("niri_casts.json", [])))
    sys.exit(0)
if len(args) >= 5 and args[:3] == ["msg", "action", "set-dynamic-cast-window"]:
    try:
        wid = int(args[args.index("--id") + 1])
    except Exception:
        print("missing --id", file=sys.stderr)
        sys.exit(2)
    casts = read("niri_casts.json", [])
    changed = False
    for cast in casts:
        if cast.get("is_dynamic_target"):
            cast["target"] = {"Window": {"id": wid}}
            cast["is_active"] = True
            changed = True
    if not changed:
        print("no dynamic cast target", file=sys.stderr)
        sys.exit(1)
    write("niri_casts.json", casts)
    with open(root / "niri_actions.log", "a", encoding="utf-8") as fh:
        fh.write(f"set-dynamic-cast-window {wid}\n")
    print(f"set dynamic cast window: {wid}")
    sys.exit(0)
print("unsupported fake niri args: " + " ".join(args), file=sys.stderr)
sys.exit(1)
'''


def write_windows(root: Path, windows: list[dict]) -> None:
    (root / "niri_windows.json").write_text(json.dumps(windows), encoding="utf-8")


def write_casts(root: Path, casts: list[dict]) -> None:
    (root / "niri_casts.json").write_text(json.dumps(casts), encoding="utf-8")


class WindowTestBase(unittest.TestCase):
    def setUp(self) -> None:
        TESTS_TMP.mkdir(parents=True, exist_ok=True)
        self.root = Path(
            tempfile.mkdtemp(prefix="window_capture_", dir=TESTS_TMP)
        )
        self.stub = self.root / "stub-bin"
        self.stub.mkdir()
        os.symlink(sys.executable, self.stub / "python3")
        niri = self.stub / "niri"
        niri.write_text(
            FAKE_NIRI.replace("{python}", sys.executable), encoding="utf-8"
        )
        niri.chmod(0o755)
        write_windows(self.root, [])
        write_casts(self.root, [])
        self.env = {
            **os.environ,
            "CLIPPIZ_ROOT": str(self.root),
            "CLIPPIZ_NO_AUTOSTART": "1",
            "CLIPPIZ_NO_TRAY": "1",
            "CLIPPIZ_NO_SOUND": "1",
            "XDG_CONFIG_HOME": str(self.root / "xdg-config"),
            "XDG_CURRENT_DESKTOP": "niri",
            "XDG_SESSION_TYPE": "wayland",
            "XDG_CACHE_HOME": str(self.root / "xdg-cache"),
            "PATH": str(self.stub),
            "FAKE_NIRI_ROOT": str(self.root),
            "FAKE_GSR_ARGS_LOG": str(self.root / "gsr-args.log"),
            "FAKE_GSR_REQUEST_LOG": str(self.root / "gsr-requests.log"),
        }

    def tearDown(self) -> None:
        try:
            subprocess.run(
                [str(PROJECT / "clippiz"), "stop-daemon"],
                cwd=str(PROJECT),
                env=self.env,
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except Exception:
            pass
        shutil.rmtree(self.root, ignore_errors=True)

    def write_config(self, **extra) -> None:
        cfg = dict(config.DEFAULTS)
        cfg.update(extra)
        (self.root / "config").mkdir(parents=True, exist_ok=True)
        (self.root / "config" / "config.json").write_text(
            json.dumps(cfg, indent=2), encoding="utf-8"
        )

    def run_cli(self, *args: str, timeout: float = 30.0):
        return subprocess.run(
            [str(PROJECT / "clippiz"), *args],
            cwd=str(PROJECT),
            env=self.env,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )

    def status_json(self) -> dict:
        res = self.run_cli("status", "--json", timeout=10.0)
        try:
            return json.loads(res.stdout)
        except ValueError:
            return {"_raw": res.stdout, "_stderr": res.stderr}

    def wait_state(self, wanted: tuple[str, ...], timeout: float = 10.0) -> dict:
        deadline = time.monotonic() + timeout
        last: dict = {}
        while time.monotonic() < deadline:
            last = self.status_json()
            if last.get("state") in wanted:
                return last
            time.sleep(0.15)
        self.fail(f"daemon did not reach {wanted}; last={last}")


class WindowCaptureUnitTests(WindowTestBase):
    def test_list_resolve_and_dynamic_cast_binding(self) -> None:
        windows = [
            {
                "id": 44,
                "app_id": "zen",
                "title": "Browser",
                "pid": 222,
                "is_focused": False,
            },
            {
                "id": 42,
                "app_id": "game",
                "title": "My Game",
                "pid": 111,
                "is_focused": True,
            },
        ]
        write_windows(self.root, windows)
        env = {"PATH": str(self.stub), "FAKE_NIRI_ROOT": str(self.root)}
        with mock.patch.dict(os.environ, env):
            listed = window_capture.list_windows()
            self.assertEqual([w.id for w in listed], [42, 44])
            self.assertEqual(window_capture.window_label(listed[0]), "game — My Game")
            self.assertEqual(
                window_capture.resolve_window(42).app_id, "game"
            )
            self.assertEqual(
                window_capture.resolve_window(0, "zen", "Browser").id, 44
            )
            self.assertEqual(
                window_capture.resolve_window(999, "game", "").id, 42
            )
            self.assertIsNone(window_capture.resolve_window(999, "missing", ""))

            # Static monitor selection must be rejected (no silent fallback).
            write_casts(
                self.root,
                [
                    {
                        "is_dynamic_target": False,
                        "target": {"Output": {"name": "HDMI-A-1"}},
                        "is_active": True,
                    }
                ],
            )
            ok, err = window_capture.bind_dynamic_cast_window(42)
            self.assertFalse(ok)
            self.assertIn("Dynamic Cast Target", err)
            self.assertFalse((self.root / "niri_actions.log").exists())

            # Correct dynamic target gets switched and verified.
            write_casts(
                self.root,
                [
                    {
                        "is_dynamic_target": True,
                        "target": "Nothing",
                        "is_active": False,
                    }
                ],
            )
            ok, err = window_capture.bind_dynamic_cast_window(42)
            self.assertTrue(ok, err)
            actions = (self.root / "niri_actions.log").read_text(
                encoding="utf-8"
            )
            self.assertIn("set-dynamic-cast-window 42", actions)
            casts = window_capture.list_casts()
            self.assertEqual(
                window_capture.cast_target_window_id(casts[0]["target"]), 42
            )

            # Vanished window is rejected before switching.
            write_windows(self.root, [windows[0]])
            ok, err = window_capture.bind_dynamic_cast_window(42)
            self.assertFalse(ok)
            self.assertIn("no longer available", err)

        # Missing niri explains the limitation instead of crashing.
        empty_path = self.root / "empty-path"
        empty_path.mkdir()
        with mock.patch.dict(os.environ, {"PATH": str(empty_path)}):
            with self.assertRaises(window_capture.WindowCaptureError) as ctx:
                window_capture.list_windows()
            self.assertIn("niri", str(ctx.exception))


class WindowCaptureDaemonTests(WindowTestBase):
    def setUp(self) -> None:
        super().setUp()
        install_fake_gsr(self.root)

    def test_window_capture_binds_target_and_stops_when_window_closes(self) -> None:
        write_windows(
            self.root,
            [
                {
                    "id": 42,
                    "app_id": "game",
                    "title": "My Game",
                    "pid": 111,
                    "is_focused": True,
                }
            ],
        )
        write_casts(
            self.root,
            [{"is_dynamic_target": True, "target": "Nothing", "is_active": False}],
        )
        self.write_config(
            capture_mode="window",
            capture_window_id=42,
            capture_window_app_id="game",
            capture_window_title="My Game",
        )
        start = self.run_cli("start-daemon", "--json", timeout=20.0)
        self.assertEqual(start.returncode, 0, start.stderr)
        running = self.wait_state(("running",), timeout=10.0)
        self.assertEqual(running.get("capture_mode"), "window")
        self.assertEqual(running.get("capture_window_app_id"), "game")
        self.assertEqual(running.get("capture_window_title"), "My Game")
        self.assertEqual(running.get("capture_window_id"), 42)
        actions = (self.root / "niri_actions.log").read_text(encoding="utf-8")
        self.assertIn("set-dynamic-cast-window 42", actions)
        launches = (self.root / "gsr-args.log").read_text(
            encoding="utf-8"
        ).splitlines()
        self.assertEqual(len(launches), 1)
        args = json.loads(launches[0])
        self.assertIn("-w", args)
        self.assertEqual(args[args.index("-w") + 1], "portal")
        self.assertIn(
            str(self.root / "config" / "portal_token_window"), args
        )
        self.assertIn("-restore-portal-session", args)

        # Window closes: capture must stop with a clear error, no fallback.
        write_windows(self.root, [])
        stopped = self.wait_state(("error",), timeout=6.0)
        self.assertEqual(stopped.get("message"), "Window capture stopped")
        self.assertIn("no longer available", stopped.get("last_error", ""))
        self.assertIsNone(stopped.get("gsr_pid"))
        time.sleep(0.8)
        launches_after = (self.root / "gsr-args.log").read_text(
            encoding="utf-8"
        ).splitlines()
        self.assertEqual(len(launches_after), 1, "must not fall back/restart")
        self.assertIn("portal", json.loads(launches_after[0]))

    def test_window_capture_rejects_non_dynamic_picker_selection(self) -> None:
        write_windows(
            self.root,
            [{"id": 42, "app_id": "game", "title": "My Game", "pid": 111}],
        )
        write_casts(
            self.root,
            [
                {
                    "is_dynamic_target": False,
                    "target": {"Output": {"name": "HDMI-A-1"}},
                    "is_active": True,
                }
            ],
        )
        self.write_config(
            capture_mode="window",
            capture_window_id=42,
            capture_window_app_id="game",
            capture_window_title="My Game",
        )
        start = self.run_cli("start-daemon", "--json", timeout=20.0)
        self.assertEqual(start.returncode, 0, start.stderr)
        failed = self.wait_state(("error",), timeout=10.0)
        self.assertEqual(failed.get("message"), "Window capture stopped")
        self.assertIn("Dynamic Cast Target", failed.get("last_error", ""))
        self.assertIsNone(failed.get("gsr_pid"))
        self.assertFalse((self.root / "niri_actions.log").exists())
        # Capture started only through the portal; no Full Screen fallback run.
        launches = (self.root / "gsr-args.log").read_text(
            encoding="utf-8"
        ).splitlines()
        self.assertEqual(len(launches), 1)
        self.assertIn("portal", json.loads(launches[0]))

    def test_window_capture_missing_window_does_not_spawn_recorder(self) -> None:
        write_windows(self.root, [])
        self.write_config(
            capture_mode="window",
            capture_window_id=42,
            capture_window_app_id="game",
            capture_window_title="My Game",
        )
        start = self.run_cli("start-daemon", "--json", timeout=20.0)
        self.assertEqual(start.returncode, 0, start.stderr)
        failed = self.wait_state(("error",), timeout=8.0)
        self.assertEqual(failed.get("message"), "Selected window unavailable")
        self.assertIn("no longer available", failed.get("last_error", ""))
        self.assertIsNone(failed.get("gsr_pid"))
        self.assertFalse(
            (self.root / "gsr-args.log").exists(),
            "recorder must not be spawned for a missing window",
        )
        self.assertFalse((self.root / "niri_actions.log").exists())


class AppIntelligenceDaemonTests(WindowTestBase):
    def setUp(self) -> None:
        super().setUp()
        install_fake_gsr(self.root)

    def _launches(self) -> list[list[str]]:
        log = self.root / "gsr-args.log"
        if not log.exists():
            return []
        return [
            json.loads(line)
            for line in log.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def test_profiles_auto_categorize_naming_and_focus_switch(self) -> None:
        game = {
            "id": 42,
            "app_id": "Minecraft",
            "title": "Minecraft 1.21",
            "pid": 111,
            "is_focused": True,
        }
        notes = {
            "id": 43,
            "app_id": "notes",
            "title": "Notes",
            "pid": 112,
            "is_focused": False,
        }
        write_windows(self.root, [game, notes])
        self.write_config(
            auto_categorize=True,
            clip_name_template="{profile} {app} {date} {time}",
            app_profiles_enabled=True,
            app_profiles=[
                {
                    "name": "Minecraft",
                    "match_app_id": "minecraft*",
                    "category": "Blocks",
                    "fps": 30,
                    "buffer_seconds": 20,
                    "bitrate_kbps": 5000,
                    "encoder": "cpu",
                    "codec": "h264",
                    "audio_output": False,
                    "audio_mic": False,
                }
            ],
        )
        start = self.run_cli("start-daemon", "--json", timeout=20.0)
        self.assertEqual(start.returncode, 0, start.stderr)
        running = self.wait_state(("running",), timeout=10.0)
        first_pid = running.get("gsr_pid")
        self.assertTrue(first_pid)
        self.assertEqual(running.get("active_profile"), "Minecraft")
        self.assertEqual(running.get("fps"), 30)
        self.assertEqual(running.get("buffer_seconds"), 20)
        self.assertEqual(running.get("encoder"), "cpu")
        self.assertEqual(running.get("codec"), "h264")

        launches = self._launches()
        self.assertEqual(len(launches), 1)
        first_joined = " ".join(launches[0])
        self.assertIn("-f 30", first_joined)
        self.assertIn("-r 20", first_joined)
        self.assertIn("-bm cbr -q 5000", first_joined)
        self.assertIn("-encoder cpu -k h264", first_joined)
        self.assertNotIn(" -a ", first_joined)
        self.assertNotIn("-ac aac", first_joined)

        saved = self.run_cli("save", "--quiet", timeout=40.0)
        self.assertEqual(saved.returncode, 0, saved.stderr)
        blocks = sorted((self.root / "clips" / "Blocks").glob("*.mp4"))
        self.assertEqual(len(blocks), 1, blocks)
        today = time.strftime("%Y-%m-%d")
        self.assertTrue(
            blocks[0].name.startswith("Minecraft Minecraft " + today + " "),
            blocks[0].name,
        )
        status = self.status_json()
        self.assertEqual(status.get("last_clip", {}).get("path"), str(blocks[0]))
        self.assertEqual(status.get("last_clip", {}).get("app_id"), "Minecraft")
        self.assertEqual(status.get("last_clip", {}).get("profile"), "Minecraft")

        # A transient niri failure must not switch to the default profile or
        # restart capture (only a successful query with no match does that).
        niri_path = self.stub / "niri"
        niri_text = niri_path.read_text(encoding="utf-8")
        niri_path.unlink()
        try:
            time.sleep(2.2)
            still = self.status_json()
            self.assertEqual(still.get("active_profile"), "Minecraft")
            self.assertEqual(still.get("gsr_pid"), first_pid)
            self.assertEqual(len(self._launches()), 1)
        finally:
            niri_path.write_text(niri_text, encoding="utf-8")
            niri_path.chmod(0o755)

        # Focus a non-matching app: capture restarts with global settings.
        notes["is_focused"] = True
        game["is_focused"] = False
        write_windows(self.root, [game, notes])
        deadline = time.monotonic() + 12.0
        switched: dict = {}
        launches = self._launches()
        while time.monotonic() < deadline:
            switched = self.status_json()
            launches = self._launches()
            if (
                switched.get("state") == "running"
                and switched.get("active_profile") is None
                and switched.get("gsr_pid") not in (None, first_pid)
                and len(launches) >= 2
            ):
                break
            time.sleep(0.2)
        self.assertEqual(switched.get("state"), "running", switched)
        self.assertIsNone(switched.get("active_profile"))
        self.assertNotEqual(switched.get("gsr_pid"), first_pid)
        self.assertEqual(switched.get("fps"), 60)
        self.assertEqual(switched.get("buffer_seconds"), 60)
        self.assertEqual(switched.get("encoder"), "gpu")
        self.assertEqual(switched.get("codec"), "h264")
        second_joined = " ".join(launches[1])
        self.assertIn("-f 60", second_joined)
        self.assertIn("-r 60", second_joined)
        self.assertIn("-bm cbr -q 20000", second_joined)
        self.assertIn("-encoder gpu -k h264", second_joined)
        self.assertIn("-a default_output", second_joined)
        self.assertIn("-ac aac", second_joined)

        # Focus the game again: the profile is applied again.
        game["is_focused"] = True
        notes["is_focused"] = False
        write_windows(self.root, [game, notes])
        second_pid = switched.get("gsr_pid")
        deadline = time.monotonic() + 12.0
        switched_back: dict = {}
        while time.monotonic() < deadline:
            switched_back = self.status_json()
            launches = self._launches()
            if (
                switched_back.get("state") == "running"
                and switched_back.get("active_profile") == "Minecraft"
                and switched_back.get("gsr_pid") not in (None, second_pid)
                and len(launches) >= 3
            ):
                break
            time.sleep(0.2)
        self.assertEqual(switched_back.get("active_profile"), "Minecraft")
        self.assertGreaterEqual(len(launches), 3)
        self.assertIn("-r 20", " ".join(launches[2]))
        self.assertIn("-f 30", " ".join(launches[2]))


@unittest.skipUnless(shutil.which("xvfb-run"), "xvfb-run is required")
class WindowCaptureSettingsGuiTests(WindowTestBase):
    def test_settings_source_selector_refresh_select_unavailable_and_persist(self) -> None:
        write_windows(
            self.root,
            [
                {"id": 42, "app_id": "game", "title": "Game Window", "pid": 1},
                {"id": 43, "app_id": "notes", "title": "Notes", "pid": 2},
            ],
        )
        env = {
            **self.env,
            "CLIPPIZ_NON_UNIQUE": "1",
            "GDK_BACKEND": "x11",
            "GSK_RENDERER": "cairo",
            "GSETTINGS_BACKEND": "memory",
            # Keep fake niri/python first but make xvfb-run available.
            "PATH": str(self.stub) + os.pathsep + os.environ.get("PATH", ""),
        }
        script = r"""
import json, os, sys, traceback
from pathlib import Path
sys.path.insert(0, os.path.join(os.getcwd(), "src"))
import gi
gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib
from clippiz import config, settings

root = Path(os.environ["CLIPPIZ_ROOT"])
Adw.init()
failed = []
state = {}

def fail(msg):
    failed.append(msg)
    print("FAIL:", msg, flush=True)

def write_windows(windows):
    (root / "niri_windows.json").write_text(json.dumps(windows), encoding="utf-8")

def labels(row):
    model = row.get_model()
    return [model.get_string(i) for i in range(model.get_n_items())]

def boot():
    try:
        sw = settings.SettingsWindow()
        sw.present()
        state["sw"] = sw
        GLib.timeout_add(400, check_initial)
    except Exception:
        traceback.print_exc()
        fail("exception in boot")
        done()
    return False

def check_initial():
    try:
        sw = state["sw"]
        if int(sw._mode_row.get_selected()) != 0:
            fail("default recording source should be Full Screen")
        if sw._window_row.get_visible():
            fail("window rows should be hidden in Full Screen mode")
        sw._mode_row.set_selected(1)  # Specific App / Game
        if not sw._window_row.get_visible():
            fail("window row should be visible in Specific App/Game mode")
        if sw._source_row.get_sensitive():
            fail("Full Screen source should be disabled in window mode")
        row_labels = labels(sw._window_row)
        if not any("game — Game Window" in l for l in row_labels):
            fail("window list missing running app: %r" % row_labels)
        idx = next(i for i, l in enumerate(row_labels) if "game — Game Window" in l)
        sw._window_row.set_selected(idx)
        cfg = sw._collect()
        if cfg.get("capture_mode") != "window" or cfg.get("capture_window_id") != 42:
            fail("collect window mode failed: %r" % cfg.get("capture_window_id"))
        if cfg.get("capture_window_app_id") != "game" or cfg.get("capture_window_title") != "Game Window":
            fail("window metadata not collected")
        if cfg.get("capture_source") != "auto":
            fail("full screen source should stay preserved")

        # Refresh picks up a newly opened app while keeping the choice.
        write_windows([
            {"id": 42, "app_id": "game", "title": "Game Window", "pid": 1},
            {"id": 43, "app_id": "notes", "title": "Notes", "pid": 2},
            {"id": 44, "app_id": "newapp", "title": "New App", "pid": 3},
        ])
        sw._refresh_windows(preserve=True)
        if not any("newapp — New App" in l for l in labels(sw._window_row)):
            fail("refresh did not show newly opened window")
        if sw._collect().get("capture_window_id") != 42:
            fail("refresh lost selected window")

        # Selected app closes: clear warning, and Apply must reject it.
        write_windows([
            {"id": 44, "app_id": "newapp", "title": "New App", "pid": 3},
        ])
        sw._refresh_windows(preserve=True)
        if sw._selected_window_id != 0:
            fail("selected window should clear after closing")
        status = sw._window_status_label.get_label()
        if "no longer running" not in status:
            fail("unavailable window warning missing: %r" % status)
        try:
            sw._collect()
            fail("collect should reject a closed window")
        except ValueError:
            pass

        # Choose the new running window and persist; loading Settings restores it.
        row_labels = labels(sw._window_row)
        idx = next(i for i, l in enumerate(row_labels) if "newapp — New App" in l)
        sw._window_row.set_selected(idx)
        cfg = sw._collect()
        if cfg.get("capture_window_id") != 44 or cfg.get("capture_mode") != "window":
            fail("new selection not collected")
        config.save_config(cfg)
        sw.close()
        sw2 = settings.SettingsWindow()
        sw2.present()
        state["sw2"] = sw2
        if int(sw2._mode_row.get_selected()) != 1:
            fail("settings did not restore Specific App/Game mode")
        if sw2._selected_window_id != 44:
            fail("settings did not restore selected window: %r" % sw2._selected_window_id)
        # Switch back to Full Screen; window rows hide again.
        sw2._mode_row.set_selected(0)
        if sw2._window_row.get_visible():
            fail("window rows should hide when switching back to Full Screen")
        sw2.close()
        if not failed:
            print("WINDOW_SETTINGS_OK", flush=True)
    except Exception:
        traceback.print_exc()
        fail("exception")
    finally:
        done()

def done():
    loop.quit()
    return False

loop = GLib.MainLoop()
GLib.timeout_add(100, boot)
loop.run()
sys.exit(1 if failed else 0)
"""
        result = subprocess.run(
            ["xvfb-run", "-a", sys.executable, "-u", "-c", script],
            cwd=str(PROJECT),
            env=env,
            capture_output=True,
            text=True,
            timeout=45,
            check=False,
        )
        details = f"rc={result.returncode}\nSTDOUT:\n{result.stdout}\nSTDERR:\n{result.stderr}"
        self.assertEqual(result.returncode, 0, details)
        self.assertIn("WINDOW_SETTINGS_OK", result.stdout, details)
        saved = json.loads(
            (self.root / "config" / "config.json").read_text(encoding="utf-8")
        )
        self.assertEqual(saved.get("capture_mode"), "window")
        self.assertEqual(saved.get("capture_window_id"), 44)
        self.assertEqual(saved.get("capture_window_app_id"), "newapp")


if __name__ == "__main__":
    unittest.main()
