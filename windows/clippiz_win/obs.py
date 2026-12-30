"""Minimal obs-websocket v5 client used by the Windows Clippiz build.

Only the parts needed to control OBS's Replay Buffer are implemented:
GetReplayBufferState, StartReplayBuffer, StopReplayBuffer, SaveReplayBuffer,
and the ReplayBufferStateChanged / ReplayBufferSaved events.
"""
from __future__ import annotations

import base64
import hashlib
import ipaddress
import itertools
import json
import threading
from typing import Any, Callable
from urllib.parse import urlsplit

OP_HELLO = 0
OP_IDENTIFY = 1
OP_IDENTIFIED = 2
OP_EVENT = 5
OP_REQUEST = 6
OP_REQUEST_RESPONSE = 7

EVENT_REPLAY_BUFFER_STATE_CHANGED = "ReplayBufferStateChanged"
EVENT_REPLAY_BUFFER_SAVED = "ReplayBufferSaved"

# EventSubscription.Outputs (replay buffer events belong to the Outputs category).
EVENT_SUBSCRIPTION_OUTPUTS = 1 << 6


class ObsError(RuntimeError):
    """Raised when OBS is unreachable or rejects a request."""


def compute_obs_auth(password: str, salt: str, challenge: str) -> str:
    """Compute the obs-websocket v5 authentication response."""
    secret = base64.b64encode(
        hashlib.sha256(f"{password}{salt}".encode("utf-8")).digest()
    ).decode("ascii")
    return base64.b64encode(
        hashlib.sha256(f"{secret}{challenge}".encode("utf-8")).digest()
    ).decode("ascii")


def _open_websocket(url: str, timeout: float):
    try:
        import websocket  # type: ignore[import-not-found]
    except ImportError as exc:
        raise ObsError(
            "The 'websocket-client' package is required. Run: pip install -r windows/requirements.txt"
        ) from exc
    try:
        return websocket.create_connection(
            url, timeout=timeout, enable_multithread=True, redirect_limit=0
        )
    except Exception as exc:
        raise ObsError(f"Could not connect to OBS at {url}: {exc}") from exc


