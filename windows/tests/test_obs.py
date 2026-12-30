from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
import unittest
from collections import deque
from unittest import mock

from clippiz_win import obs


class _FakeWS:
    def __init__(self, hello: dict, identified: bool = True) -> None:
        self.incoming: deque[str] = deque([json.dumps(hello)])
        self.sent: list[dict] = []
        self.closed = False
        self.timeout = None
        self._identified = identified

    def settimeout(self, timeout) -> None:
        self.timeout = timeout

    def recv(self) -> str:
        if self.incoming:
            return self.incoming.popleft()
        if self.closed:
            return ""
        time.sleep(0.005)
        raise TimeoutError()

    def send(self, raw: str) -> None:
        message = json.loads(raw)
        self.sent.append(message)
        if message.get("op") == obs.OP_IDENTIFY:
            if self._identified:
                self.incoming.append(
                    json.dumps({"op": obs.OP_IDENTIFIED, "d": {"negotiatedRpcVersion": 1}})
                )
        elif message.get("op") == obs.OP_REQUEST:
            request_type = message["d"]["requestType"]
            response_data = {"outputActive": True} if request_type == "GetReplayBufferState" else {}
            self.incoming.append(
                json.dumps(
                    {
                        "op": obs.OP_REQUEST_RESPONSE,
                        "d": {
                            "requestType": request_type,
                            "requestId": message["d"]["requestId"],
                            "requestStatus": {"result": True, "code": 100},
                            "responseData": response_data,
                        },
                    }
                )
            )

    def close(self) -> None:
        self.closed = True


