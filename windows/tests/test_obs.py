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


if __name__ == "__main__":
    unittest.main()
