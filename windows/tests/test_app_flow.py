from __future__ import annotations

import gc
import io
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from PySide6.QtCore import QObject

from clippiz_win import app, config, instance, obs, paths
from clippiz_win.ui import main_window as main_window_module
from clippiz_win.ui import theme as theme_module


class _FakeSignal:
    def __init__(self) -> None:
        self.callbacks: list = []

    def connect(self, callback) -> None:
        self.callbacks.append(callback)

    def emit(self) -> None:
        for callback in list(self.callbacks):
            callback()


class _FakeApp:
    def __init__(self, argv) -> None:
        self.argv = argv
        self.aboutToQuit = _FakeSignal()
        self.names: list[tuple[str, str]] = []
        self.window_icon = None
        self.exec_arguments: int | None = None

    def setApplicationName(self, name: str) -> None:
        self.names.append(("app", name))

    def setApplicationDisplayName(self, name: str) -> None:
        self.names.append(("display", name))

    def setOrganizationName(self, name: str) -> None:
        self.names.append(("org", name))

    def setQuitOnLastWindowClosed(self, value: bool) -> None:
        self.window_closed_quit = value

    def setWindowIcon(self, icon) -> None:
        self.window_icon = icon

    def exec(self) -> int:
        self.exec_arguments = 1
        return 0


class _FakeWindow:
    instances: list["_FakeWindow"] = []
    tray_available = False
    fail_init: Exception | None = None

    def __init__(self, *, start_timers: bool = True) -> None:
        if self.fail_init is not None:
            raise self.fail_init
        self.start_timers = start_timers
        self.shown = False
        self.torn_down = False
        self.deleted = False
        self.controller = SimpleNamespace(
            disconnect=mock.Mock(), configure=mock.Mock(), status=lambda: {}
        )
        self.requests: list[dict] = []
        _FakeWindow.instances.append(self)

    def show(self) -> None:
        self.shown = True

    def _teardown_hotkey(self) -> None:
        self.torn_down = True

    def deleteLater(self) -> None:
        self.deleted = True

    def handle_instance_request(self, message: dict) -> dict:
        self.requests.append(dict(message))
        if message.get("cmd") == "status":
            return {
                "ok": True,
                "state": "running",
                "message": "recording",
            }
        return {"ok": True, "handled": message.get("cmd")}


class _QObjectWindow(QObject):
    def __init__(self) -> None:
        super().__init__()
        self.requests: list[dict] = []

    def handle_instance_request(self, message: dict) -> dict:
        self.requests.append(dict(message))
        if message.get("cmd") == "explode":
            raise RuntimeError("handler exploded")
        return {"ok": True, "state": "running", "message": "recording"}


class _FakeController:
    def __init__(self, cfg=None, *, error=None, path="C:/Videos/Clippiz/Clip.mp4") -> None:
        self.cfg = cfg
        self.error = error
        self.path = path
        self.disconnected = False
        self.save_calls: list[tuple] = []

    def save(self, cfg, seconds=None):
        self.save_calls.append((cfg, seconds))
        if self.error is not None:
            raise self.error
        return self.path

    def disconnect(self) -> None:
        self.disconnected = True