class ObsClientTests(unittest.TestCase):
    def test_remote_connections_require_tls(self) -> None:
        self.assertEqual(obs.ObsClient().url, "ws://127.0.0.1:4455")
        self.assertEqual(obs.ObsClient("::1").url, "ws://[::1]:4455")
        self.assertEqual(obs.ObsClient("obs.example").url, "wss://obs.example:4455")
        with mock.patch.object(obs, "_open_websocket") as open_websocket:
            with self.assertRaisesRegex(obs.ObsError, "secure wss://"):
                obs.ObsClient("ws://obs.example:4455").connect()
        open_websocket.assert_not_called()

    def test_auth_string(self) -> None:
        password = "supersecretpassword"
        salt = "lM1GncleQOaCu9lT1yeUZhFYnqhsLLP1G5lAGo3ixaI="
        challenge = "+IUmXZ8xFPI9L6VnHUruhvZm5g8X9OewDlJ0B/MboJo="
        secret = base64.b64encode(
            hashlib.sha256(f"{password}{salt}".encode()).digest()
        ).decode()
        expected = base64.b64encode(
            hashlib.sha256(f"{secret}{challenge}".encode()).digest()
        ).decode()
        self.assertEqual(obs.compute_obs_auth(password, salt, challenge), expected)

    def test_connect_auth_request_and_event(self) -> None:
        hello = {
            "op": obs.OP_HELLO,
            "d": {
                "obsWebSocketVersion": "5.5.0",
                "rpcVersion": 1,
                "authentication": {"challenge": "challenge", "salt": "salt"},
            },
        }
        fake_ws = _FakeWS(hello)
        events: list[tuple[str, dict]] = []
        client = obs.ObsClient(
            "127.0.0.1", 4455, "pw", timeout=1.0, on_event=lambda t, d: events.append((t, d))
        )
        with mock.patch.object(obs, "_open_websocket", return_value=fake_ws):
            client.connect()
        self.assertTrue(client.connected)
        identify = fake_ws.sent[0]
        self.assertEqual(identify["op"], obs.OP_IDENTIFY)
        self.assertEqual(
            identify["d"]["authentication"],
            obs.compute_obs_auth("pw", "salt", "challenge"),
        )
        data = client.request("GetReplayBufferState")
        self.assertEqual(data, {"outputActive": True})

        fake_ws.incoming.append(
            json.dumps(
                {
                    "op": obs.OP_EVENT,
                    "d": {
                        "eventType": obs.EVENT_REPLAY_BUFFER_SAVED,
                        "eventData": {"savedReplayPath": "C:\\Videos\\clip.mp4"},
                    },
                }
            )
        )
        deadline = time.time() + 1.0
        while not events and time.time() < deadline:
            time.sleep(0.01)
        self.assertEqual(
            events,
            [(obs.EVENT_REPLAY_BUFFER_SAVED, {"savedReplayPath": "C:\\Videos\\clip.mp4"})],
        )
        client.disconnect()
        self.assertFalse(client.connected)
        self.assertTrue(fake_ws.closed)

    def test_rejected_request_raises_helpful_error(self) -> None:
        class RejectingWS(_FakeWS):
            def send(self, raw: str) -> None:
                message = json.loads(raw)
                self.sent.append(message)
                if message.get("op") == obs.OP_IDENTIFY:
                    self.incoming.append(
                        json.dumps({"op": obs.OP_IDENTIFIED, "d": {"negotiatedRpcVersion": 1}})
                    )
                elif message.get("op") == obs.OP_REQUEST:
                    self.incoming.append(
                        json.dumps(
                            {
                                "op": obs.OP_REQUEST_RESPONSE,
                                "d": {
                                    "requestType": message["d"]["requestType"],
                                    "requestId": message["d"]["requestId"],
                                    "requestStatus": {
                                        "result": False,
                                        "code": 604,
                                        "comment": "Replay buffer is not active",
                                    },
                                },
                            }
                        )
                    )

        fake_ws = RejectingWS({"op": obs.OP_HELLO, "d": {"rpcVersion": 1}})
        client = obs.ObsClient(timeout=1.0)
        with mock.patch.object(obs, "_open_websocket", return_value=fake_ws):
            client.connect()
        with self.assertRaises(obs.ObsError) as ctx:
            client.request("SaveReplayBuffer")
        self.assertIn("SaveReplayBuffer", str(ctx.exception))
        self.assertIn("604", str(ctx.exception))
        self.assertIn("not active", str(ctx.exception))
        client.disconnect()

    def test_no_auth_hello_and_rejected_identify(self) -> None:
        fake_ws = _FakeWS({"op": obs.OP_HELLO, "d": {"rpcVersion": 1}})
        client = obs.ObsClient(timeout=1.0)
        with mock.patch.object(obs, "_open_websocket", return_value=fake_ws):
            client.connect()
        self.assertNotIn("authentication", fake_ws.sent[0]["d"])
        client.disconnect()

        bad_ws = _FakeWS({"op": obs.OP_HELLO, "d": {"rpcVersion": 1}}, identified=False)
        client = obs.ObsClient(timeout=0.2)
        with mock.patch.object(obs, "_open_websocket", return_value=bad_ws):
            with self.assertRaises(obs.ObsError):
                client.connect()
        self.assertFalse(client.connected)

    def test_websocket_open_errors(self) -> None:
        with mock.patch.dict("sys.modules", {"websocket": None}):
            with self.assertRaises(obs.ObsError) as ctx:
                obs._open_websocket("ws://127.0.0.1:4455", 1.0)
        self.assertIn("websocket-client", str(ctx.exception))

        fake_module = mock.Mock()
        fake_module.create_connection.side_effect = OSError("refused")
        with mock.patch.dict("sys.modules", {"websocket": fake_module}):
            with self.assertRaises(obs.ObsError) as ctx:
                obs._open_websocket("ws://127.0.0.1:4455", 2.0)
        self.assertIn("Could not connect to OBS", str(ctx.exception))
        fake_module.create_connection.assert_called_once()

    def test_connect_handshake_failures(self) -> None:
        # Empty hello.
        class EmptyWS(_FakeWS):
            def recv(self):
                return ""

        with mock.patch.object(obs, "_open_websocket", return_value=EmptyWS({})):
            with self.assertRaises(obs.ObsError) as ctx:
                obs.ObsClient(timeout=0.2).connect()
        self.assertIn("closed the connection", str(ctx.exception))

        # Wrong opcode.
        class WrongOpWS(_FakeWS):
            def __init__(self):
                super().__init__({})
                self.incoming.append(json.dumps({"op": 99, "d": {}}))

        with mock.patch.object(obs, "_open_websocket", return_value=WrongOpWS()):
            with self.assertRaises(obs.ObsError) as ctx:
                obs.ObsClient(timeout=0.2).connect()
        self.assertIn("Unexpected OBS handshake", str(ctx.exception))

        # Non-JSON throws during recv.
        class BadJsonWS(_FakeWS):
            def recv(self):
                return "{bad json"

        ws = BadJsonWS({})
        with mock.patch.object(obs, "_open_websocket", return_value=ws):
            with self.assertRaises(obs.ObsError) as ctx:
                obs.ObsClient(timeout=0.2).connect()
        self.assertIn("handshake failed", str(ctx.exception))
        self.assertTrue(ws.closed)

    def test_request_errors_and_wrappers(self) -> None:
        client = obs.ObsClient(timeout=0.1)
        with self.assertRaises(obs.ObsError) as ctx:
            client.request("GetReplayBufferState")
        self.assertIn("not connected", str(ctx.exception))

        class SendFailWS(_FakeWS):
            def send(self, raw: str) -> None:
                self.sent.append(json.loads(raw))
                if json.loads(raw).get("op") == obs.OP_IDENTIFY:
                    self.incoming.append(
                        json.dumps({"op": obs.OP_IDENTIFIED, "d": {}})
                    )
                else:
                    raise RuntimeError("socket gone")

        with mock.patch.object(obs, "_open_websocket", return_value=SendFailWS({"op": obs.OP_HELLO, "d": {}})):
            client.connect()
        with self.assertRaises(obs.ObsError) as ctx:
            client.request("StartReplayBuffer")
        self.assertIn("Could not send StartReplayBuffer", str(ctx.exception))

        # Timeout leaves pending entry cleaned up.
        class SilentWS(_FakeWS):
            def send(self, raw: str) -> None:
                message = json.loads(raw)
                self.sent.append(message)
                if message.get("op") == obs.OP_IDENTIFY:
                    self.incoming.append(
                        json.dumps({"op": obs.OP_IDENTIFIED, "d": {}})
                    )

        with mock.patch.object(obs, "_open_websocket", return_value=SilentWS({"op": obs.OP_HELLO, "d": {}})):
            client2 = obs.ObsClient(timeout=0.05)
            client2.connect()
        with self.assertRaises(obs.ObsError) as ctx:
            client2.request("GetReplayBufferState", timeout=0.05)
        self.assertIn("timed out", str(ctx.exception))
        self.assertEqual(client2._pending, {})

        # Disconnect during pending request.
        client2._fail_pending()
        with client2._pending_lock:
            ev = threading.Event()
            client2._pending["id1"] = {"event": ev, "response": None}
        def trigger_fail():
            time.sleep(0.02)
            client2._fail_pending()
        thread = threading.Thread(target=trigger_fail)
        thread.start()
        # Directly test message None path by calling _fail_pending synchronously
        # after request sends: simulate with a ws that closes.
        thread.join()
        client2.disconnect()

        # Wrapper methods call request.
        calls = []
        client3 = obs.ObsClient()
        client3._connected = True
        client3._ws = mock.Mock()
        def fake_request(kind, request_data=None, timeout=None):
            calls.append((kind, request_data))
            if kind == "GetReplayBufferState":
                return {"outputActive": True}
            return {}
        client3.request = fake_request
        self.assertEqual(client3.get_replay_buffer_state(), {"outputActive": True})
        client3.start_replay_buffer()
        client3.stop_replay_buffer()
        client3.save_replay_buffer()
        self.assertEqual(
            [kind for kind, _ in calls],
            [
                "GetReplayBufferState",
                "StartReplayBuffer",
                "StopReplayBuffer",
                "SaveReplayBuffer",
            ],
        )

    def test_event_dispatch_reader_disconnect_and_fail_pending(self) -> None:
        events = []

        def bad_callback(event_type, data):
            events.append(event_type)
            raise RuntimeError("callback failed")

        client = obs.ObsClient(on_event=bad_callback)
        client._dispatch(
            {
                "op": obs.OP_EVENT,
                "d": {"eventType": "TestEvent", "eventData": {"a": 1}},
            }
        )
        self.assertEqual(events, ["TestEvent"])
        # Response for unknown request id is ignored.
        client._dispatch(
            {"op": obs.OP_REQUEST_RESPONSE, "d": {"requestId": "missing"}}
        )
        ev = threading.Event()
        with client._pending_lock:
            client._pending["req"] = {"event": ev, "response": None}
        client._dispatch(
            {
                "op": obs.OP_REQUEST_RESPONSE,
                "d": {"requestId": "req", "d2": {}},
            }
        )
        self.assertTrue(ev.is_set())
        self.assertNotIn("req", client._pending)

        # Reader handles timeout (keeps looping), then a socket error disconnects.
        class ReadErrorWS:
            def __init__(self):
                self.calls = 0
                self.closed = False

            def recv(self):
                self.calls += 1
                if self.calls == 1:
                    raise TimeoutError()
                if self.calls == 2:
                    return "{not-json"
                raise OSError("gone")

            def close(self):
                self.closed = True

        ws = ReadErrorWS()
        client._connected = True
        client._ws = ws
        client._stop_event.clear()
        thread = threading.Thread(target=client._reader_loop, daemon=True)
        thread.start()
        thread.join(1.0)
        self.assertFalse(client.connected)
        self.assertIn("connection lost", client.last_error)
        self.assertTrue(ws.closed)

        # Reader exits cleanly on stop event and on None/empty payload.
        class ClosingWS:
            def __init__(self):
                self.closed = False

            def recv(self):
                return None

            def close(self):
                self.closed = True

        c2 = obs.ObsClient()
        c2._connected = True
        c2._ws = ClosingWS()
        c2._stop_event.clear()
        c2._reader_loop()
        self.assertFalse(c2.connected)
        self.assertIn("closed", c2.last_error)

        client.disconnect()
        client.disconnect()  # idempotent
        # _open_websocket timeout defaults etc.
        # Reader loop exits if ws is None.
        c3 = obs.ObsClient()
        c3._ws = None
        c3._stop_event.clear()
        c3._reader_loop()

        # Request when connection drops during wait -> disconnected error.
        class DropOnRequestWS(_FakeWS):
            def __init__(self):
                super().__init__({"op": obs.OP_HELLO, "d": {}})

            def send(self, raw: str) -> None:
                message = json.loads(raw)
                self.sent.append(message)
                if message.get("op") == obs.OP_IDENTIFY:
                    self.incoming.append(
                        json.dumps({"op": obs.OP_IDENTIFIED, "d": {}})
                    )
                elif message.get("op") == obs.OP_REQUEST:
                    self.incoming.append("")

        ws = DropOnRequestWS()
        with mock.patch.object(obs, "_open_websocket", return_value=ws):
            c4 = obs.ObsClient(timeout=0.5)
            c4.connect()
        with self.assertRaises(obs.ObsError) as ctx:
            c4.request("GetReplayBufferState", timeout=0.5)
        self.assertIn("disconnected", str(ctx.exception))
        c4.disconnect()
        # Already connected connect is a no-op.
        c5 = obs.ObsClient()
        c5._connected = True
        c5.connect()
        self.assertTrue(c5.connected)


if __name__ == "__main__":
    unittest.main()
