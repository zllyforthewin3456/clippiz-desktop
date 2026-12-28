from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from clippiz_win import app, instance


class _RecordingHandler:
    def __init__(self) -> None:
        self.messages: list[dict] = []

    def __call__(self, message: dict) -> dict:
        self.messages.append(dict(message))
        cmd = message.get("cmd")
        if cmd == "explode":
            raise RuntimeError("handler failed")
        if cmd == "echo":
            return {"ok": True, "echo": message.get("value")}
        return {"ok": True, "handled": cmd}


class InstanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name) / "data"
        self.servers: list[instance.InstanceServer] = []

    def tearDown(self) -> None:
        for server in self.servers:
            server.stop()
        self.tmp.cleanup()

    def start_server(self, handler=None):
        server = instance.InstanceServer(
            handler or _RecordingHandler(), data_dir=self.data
        )
        server.start()
        self.servers.append(server)
        return server

    def test_request_without_server_is_unavailable(self) -> None:
        with self.assertRaises(instance.InstanceUnavailable):
            instance.request_existing(
                {"cmd": "ping"}, timeout=0.5, data_dir=self.data
            )
        # Probing must not leave a key file that makes a later server look live.
        self.assertFalse(instance.key_file(self.data).exists())

    def test_server_roundtrip_errors_and_stop(self) -> None:
        handler = _RecordingHandler()
        server = self.start_server(handler)
        self.assertTrue(instance.key_file(self.data).is_file())

        ping = instance.request_existing(
            {"cmd": "ping"}, timeout=2.0, data_dir=self.data
        )
        self.assertEqual(ping, {"ok": True})
        self.assertEqual(handler.messages, [])

        echoed = instance.request_existing(
            {"cmd": "echo", "value": 42}, timeout=2.0, data_dir=self.data
        )
        self.assertEqual(echoed, {"ok": True, "echo": 42})
        self.assertEqual(handler.messages[-1]["cmd"], "echo")

        failed = instance.request_existing(
            {"cmd": "explode"}, timeout=2.0, data_dir=self.data
        )
        self.assertEqual(failed["ok"], False)
        self.assertIn("handler failed", failed["error"])

        server.stop()
        self.servers.remove(server)
        with self.assertRaises(instance.InstanceUnavailable):
            instance.request_existing(
                {"cmd": "ping"}, timeout=0.5, data_dir=self.data
            )

    def test_address_and_key_are_scoped_per_data_dir(self) -> None:
        other = Path(self.tmp.name) / "other-data"
        first_addr = instance.instance_address(self.data)
        second_addr = instance.instance_address(other)
        self.assertNotEqual(first_addr, second_addr)
        self.assertEqual(first_addr, instance.instance_address(self.data))
        self.assertEqual(instance.key_file(self.data).parent, self.data.resolve())

    def test_second_server_start_is_rejected_while_running(self) -> None:
        self.start_server()
        second = instance.InstanceServer(_RecordingHandler(), data_dir=self.data)
        with self.assertRaises(instance.InstanceUnavailable):
            second.start()
        # The first server is still serving requests.
        response = instance.request_existing(
            {"cmd": "ping"}, timeout=2.0, data_dir=self.data
        )
        self.assertEqual(response, {"ok": True})


class SaveCliTests(unittest.TestCase):
    def test_save_forwards_to_running_instance(self) -> None:
        with mock.patch.object(
            instance,
            "request_existing",
            return_value={"ok": True, "path": "C:/Videos/Clippiz/clip.mp4"},
        ) as request_mock:
            out = io.StringIO()
            with redirect_stdout(out):
                rc = app._run_save_cli()
        self.assertEqual(rc, 0)
        self.assertIn("Saved clip: C:/Videos/Clippiz/clip.mp4", out.getvalue())
        request_mock.assert_called_once_with(
            {"cmd": "save"}, timeout=instance.SAVE_REQUEST_TIMEOUT
        )

    def test_save_reports_forwarded_error(self) -> None:
        with mock.patch.object(
            instance,
            "request_existing",
            return_value={"ok": False, "error": "Capture is not running"},
        ):
            err = io.StringIO()
            with redirect_stderr(err):
                rc = app._run_save_cli()
        self.assertEqual(rc, 1)
        self.assertIn("Capture is not running", err.getvalue())

    def test_save_falls_back_to_legacy_controller_without_instance(self) -> None:
        class _FakeController:
            def __init__(self) -> None:
                self.disconnected = False

            def save(self, cfg):
                return "C:/Videos/Clippiz/obs.mp4"

            def disconnect(self) -> None:
                self.disconnected = True

        fake = _FakeController()
        with (
            mock.patch.object(
                instance,
                "request_existing",
                side_effect=instance.InstanceUnavailable("not running"),
            ),
            mock.patch.object(app.config, "load_config", return_value={"x": 1}),
            mock.patch.object(app, "create_controller", return_value=fake) as make,
        ):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = app._run_save_cli()
        self.assertEqual(rc, 0)
        self.assertIn("Saved clip: C:/Videos/Clippiz/obs.mp4", out.getvalue())
        make.assert_called_once_with({"x": 1})
        self.assertTrue(fake.disconnected)

    def test_main_second_launch_exits_without_starting_ui(self) -> None:
        with mock.patch.object(
            instance, "request_existing", return_value={"ok": True}
        ) as request_mock:
            self.assertEqual(app.main([]), 0)
        request_mock.assert_called_once_with({"cmd": "show"}, timeout=2.0)

        with mock.patch.object(
            instance, "request_existing", return_value={"ok": True}
        ) as request_mock:
            self.assertEqual(app.main(["--minimized"]), 0)
        request_mock.assert_called_once_with({"cmd": "ping"}, timeout=2.0)


if __name__ == "__main__":
    unittest.main()