class AppMainFlowTests(unittest.TestCase):
    def setUp(self) -> None:
        _FakeWindow.instances.clear()
        _FakeWindow.fail_init = None
        _FakeWindow.tray_available = False

    def _run_main(self, argv, *, request_side_effect=None, server_result=None):
        fake_app = _FakeApp(["clippiz", *argv])
        calls: list[str] = []

        def fake_request(message, *, timeout=5.0, data_dir=None):
            calls.append("request")
            if isinstance(request_side_effect, list):
                effect = request_side_effect.pop(0)
            else:
                effect = request_side_effect
            if isinstance(effect, Exception):
                raise effect
            if callable(effect):
                return effect(message, timeout=timeout, data_dir=data_dir)
            return effect

        server_result = server_result or (SimpleNamespace(stop=mock.Mock()), None, "")
        with (
            mock.patch.object(instance, "request_existing", side_effect=fake_request),
            mock.patch.object(app, "_start_instance_server", return_value=server_result),
            mock.patch.object(main_window_module, "MainWindow", _FakeWindow),
            mock.patch.object(theme_module, "apply_theme"),
            mock.patch.object(theme_module, "app_icon", return_value=None),
            mock.patch.object(app.diagnostics, "install_excepthook"),
            mock.patch(
                "PySide6.QtWidgets.QApplication",
                side_effect=lambda argv: fake_app,
            ),
            mock.patch("PySide6.QtWidgets.QMessageBox.critical"),
        ):
            code = app.main(argv)
        return code, fake_app, calls

    def test_main_normal_and_minimized_launch_behavior(self) -> None:
        code, fake_app, calls = self._run_main([], request_side_effect=instance.InstanceUnavailable("off"))
        self.assertEqual(code, 0)
        self.assertEqual(calls, ["request"])
        window = _FakeWindow.instances[-1]
        self.assertTrue(window.shown)
        self.assertEqual(fake_app.exec_arguments, 1)
        self.assertEqual(fake_app.window_closed_quit, False)
        self.assertIn(("display", "Clippiz"), fake_app.names)
        # aboutToQuit connections include server.stop, hotkey teardown, disconnect.
        for callback in fake_app.aboutToQuit.callbacks:
            callback()
        self.assertTrue(window.torn_down)
        window.controller.disconnect.assert_called_once()

        _FakeWindow.tray_available = True
        code, _fake_app, _ = self._run_main(
            ["--minimized"], request_side_effect=instance.InstanceUnavailable("off")
        )
        self.assertEqual(code, 0)
        self.assertFalse(_FakeWindow.instances[-1].shown)

        _FakeWindow.tray_available = False
        code, _fake_app, _ = self._run_main(
            ["gui", "--minimized"],
            request_side_effect=instance.InstanceUnavailable("off"),
        )
        self.assertEqual(code, 0)
        self.assertTrue(_FakeWindow.instances[-1].shown)

    def test_main_forwards_running_instance_and_handles_server_race(self) -> None:
        code, fake_app, calls = self._run_main(
            ["show"], request_side_effect={"ok": True, "message": "Focused"}
        )
        self.assertEqual(code, 0)
        self.assertEqual(_FakeWindow.instances, [])
        self.assertIsNone(fake_app.exec_arguments)

        # Listener unavailable: first probe fails, then startup retry succeeds.
        server = SimpleNamespace(stop=mock.Mock())
        code, fake_app, calls = self._run_main(
            [],
            request_side_effect=[
                instance.InstanceUnavailable("off"),
                instance.InstanceUnavailable("starting"),
                {"ok": True},
            ],
            server_result=(None, None, "unavailable"),
        )
        self.assertEqual(code, 0)
        self.assertIsNone(fake_app.exec_arguments)
        window = _FakeWindow.instances[-1]
        self.assertTrue(window.torn_down)
        self.assertTrue(window.deleted)
        window.controller.disconnect.assert_called_once()

        # Startup failure is logged and exits 1 (minimized avoids modal UI).
        _FakeWindow.fail_init = RuntimeError("boom")
        out = io.StringIO()
        err = io.StringIO()
        with mock.patch.object(
            app.diagnostics, "write_error_log", return_value=Path("C:/error.log")
        ) as log:
            with redirect_stdout(out), redirect_stderr(err):
                code, _fake_app, _calls = self._run_main(
                    ["--minimized"],
                    request_side_effect=instance.InstanceUnavailable("off"),
                )
        self.assertEqual(code, 1)
        log.assert_called_once()
        self.assertIn("failed to start", err.getvalue())

    def test_instance_server_bridge_dispatches_on_qt_thread(self) -> None:
        from PySide6.QtWidgets import QApplication

        qapp = QApplication.instance() or QApplication(["clippiz-bridge-test"])
        gc_was_enabled = gc.isenabled()
        # Python 3.12/PySide6 can fault if cyclic GC runs while a background
        # thread is inside a Path conversion and Qt processes events.
        if gc_was_enabled:
            gc.disable()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                data = Path(tmp) / "data"
                window = _QObjectWindow()
                with mock.patch.object(paths, "data_dir", return_value=data):
                    server, _bridge, error = app._start_instance_server(window)
                    self.assertEqual(error, "")
                    self.assertIsNotNone(server)
                    result: list[dict] = []

                    def send() -> None:
                        result.append(
                            instance.request_existing(
                                {"cmd": "status"}, timeout=2.0, data_dir=data
                            )
                        )

                    thread = threading.Thread(target=send, daemon=True)
                    thread.start()
                    deadline = time.time() + 3.0
                    while thread.is_alive() and time.time() < deadline:
                        qapp.processEvents()
                        time.sleep(0.01)
                    thread.join(1.0)
                    server.stop()
                self.assertEqual(
                    result,
                    [{"ok": True, "state": "running", "message": "recording"}],
                )
                self.assertEqual(window.requests, [{"cmd": "status"}])
        finally:
            if gc_was_enabled:
                gc.enable()

    def test_instance_server_bridge_busy_and_error_paths(self) -> None:
        from PySide6.QtWidgets import QApplication

        qapp = QApplication.instance() or QApplication(["clippiz-bridge-test2"])
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            window = _QObjectWindow()
            with mock.patch.object(paths, "data_dir", return_value=data):
                server, bridge, error = app._start_instance_server(window)
                self.assertEqual(error, "")
                box = {"event": threading.Event(), "response": None}
                # Simulate the bridge receiving a request directly.
                bridge._handle({"cmd": "ping"}, box)
                self.assertEqual(box["response"]["ok"], True)
                self.assertTrue(box["event"].is_set())
                # Handler exception is converted into an error response.
                box = {"event": threading.Event(), "response": None}
                bridge._handle({"cmd": "explode"}, box)
                self.assertEqual(box["response"]["ok"], False)
                self.assertIn("handler exploded", box["response"]["error"])
                self.assertTrue(box["event"].is_set())
                server.stop()

                # Busy timeout when the Qt event loop is not processing.
                with mock.patch.object(
                    instance, "bridge_wait_timeout", return_value=0.05
                ):
                    server2, _bridge2, error2 = app._start_instance_server(window)
                    self.assertEqual(error2, "")
                    response = instance.request_existing(
                        {"cmd": "status"}, timeout=2.0, data_dir=data
                    )
                    self.assertFalse(response["ok"])
                    self.assertIn("busy", response["error"])
                    server2.stop()

    def test_save_cli_direct_fallback_and_errors(self) -> None:
        cfg = config.normalize_config({})
        with mock.patch.object(
            instance,
            "request_existing",
            side_effect=instance.InstanceUnavailable("off"),
        ):
            # Direct builtin save fails gracefully with guidance.
            builtin = _FakeController(
                error=obs.ObsError("Capture is not running.")
            )
            with mock.patch.object(
                app.config, "load_config", return_value=cfg
            ), mock.patch.object(
                app, "create_controller", return_value=builtin
            ):
                out, err = io.StringIO(), io.StringIO()
                with redirect_stdout(out), redirect_stderr(err):
                    code = app._run_save_cli()
            self.assertEqual(code, 1)
            self.assertIn("not running", err.getvalue())
            self.assertTrue(builtin.disconnected)

            # Direct OBS save error is reported as OBS error.
            obs_controller = _FakeController(
                error=obs.ObsError("OBS unavailable")
            )
            with mock.patch.object(
                app.config,
                "load_config",
                return_value=config.normalize_config({"capture_engine": "obs"}),
            ), mock.patch.object(
                app, "create_controller", return_value=obs_controller
            ):
                err = io.StringIO()
                with redirect_stdout(io.StringIO()), redirect_stderr(err):
                    code = app._run_save_cli(30)
            self.assertEqual(code, 1)
            self.assertIn("OBS unavailable", err.getvalue())
            self.assertEqual(obs_controller.save_calls[-1][1], 30)

            saved = _FakeController(path="C:/Clips/saved.mp4")
            with mock.patch.object(
                app.config, "load_config", return_value=cfg
            ), mock.patch.object(
                app, "create_controller", return_value=saved
            ):
                out = io.StringIO()
                with redirect_stdout(out):
                    code = app._run_save_cli(quiet=False)
            self.assertEqual(code, 0)
            self.assertIn("Saved clip: C:/Clips/saved.mp4", out.getvalue())
            self.assertTrue(saved.disconnected)

        with mock.patch.object(
            instance,
            "request_existing",
            side_effect=instance.InstanceError("ipc boom"),
        ):
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(app._run_save_cli(), 1)
            self.assertIn("ipc boom", err.getvalue())
        with mock.patch.object(
            instance,
            "request_existing",
            return_value={"ok": False, "error": "busy"},
        ):
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(app._run_save_cli(), 1)
            self.assertIn("busy", err.getvalue())

    def test_control_cli_messages_and_errors(self) -> None:
        with mock.patch.object(
            instance,
            "request_existing",
            side_effect=instance.InstanceError("timeout"),
        ):
            err = io.StringIO()
            with redirect_stderr(err):
                self.assertEqual(app._run_control_cli("show"), 1)
            self.assertIn("timeout", err.getvalue())

        cases = [
            ("stop-capture", {"ok": True}, "Capture stopped."),
            ("show", {"ok": True}, "Focused the running Clippiz window."),
            ("quit", {"ok": True, "message": "Bye"}, "Bye"),
            ("reload", {"ok": True}, "Reloaded; nothing changed."),
            (
                "reload",
                {"ok": True, "changed": ["hotkey"], "warning": "check binds"},
                "Warning: check binds",
            ),
        ]
        for command, response, expected in cases:
            with self.subTest(command=command):
                with mock.patch.object(
                    instance, "request_existing", return_value=response
                ):
                    out, err = io.StringIO(), io.StringIO()
                    with redirect_stdout(out), redirect_stderr(err):
                        code = app._run_control_cli(command)
                self.assertEqual(code, 0)
                self.assertIn(expected, out.getvalue() + err.getvalue())

    def test_main_mutex_branches_and_cleanup_on_runtime_failure(self) -> None:
        # Mutex acquired -> handed to finally release.
        with (
            mock.patch.object(
                instance, "request_existing",
                side_effect=instance.InstanceUnavailable("off"),
            ),
            mock.patch.object(
                app, "os", SimpleNamespace(name="nt")
            ),
            mock.patch.object(
                instance, "acquire_startup_mutex", return_value=321
            ) as acquire,
            mock.patch.object(instance, "release_startup_mutex") as release,
            mock.patch.object(
                app,
                "_start_instance_server",
                return_value=(SimpleNamespace(stop=mock.Mock()), None, ""),
            ),
            mock.patch.object(main_window_module, "MainWindow", _FakeWindow),
            mock.patch.object(theme_module, "apply_theme"),
            mock.patch.object(theme_module, "app_icon", return_value=None),
            mock.patch.object(app.diagnostics, "install_excepthook"),
            mock.patch(
                "PySide6.QtWidgets.QApplication",
                side_effect=lambda argv: _FakeApp(argv),
            ),
        ):
            self.assertEqual(app.main([]), 0)
        acquire.assert_called_once_with(timeout=0.0)
        release.assert_called_once_with(321)

        # Mutex busy -> forwards to starting instance.
        with (
            mock.patch.object(
                instance,
                "request_existing",
                side_effect=[
                    instance.InstanceUnavailable("off"),
                    {"ok": True},
                ],
            ),
            mock.patch.object(app, "os", SimpleNamespace(name="nt")),
            mock.patch.object(
                instance,
                "acquire_startup_mutex",
                side_effect=instance.InstanceUnavailable("busy"),
            ),
            mock.patch.object(
                instance, "release_startup_mutex"
            ) as release,
        ):
            self.assertEqual(app.main([]), 0)
        release.assert_not_called()

        # Mutex unavailable due OSError -> logs and proceeds without mutex.
        with (
            mock.patch.object(
                instance, "request_existing",
                side_effect=instance.InstanceUnavailable("off"),
            ),
            mock.patch.object(app, "os", SimpleNamespace(name="nt")),
            mock.patch.object(
                instance,
                "acquire_startup_mutex",
                side_effect=OSError("no mutex"),
            ),
            mock.patch.object(
                app.diagnostics, "write_error_log"
            ) as log,
            mock.patch.object(
                app,
                "_start_instance_server",
                return_value=(SimpleNamespace(stop=mock.Mock()), None, ""),
            ),
            mock.patch.object(main_window_module, "MainWindow", _FakeWindow),
            mock.patch.object(theme_module, "apply_theme"),
            mock.patch.object(theme_module, "app_icon", return_value=None),
            mock.patch.object(app.diagnostics, "install_excepthook"),
            mock.patch(
                "PySide6.QtWidgets.QApplication",
                side_effect=lambda argv: _FakeApp(argv),
            ),
        ):
            self.assertEqual(app.main(["--minimized"]), 0)
        log.assert_called_once()
        self.assertIn("Startup mutex unavailable", log.call_args.args[0])

        # Exception after server starts cleans up server/window and shows modal
        # in non-minimized mode.
        class _ExplodingWindow(_FakeWindow):
            def show(self) -> None:
                raise RuntimeError("show exploded")

        _FakeWindow.instances.clear()
        server = SimpleNamespace(stop=mock.Mock())
        with (
            mock.patch.object(
                instance, "request_existing",
                side_effect=instance.InstanceUnavailable("off"),
            ),
            mock.patch.object(
                app,
                "_start_instance_server",
                return_value=(server, None, ""),
            ),
            mock.patch.object(main_window_module, "MainWindow", _ExplodingWindow),
            mock.patch.object(theme_module, "apply_theme"),
            mock.patch.object(theme_module, "app_icon", return_value=None),
            mock.patch.object(app.diagnostics, "install_excepthook"),
            mock.patch.object(
                app.diagnostics, "write_error_log", return_value=None
            ),
            mock.patch(
                "PySide6.QtWidgets.QApplication",
                side_effect=lambda argv: _FakeApp(argv),
            ),
            mock.patch("PySide6.QtWidgets.QMessageBox.critical") as critical,
            redirect_stderr(io.StringIO()),
        ):
            self.assertEqual(app.main([]), 1)
        window = _FakeWindow.instances[-1]
        self.assertTrue(window.torn_down)
        window.controller.disconnect.assert_called_once()
        server.stop.assert_called_once_with(timeout=0.5)
        critical.assert_called_once()

        # `_forward_to_starting_instance` timeout and error paths.
        with mock.patch.object(
            instance, "request_existing",
            side_effect=instance.InstanceUnavailable("off"),
        ):
            self.assertIsNone(
                app._forward_to_starting_instance({}, timeout=0.0)
            )
        with mock.patch.object(
            instance, "request_existing",
            side_effect=instance.InstanceError("bad ipc"),
        ), redirect_stderr(io.StringIO()):
            self.assertEqual(
                app._forward_to_starting_instance({}, timeout=0.0), 1
            )
        with mock.patch.object(
            instance, "request_existing", return_value={"ok": False}
        ):
            self.assertEqual(
                app._forward_to_starting_instance({}, timeout=0.0), 1
            )

        # PySide import failure path releases the startup mutex.
        real_import = __import__

        def block_pyside(name, *args, **kwargs):
            if name == "PySide6.QtWidgets":
                raise ImportError("no pyside")
            return real_import(name, *args, **kwargs)

        with (
            mock.patch.object(
                instance, "request_existing",
                side_effect=instance.InstanceUnavailable("off"),
            ),
            mock.patch.object(app, "os", SimpleNamespace(name="nt")),
            mock.patch.object(
                instance, "acquire_startup_mutex", return_value=777
            ),
            mock.patch.object(
                instance, "release_startup_mutex"
            ) as release,
            mock.patch("builtins.__import__", side_effect=block_pyside),
            redirect_stderr(io.StringIO()) as err,
        ):
            self.assertEqual(app.main(["--minimized"]), 1)
        release.assert_called_once_with(777)
        self.assertIn("PySide6 is required", err.getvalue())


if __name__ == "__main__":
    unittest.main()