def _is_loopback(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class ObsClient:
    """Thread-safe synchronous OBS WebSocket v5 client with a reader thread."""

    def __init__(
        self,
        host: str = "127.0.0.1",
        port: int = 4455,
        password: str = "",
        *,
        timeout: float = 3.0,
        on_event: Callable[[str, dict[str, Any]], None] | None = None,
    ) -> None:
        self.host = host.strip() or "127.0.0.1"
        self.port = int(port)
        self.password = password or ""
        self.timeout = float(timeout)
        self._on_event = on_event

        self._ws = None
        self._connected = False
        self._stop_event = threading.Event()
        self._reader: threading.Thread | None = None
        self._send_lock = threading.Lock()
        self._pending_lock = threading.Lock()
        self._pending: dict[str, dict[str, Any]] = {}
        self._ids = itertools.count(1)
        self.last_error = ""

    @property
    def url(self) -> str:
        if "://" in self.host:
            url = self.host
        else:
            host = self.host.strip("[]")
            scheme = "ws" if _is_loopback(host) else "wss"
            address = f"[{host}]" if ":" in host else host
            url = f"{scheme}://{address}:{self.port}"
        try:
            endpoint = urlsplit(url)
            hostname = endpoint.hostname
            port = endpoint.port
        except ValueError as exc:
            raise ObsError("Invalid OBS WebSocket address") from exc
        if (
            not hostname or endpoint.scheme not in ("ws", "wss")
            or endpoint.username is not None or endpoint.password is not None
            or endpoint.fragment or port == 0
        ):
            raise ObsError("Invalid OBS WebSocket address")
        if endpoint.scheme == "ws" and not _is_loopback(hostname):
            raise ObsError("Remote OBS requires a secure wss:// connection.")
        return url

    @property
    def connected(self) -> bool:
        return self._connected

    def connect(self, timeout: float | None = None) -> None:
        if self._connected:
            return
        wait = float(timeout if timeout is not None else self.timeout)
        ws = None
        try:
            ws = _open_websocket(self.url, wait)
            ws.settimeout(wait)
            hello_raw = ws.recv()
            if not hello_raw:
                raise ObsError("OBS closed the connection during handshake")
            hello_msg = json.loads(hello_raw)
            if hello_msg.get("op") != OP_HELLO:
                raise ObsError("Unexpected OBS handshake message")
            hello = hello_msg.get("d") or {}
            identify_d: dict[str, Any] = {
                "rpcVersion": 1,
                "eventSubscriptions": EVENT_SUBSCRIPTION_OUTPUTS,
            }
            auth = hello.get("authentication")
            if isinstance(auth, dict):
                identify_d["authentication"] = compute_obs_auth(
                    self.password,
                    str(auth.get("salt") or ""),
                    str(auth.get("challenge") or ""),
                )
            ws.send(json.dumps({"op": OP_IDENTIFY, "d": identify_d}))

            identified = False
            for _ in range(4):
                raw = ws.recv()
                if not raw:
                    break
                msg = json.loads(raw)
                if msg.get("op") == OP_IDENTIFIED:
                    identified = True
                    break
            if not identified:
                raise ObsError("OBS did not accept the WebSocket session (check the password)")
            ws.settimeout(0.5)
            self._ws = ws
            self._connected = True
            self.last_error = ""
            self._stop_event.clear()
            self._reader = threading.Thread(
                target=self._reader_loop,
                name="clippiz-obs-reader",
                daemon=True,
            )
            self._reader.start()
        except ObsError:
            self._close_ws(ws)
            raise
        except Exception as exc:
            self._close_ws(ws)
            raise ObsError(f"OBS handshake failed: {exc}") from exc

    def _close_ws(self, ws: Any) -> None:
        if ws is None:
            return
        try:
            ws.close()
        except Exception:
            pass

    def _reader_loop(self) -> None:
        while not self._stop_event.is_set():
            ws = self._ws
            if ws is None:
                break
            try:
                raw = ws.recv()
            except Exception as exc:
                if self._stop_event.is_set():
                    break
                name = type(exc).__name__.lower()
                if "timeout" in name or isinstance(exc, TimeoutError):
                    continue
                self._handle_disconnect(f"OBS connection lost: {exc}")
                break
            if raw is None or raw == "":
                if not self._stop_event.is_set():
                    self._handle_disconnect("OBS connection closed")
                break
            try:
                message = json.loads(raw)
            except (TypeError, ValueError):
                continue
            self._dispatch(message)

    def _dispatch(self, message: dict[str, Any]) -> None:
        op = message.get("op")
        data = message.get("d") or {}
        if op == OP_EVENT:
            event_type = str(data.get("eventType") or "")
            event_data = data.get("eventData") or {}
            if self._on_event and isinstance(event_data, dict):
                try:
                    self._on_event(event_type, event_data)
                except Exception:
                    pass
        elif op == OP_REQUEST_RESPONSE:
            request_id = str(data.get("requestId") or "")
            with self._pending_lock:
                pending = self._pending.pop(request_id, None)
            if pending is not None:
                pending["response"] = message
                pending["event"].set()

    def _handle_disconnect(self, reason: str) -> None:
        self.last_error = reason
        self._connected = False
        self._close_ws(self._ws)
        self._ws = None
        self._fail_pending()

    def _fail_pending(self) -> None:
        with self._pending_lock:
            pending = list(self._pending.values())
            self._pending.clear()
        for item in pending:
            item["response"] = None
            item["event"].set()

    def disconnect(self) -> None:
        self._stop_event.set()
        self._connected = False
        ws = self._ws
        self._ws = None
        self._close_ws(ws)
        self._fail_pending()
        reader = self._reader
        if reader is not None and reader is not threading.current_thread():
            reader.join(timeout=1.0)
        self._reader = None

    def request(
        self,
        request_type: str,
        request_data: dict[str, Any] | None = None,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        if not self._connected or self._ws is None:
            raise ObsError("OBS is not connected")
        request_id = f"clippiz-{next(self._ids)}"
        payload: dict[str, Any] = {
            "op": OP_REQUEST,
            "d": {
                "requestType": request_type,
                "requestId": request_id,
            },
        }
        if request_data is not None:
            payload["d"]["requestData"] = request_data
        pending: dict[str, Any] = {"event": threading.Event(), "response": None}
        with self._pending_lock:
            self._pending[request_id] = pending
        try:
            try:
                with self._send_lock:
                    self._ws.send(json.dumps(payload))
            except Exception as exc:
                raise ObsError(f"Could not send {request_type} to OBS: {exc}") from exc
            wait = float(timeout if timeout is not None else self.timeout)
            if not pending["event"].wait(wait):
                raise ObsError(f"OBS request timed out: {request_type}")
            message = pending["response"]
            if message is None:
                raise ObsError(f"OBS disconnected during {request_type}")
            data = message.get("d") or {}
            status = data.get("requestStatus") or {}
            if not status.get("result", False):
                code = status.get("code", "?")
                comment = status.get("comment") or ""
                detail = f": {comment}" if comment else ""
                raise ObsError(f"OBS rejected {request_type} (code {code}){detail}")
            response_data = data.get("responseData")
            return response_data if isinstance(response_data, dict) else {}
        finally:
            with self._pending_lock:
                self._pending.pop(request_id, None)

    def get_replay_buffer_state(self) -> dict[str, Any]:
        return self.request("GetReplayBufferState")

    def start_replay_buffer(self) -> None:
        self.request("StartReplayBuffer")

    def stop_replay_buffer(self) -> None:
        self.request("StopReplayBuffer")

    def save_replay_buffer(self) -> None:
        self.request("SaveReplayBuffer")
