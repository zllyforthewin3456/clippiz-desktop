from __future__ import annotations

import io
import os
import socket
import tempfile
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from multiprocessing.connection import AuthenticationError, Client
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

    def test_bad_auth_malformed_and_oversized_clients_keep_server_alive(self) -> None:
        handler = _RecordingHandler()
        self.start_server(handler)
        address = instance.instance_address(self.data)

        # Wrong authkey must fail on the client without killing the listener.
        with self.assertRaises((AuthenticationError, OSError, EOFError)):
            bad = Client(address, family=instance._family(), authkey=b"x" * 32)
            bad.close()

        # A raw client that connects and immediately closes must be ignored.
        if os.name == "nt":
            try:
                with open(address, "wb", buffering=0):
                    pass
            except OSError:
                pass
        else:
            raw = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            try:
                raw.connect(address)
            finally:
                raw.close()

        oversized_message = {
            "cmd": "echo",
            "blob": "x" * (instance._MAX_MESSAGE_BYTES + 100),
        }
        with self.assertRaises(instance.InstanceProtocolError) as ctx:
            instance.request_existing(
                oversized_message, timeout=0.5, data_dir=self.data
            )
        self.assertIn("too large", str(ctx.exception))
        # The server must also reject an oversized request sent directly.
        key = instance._read_key(self.data.resolve())
        direct = Client(address, family=instance._family(), authkey=key)
        try:
            direct.send(oversized_message)
            direct_reply = direct.recv()
        finally:
            direct.close()
        self.assertFalse(direct_reply["ok"])
        self.assertIn("too large", direct_reply["error"])

        # Wait briefly for the server to process the bad clients, then verify
        # normal requests still work.
        time.sleep(0.05)
        self.assertEqual(
            instance.request_existing(
                {"cmd": "ping"}, timeout=2.0, data_dir=self.data
            ),
            {"ok": True},
        )
        echoed = instance.request_existing(
            {"cmd": "echo", "value": "ok"}, timeout=2.0, data_dir=self.data
        )
        self.assertEqual(echoed, {"ok": True, "echo": "ok"})
        self.assertEqual(handler.messages[-1]["cmd"], "echo")

    def test_client_handshake_is_bounded_by_timeout(self) -> None:
        self.start_server()

        def hung_client(*_args, **_kwargs):
            time.sleep(2.0)
            raise OSError("late failure")

        started = time.monotonic()
        with mock.patch.object(instance, "Client", side_effect=hung_client):
            with self.assertRaises(instance.InstanceProtocolError) as ctx:
                instance.request_existing(
                    {"cmd": "ping"}, timeout=0.2, data_dir=self.data
                )
        elapsed = time.monotonic() - started
        self.assertLess(elapsed, 1.2)
        self.assertIn("Timed out", str(ctx.exception))
        # The listener remains usable after a timed-out client.
        self.assertEqual(
            instance.request_existing(
                {"cmd": "ping"}, timeout=2.0, data_dir=self.data
            ),
            {"ok": True},
        )

    def test_concurrent_connections_are_handled_independently(self) -> None:
        import threading

        release = threading.Event()
        started = threading.Event()

        def slow_handler(message):
            if message.get("cmd") == "slow":
                started.set()
                release.wait(2.0)
                return {"ok": True, "slow": True}
            return {"ok": True, "fast": True}

        self.start_server(slow_handler)
        results: list[dict] = []

        def slow_call() -> None:
            results.append(
                instance.request_existing(
                    {"cmd": "slow"}, timeout=3.0, data_dir=self.data
                )
            )

        worker = threading.Thread(target=slow_call, daemon=True)
        worker.start()
        self.assertTrue(started.wait(2.0))
        # A second request must not wait behind the blocked handler.
        fast_started = time.monotonic()
        fast = instance.request_existing(
            {"cmd": "fast"}, timeout=1.0, data_dir=self.data
        )
        self.assertEqual(fast, {"ok": True, "fast": True})
        self.assertLess(time.monotonic() - fast_started, 1.0)
        release.set()
        worker.join(2.0)
        self.assertEqual(results, [{"ok": True, "slow": True}])

    def test_raw_half_open_client_does_not_stall_concurrent_requests(self) -> None:
        import threading

        handler = _RecordingHandler()
        with mock.patch.object(instance, "_HANDSHAKE_TIMEOUT", 0.4):
            self.start_server(handler)
            address = instance.instance_address(self.data)
            raw_socket = None
            raw_pipe = None
            if os.name == "nt":
                try:
                    raw_pipe = open(address, "wb", buffering=0)
                except OSError as exc:
                    self.skipTest(f"could not open raw test pipe: {exc}")
            else:
                raw_socket = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                raw_socket.connect(address)
            try:
                started = time.monotonic()
                self.assertEqual(
                    instance.request_existing(
                        {"cmd": "ping"}, timeout=1.5, data_dir=self.data
                    ),
                    {"ok": True},
                )
                self.assertLess(time.monotonic() - started, 1.0)
                echoed = instance.request_existing(
                    {"cmd": "echo", "value": "still-live"},
                    timeout=1.5,
                    data_dir=self.data,
                )
                self.assertEqual(echoed, {"ok": True, "echo": "still-live"})
                # The raw client never completes auth; the worker's bounded
                # handshake timeout closes its socket without stalling others.
                if raw_socket is not None:
                    raw_socket.settimeout(2.0)
                    deadline = time.monotonic() + 2.0
                    while time.monotonic() < deadline:
                        chunk = raw_socket.recv(4096)
                        if not chunk:
                            break
                    else:
                        self.fail("half-open raw client was not closed")
            finally:
                for resource in (raw_socket, raw_pipe):
                    if resource is not None:
                        try:
                            resource.close()
                        except Exception:
                            pass

    @unittest.skipUnless(os.name == "nt", "Windows named mutex only")
    def test_startup_mutex_serializes_cold_starts_per_data_dir(self) -> None:
        first = instance.acquire_startup_mutex(data_dir=self.data)
        self.assertIsNotNone(first)
        try:
            started = time.monotonic()
            with self.assertRaises(instance.InstanceUnavailable):
                instance.acquire_startup_mutex(data_dir=self.data, timeout=0.1)
            self.assertGreaterEqual(time.monotonic() - started, 0.05)
            # A different data dir has its own mutex.
            other = Path(self.tmp.name) / "other"
            other_handle = instance.acquire_startup_mutex(data_dir=other)
            self.assertIsNotNone(other_handle)
            instance.release_startup_mutex(other_handle)
        finally:
            instance.release_startup_mutex(first)
        again = instance.acquire_startup_mutex(data_dir=self.data)
        self.assertIsNotNone(again)
        instance.release_startup_mutex(again)

    @unittest.skipUnless(os.name == "nt", "Windows named mutex only")
    def test_startup_mutex_waits_then_acquires_after_release(self) -> None:
        import threading

        holder = instance.acquire_startup_mutex(data_dir=self.data)
        released = threading.Event()
        acquired = []

        def release_later() -> None:
            time.sleep(0.15)
            instance.release_startup_mutex(holder)
            released.set()

        thread = threading.Thread(target=release_later, daemon=True)
        thread.start()
        try:
            handle = instance.acquire_startup_mutex(data_dir=self.data, timeout=2.0)
            self.assertTrue(released.is_set())
            acquired.append(handle)
        finally:
            thread.join(2.0)
            for item in acquired:
                instance.release_startup_mutex(item)


    def _prepare_client_probe(self):
        self.data.mkdir(parents=True, exist_ok=True)
        instance._load_or_create_key(self.data.resolve())
        socket_path = Path(instance.instance_address(self.data))
        socket_path.write_bytes(b"stale")
        return socket_path

    def test_request_existing_maps_client_failures(self) -> None:
        self._prepare_client_probe()
        with mock.patch.object(
            instance, "Client", side_effect=AuthenticationError("bad auth")
        ):
            with self.assertRaises(instance.InstanceProtocolError) as ctx:
                instance.request_existing(
                    {"cmd": "ping"}, timeout=1.0, data_dir=self.data
                )
            self.assertIn("authenticate", str(ctx.exception))
        for exc_type in (
            FileNotFoundError,
            ConnectionRefusedError,
            ConnectionResetError,
            BrokenPipeError,
            EOFError,
            OSError,
        ):
            with self.subTest(exc=exc_type.__name__):
                with mock.patch.object(
                    instance, "Client", side_effect=exc_type("down")
                ):
                    with self.assertRaises(instance.InstanceUnavailable):
                        instance.request_existing(
                            {"cmd": "ping"}, timeout=1.0, data_dir=self.data
                        )

        class FakeClient:
            def __init__(self, **kwargs):
                self.closed = False
                self.sent = []
                self.poll_results = []
                self.recv_result = None
                self.recv_side_effect = None
                self.send_side_effect = None

            def send(self, message):
                self.sent.append(message)
                if self.send_side_effect is not None:
                    raise self.send_side_effect

            def poll(self, timeout=None):
                if callable(self.poll_results):
                    return self.poll_results()
                return self.poll_results.pop(0) if self.poll_results else True

            def recv(self):
                if self.recv_side_effect is not None:
                    raise self.recv_side_effect
                return self.recv_result

            def close(self):
                self.closed = True

        # Send failure.
        client = FakeClient()
        client.send_side_effect = EOFError("gone")
        with mock.patch.object(instance, "Client", return_value=client):
            with self.assertRaises(instance.InstanceProtocolError) as ctx:
                instance.request_existing(
                    {"cmd": "ping"}, timeout=0.2, data_dir=self.data
                )
        self.assertIn("Could not contact", str(ctx.exception))
        self.assertTrue(client.closed)

        # Connection closed during response.
        client = FakeClient()
        client.recv_side_effect = EOFError("closed")
        with mock.patch.object(instance, "Client", return_value=client):
            with self.assertRaises(instance.InstanceProtocolError) as ctx:
                instance.request_existing(
                    {"cmd": "ping"}, timeout=0.2, data_dir=self.data
                )
        self.assertIn("closed the connection", str(ctx.exception))
        self.assertTrue(client.closed)

        # Invalid reply type and oversized reply.
        client = FakeClient()
        client.recv_result = [1, 2]
        with mock.patch.object(instance, "Client", return_value=client):
            with self.assertRaises(instance.InstanceProtocolError) as ctx:
                instance.request_existing(
                    {"cmd": "ping"}, timeout=0.2, data_dir=self.data
                )
        self.assertIn("invalid reply", str(ctx.exception))

        client = FakeClient()
        client.recv_result = {"blob": "x" * (instance._MAX_MESSAGE_BYTES + 10)}
        with mock.patch.object(instance, "Client", return_value=client):
            with self.assertRaises(instance.InstanceProtocolError) as ctx:
                instance.request_existing(
                    {"cmd": "ping"}, timeout=0.2, data_dir=self.data
                )
        self.assertIn("oversized", str(ctx.exception))

        # Poll timeout while waiting for response.
        client = FakeClient()
        client.poll_results = lambda: False
        with mock.patch.object(instance, "Client", return_value=client):
            with self.assertRaises(instance.InstanceProtocolError) as ctx:
                instance.request_existing(
                    {"cmd": "ping"}, timeout=0.15, data_dir=self.data
                )
        self.assertIn("Timed out waiting", str(ctx.exception))
        self.assertTrue(client.closed)

        # Generic unexpected exception, invalid input request.
        client = FakeClient()
        client.poll_results = lambda: (_ for _ in ()).throw(RuntimeError("boom"))
        with mock.patch.object(instance, "Client", return_value=client):
            with self.assertRaises(instance.InstanceProtocolError) as ctx:
                instance.request_existing(
                    {"cmd": "ping"}, timeout=0.2, data_dir=self.data
                )
        self.assertIn("Could not contact", str(ctx.exception))
        with self.assertRaises(instance.InstanceProtocolError):
            instance.request_existing("not a dict", data_dir=self.data)
        self.assertFalse(
            instance._within_message_limit({"blob": lambda: None})
        )

    def test_server_dispatch_and_low_level_handlers(self) -> None:
        server = instance.InstanceServer(_RecordingHandler(), data_dir=self.data)
        self.assertEqual(
            server._dispatch("bad"), {"ok": False, "error": "Invalid request"}
        )
        self.assertEqual(server._dispatch({"cmd": "ping"}), {"ok": True})

        class BadHandler:
            def __call__(self, message):
                if message.get("cmd") == "none":
                    return None
                raise ValueError("handler value error")

        bad = instance.InstanceServer(BadHandler(), data_dir=self.data)
        self.assertEqual(
            bad._dispatch({"cmd": "none"})["error"],
            "Invalid handler response",
        )
        self.assertIn(
            "handler value error",
            bad._dispatch({"cmd": "raise"})["error"],
        )

        # _recv_bytes_bounded timeout and None payload.
        class Conn:
            def __init__(self, poll_result=False, data=None):
                self.poll_result = poll_result
                self.data = data

            def poll(self, timeout):
                return self.poll_result

            def recv_bytes(self, maxlength):
                return self.data

        with self.assertRaises(TimeoutError):
            instance.InstanceServer._recv_bytes_bounded(
                Conn(False), 0.05, 100
            )
        with self.assertRaises(ValueError):
            instance.InstanceServer._recv_bytes_bounded(
                Conn(True, None), 0.05, 100
            )
        self.assertEqual(
            instance.InstanceServer._recv_bytes_bounded(
                Conn(True, b"abc"), 0.5, 100
            ),
            b"abc",
        )

        # Missing key auth failure.
        with self.assertRaises(AuthenticationError):
            server._authenticate_connection(Conn())

        # _accept_raw fallback and _serve with no listener / stopping.
        calls = []

        class PlainListener:
            def accept(self):
                calls.append("accept")
                return "conn"

        self.assertEqual(
            instance.InstanceServer._accept_raw(PlainListener()), "conn"
        )
        server._listener = None
        server._serve()
        server._stopping.set()
        conn = mock.Mock()
        server._stopping.clear()
        server._listener = mock.Mock()
        server._listener._listener = None
        server._listener.accept.return_value = conn
        # Set stopping after first accept return via side effect.
        def accept_then_stop():
            server._stopping.set()
            return conn
        server._listener.accept.side_effect = accept_then_stop
        server._serve()
        conn.close.assert_called_once()
        server._listener = None
        server._stopping.clear()

        # Short/empty key file is ignored and regenerated.
        short = instance.key_file(self.data)
        short.parent.mkdir(parents=True, exist_ok=True)
        short.write_bytes(b"short")
        self.assertIsNone(instance._read_key(self.data.resolve()))
        key = instance._load_or_create_key(self.data.resolve())
        self.assertEqual(len(key), 32)
        self.assertEqual(instance._read_key(self.data.resolve()), key)

        # Stop before start is a no-op.
        server.stop()

    def test_server_oversized_handler_response_and_socket_cleanup(self) -> None:
        with mock.patch.object(
            instance, "_family", return_value="AF_UNIX"
        ):
            self.data.mkdir(parents=True, exist_ok=True)
            self._prepare_client_probe()
            # Existing stale plain file gets cleaned on start.
            server = self.start_server()
            self.assertEqual(
                instance.request_existing(
                    {"cmd": "ping"}, timeout=2.0, data_dir=self.data
                ),
                {"ok": True},
            )
            # Calling start again is harmless.
            server.start()
            server.stop()
            self.servers.remove(server)
            self.assertFalse(Path(instance.instance_address(self.data)).exists())

        handler = mock.Mock(
            return_value={"ok": True, "blob": "x" * (instance._MAX_MESSAGE_BYTES + 1)}
        )
        server = self.start_server(handler)
        reply = instance.request_existing(
            {"cmd": "echo"}, timeout=2.0, data_dir=self.data
        )
        self.assertFalse(reply["ok"])
        self.assertIn("too large", reply["error"])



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

    def test_save_seconds_forwards_and_validates(self) -> None:
        with mock.patch.object(
            instance,
            "request_existing",
            return_value={"ok": True, "path": "C:/Videos/clip.mp4"},
        ) as request_mock:
            out = io.StringIO()
            with redirect_stdout(out):
                rc = app.main(["save", "30"])
        self.assertEqual(rc, 0)
        self.assertIn("Saved clip: C:/Videos/clip.mp4", out.getvalue())
        request_mock.assert_called_once_with(
            {"cmd": "save", "seconds": 30},
            timeout=instance.SAVE_REQUEST_TIMEOUT,
        )
        with mock.patch.object(instance, "request_existing") as request_mock:
            err = io.StringIO()
            with redirect_stderr(err):
                rc = app._run_save_cli(0)
        self.assertEqual(rc, 2)
        self.assertIn("greater than 0", err.getvalue())
        request_mock.assert_not_called()

        class _FakeController:
            def __init__(self) -> None:
                self.calls = []

            def save(self, cfg, *, seconds=None):
                self.calls.append(seconds)
                return "C:/Videos/obs.mp4"

            def disconnect(self) -> None:
                pass

        fake = _FakeController()
        with (
            mock.patch.object(
                instance,
                "request_existing",
                side_effect=instance.InstanceUnavailable("not running"),
            ),
            mock.patch.object(app.config, "load_config", return_value={}),
            mock.patch.object(app, "create_controller", return_value=fake),
        ):
            out = io.StringIO()
            with redirect_stdout(out):
                rc = app._run_save_cli(45)
        self.assertEqual(rc, 0)
        self.assertEqual(fake.calls, [45])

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
