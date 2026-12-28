"""Single-instance IPC for the Windows Clippiz app and its CLI.

A running Clippiz instance listens on a per-user local socket (a named pipe on
Windows, a Unix socket elsewhere for source runs/tests). A second GUI launch is
forwarded to the existing window, and ``Clippiz.exe save`` can ask the running
built-in capture backend to save a clip.

Only the standard library is used here so CLI commands keep working without
importing Qt. Requests are authenticated with a random key stored in the
private app data folder; the socket carries small pickled dicts and never
exposes clip contents. All client operations are bounded by a timeout so a
stuck/dead listener can never hang the CLI or app shutdown.
"""
from __future__ import annotations

import hashlib
import os
import pickle
import threading
import time
from multiprocessing.connection import (
    AuthenticationError,
    Client,
    Listener,
    _CHALLENGE,
    _FAILURE,
    _MD5ONLY_MESSAGE_LENGTH,
    _WELCOME,
    _create_response,
    _verify_challenge,
)
from pathlib import Path
from typing import Any, Callable

from . import paths

DEFAULT_REQUEST_TIMEOUT = 5.0
CONTROL_REQUEST_TIMEOUT = 90.0
RESTART_REQUEST_TIMEOUT = 105.0
SAVE_REQUEST_TIMEOUT = 240.0
_HANDSHAKE_TIMEOUT = 2.0
_REQUEST_RECV_TIMEOUT = 10.0
_MAX_MESSAGE_BYTES = 64 * 1024


def bridge_wait_timeout(command: str) -> float:
    """How long the UI-thread bridge waits before returning a busy reply.

    Each value is slightly larger than the matching CLI IPC client timeout
    so the client receives a clean busy/timeout error instead of the server
    bridge dropping the request early. Slow legacy OBS starts can take tens
    of seconds, so start-capture/restart allow that time.
    """
    if command == "save":
        return SAVE_REQUEST_TIMEOUT + 5.0
    if command in ("start-capture", "stop-capture", "reload"):
        return CONTROL_REQUEST_TIMEOUT + 2.0
    if command == "restart":
        return RESTART_REQUEST_TIMEOUT + 2.0
    if command in ("status", "show", "quit"):
        return DEFAULT_REQUEST_TIMEOUT + 2.0
    if command == "ping":
        return 2.0
    return CONTROL_REQUEST_TIMEOUT + 2.0


def startup_mutex_name(data_dir: Path | str | None = None) -> str:
    """Per-data-dir Windows named mutex used to serialize cold starts."""
    return rf"Local\ClippizInstance-{_identity(_root(data_dir))}"


def acquire_startup_mutex(
    data_dir: Path | str | None = None,
    *,
    timeout: float = 0.0,
    poll_interval: float = 0.05,
) -> int | None:
    """Acquire the Windows startup mutex, or raise InstanceUnavailable.

    Returns an opaque handle (0/None on non-Windows). The caller must keep
    the handle alive for the app lifetime and close it with
    :func:`release_startup_mutex`.
    """
    if os.name != "nt":
        return None
    import ctypes
    from ctypes import wintypes

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [
        ctypes.c_void_p,
        wintypes.BOOL,
        wintypes.LPCWSTR,
    ]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    ERROR_ALREADY_EXISTS = 183
    name = startup_mutex_name(data_dir)
    deadline = time.monotonic() + max(0.0, float(timeout))
    while True:
        ctypes.set_last_error(0)
        handle = kernel32.CreateMutexW(None, False, name)
        last_error = ctypes.get_last_error()
        if handle and last_error != ERROR_ALREADY_EXISTS:
            return int(handle)
        if handle:
            try:
                kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
                kernel32.CloseHandle.restype = wintypes.BOOL
                kernel32.CloseHandle(handle)
            except Exception:
                pass
        elif last_error:
            raise OSError(last_error, f"CreateMutexW failed ({last_error})")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise InstanceUnavailable("Clippiz is already running")
        time.sleep(min(max(0.01, float(poll_interval)), remaining))


def release_startup_mutex(handle: int | None) -> None:
    """Close a startup mutex handle returned by :func:`acquire_startup_mutex`."""
    if os.name != "nt" or not handle:
        return
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        kernel32.CloseHandle(handle)
    except Exception:
        pass


class InstanceError(RuntimeError):
    """Base error for single-instance communication."""


class InstanceUnavailable(InstanceError):
    """No running Clippiz instance is listening."""


class InstanceProtocolError(InstanceError):
    """The running instance could not be reached or returned a bad reply."""


def _family() -> str:
    return "AF_PIPE" if os.name == "nt" else "AF_UNIX"


def _root(data_dir: Path | str | None = None) -> Path:
    root = Path(data_dir) if data_dir is not None else paths.data_dir()
    try:
        return root.resolve()
    except OSError:
        return root


def _identity(root: Path) -> str:
    normalized = os.path.normcase(os.path.abspath(str(root)))
    return hashlib.sha256(
        normalized.encode("utf-8", "surrogateescape")
    ).hexdigest()[:20]


def instance_address(data_dir: Path | str | None = None) -> str:
    """Return the local IPC address for the app data folder."""
    root = _root(data_dir)
    if os.name == "nt":
        return rf"\\.\pipe\clippiz-{_identity(root)}"
    return str(root / "instance.sock")


def key_file(data_dir: Path | str | None = None) -> Path:
    return _root(data_dir) / "instance.key"


def _read_key(root: Path) -> bytes | None:
    try:
        data = (root / "instance.key").read_bytes()
    except OSError:
        return None
    if len(data) < 16:
        return None
    return data


def _load_or_create_key(root: Path) -> bytes:
    root.mkdir(parents=True, exist_ok=True)
    existing = _read_key(root)
    if existing is not None:
        return existing
    data = os.urandom(32)
    target = root / "instance.key"
    tmp = root / f".instance-{os.getpid()}-{threading.get_ident()}.key"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
        except Exception:
            try:
                os.close(fd)
            except OSError:
                pass
            raise
        os.replace(tmp, target)
        try:
            os.chmod(target, 0o600)
        except OSError:
            pass
        return data
    except OSError:
        try:
            tmp.unlink()
        except OSError:
            pass
        # Another process may have created the key concurrently.
        existing = _read_key(root)
        if existing is not None:
            return existing
        raise


def _close_quietly(connection: Any) -> None:
    try:
        connection.close()
    except Exception:
        pass


def _within_message_limit(value: object) -> bool:
    """Reject oversized protocol dictionaries before/after unpickling."""
    try:
        encoded = pickle.dumps(value, protocol=pickle.HIGHEST_PROTOCOL)
    except Exception:
        return False
    return len(encoded) <= _MAX_MESSAGE_BYTES


def request_existing(
    message: dict[str, Any],
    *,
    timeout: float = DEFAULT_REQUEST_TIMEOUT,
    data_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Send one request to a running instance and return its response.

    Raises :class:`InstanceUnavailable` when no instance is listening. The
    whole handshake/request/response exchange is bounded by *timeout*.
    """
    if not isinstance(message, dict):
        raise InstanceProtocolError("Request must be a dictionary")
    if not _within_message_limit(message):
        raise InstanceProtocolError("Request is too large")
    root = _root(data_dir)
    key = _read_key(root)
    if key is None:
        raise InstanceUnavailable("Clippiz is not running")
    address = instance_address(root)
    if os.name != "nt" and not Path(address).exists():
        raise InstanceUnavailable("Clippiz is not running")

    timeout_s = max(0.1, float(timeout))
    result: dict[str, Any] = {}
    done = threading.Event()
    cancel = threading.Event()

    def exchange() -> None:
        connection: Any = None
        try:
            try:
                connection = Client(address, family=_family(), authkey=key)
            except AuthenticationError:
                result["error"] = InstanceProtocolError(
                    "Could not authenticate with the running Clippiz instance"
                )
                return
            except (
                FileNotFoundError,
                ConnectionRefusedError,
                ConnectionResetError,
                BrokenPipeError,
                EOFError,
            ):
                result["error"] = InstanceUnavailable("Clippiz is not running")
                return
            except OSError:
                # Windows reports a missing pipe as FileNotFoundError, while a
                # busy/closed pipe can surface as a generic OSError.
                result["error"] = InstanceUnavailable("Clippiz is not running")
                return
            if cancel.is_set():
                return
            try:
                connection.send(message)
            except (AuthenticationError, OSError, EOFError) as exc:
                result["error"] = InstanceProtocolError(
                    f"Could not contact the running Clippiz instance: {exc}"
                )
                return
            deadline = time.monotonic() + timeout_s
            try:
                while True:
                    if cancel.is_set():
                        return
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        result["error"] = InstanceProtocolError(
                            "Timed out waiting for the running Clippiz instance"
                        )
                        return
                    if connection.poll(min(0.1, remaining)):
                        break
                response = connection.recv()
            except (AuthenticationError, OSError, EOFError) as exc:
                result["error"] = InstanceProtocolError(
                    f"The running Clippiz instance closed the connection: {exc}"
                )
                return
            if not isinstance(response, dict):
                result["error"] = InstanceProtocolError(
                    "The running Clippiz instance sent an invalid reply"
                )
                return
            if not _within_message_limit(response):
                result["error"] = InstanceProtocolError(
                    "The running Clippiz instance sent an oversized reply"
                )
                return
            result["response"] = response
        except Exception as exc:  # never leave the waiter without a result
            result["error"] = InstanceProtocolError(
                f"Could not contact the running Clippiz instance: {exc}"
            )
        finally:
            if connection is not None:
                _close_quietly(connection)
            done.set()

    worker = threading.Thread(
        target=exchange, name="clippiz-ipc-client", daemon=True
    )
    worker.start()
    if not done.wait(timeout_s + 0.1):
        cancel.set()
        raise InstanceProtocolError(
            "Timed out contacting the running Clippiz instance"
        )
    if "response" in result:
        return result["response"]
    error = result.get("error")
    if isinstance(error, Exception):
        raise error
    raise InstanceProtocolError("The running Clippiz instance did not reply")


class InstanceServer:
    """Background listener that dispatches authenticated requests to a handler."""

    def __init__(
        self,
        handler: Callable[[dict[str, Any]], dict[str, Any]],
        *,
        data_dir: Path | str | None = None,
    ) -> None:
        self._handler = handler
        self._root = _root(data_dir)
        self._address = instance_address(self._root)
        self._key: bytes | None = None
        self._listener: Listener | None = None
        self._thread: threading.Thread | None = None
        self._stopping = threading.Event()
        self._lock = threading.Lock()

    @property
    def address(self) -> str:
        return self._address

    def start(self) -> None:
        """Bind the socket and start serving requests in a daemon thread."""
        with self._lock:
            if self._listener is not None:
                return
            self._key = _load_or_create_key(self._root)
            # Windows named pipes allow multiple listeners on one name, so
            # always probe for a live server before binding.
            try:
                existing = request_existing(
                    {"cmd": "ping"}, timeout=0.5, data_dir=self._root
                )
            except InstanceUnavailable:
                existing = None
            except InstanceProtocolError:
                existing = None
            if existing is not None:
                raise InstanceUnavailable("Clippiz is already running")
            if os.name != "nt":
                socket_path = Path(self._address)
                if socket_path.exists() or socket_path.is_symlink():
                    # Remove only a stale socket after confirming nobody serves it.
                    try:
                        request_existing(
                            {"cmd": "ping"}, timeout=0.4, data_dir=self._root
                        )
                    except InstanceUnavailable:
                        try:
                            socket_path.unlink()
                        except OSError:
                            pass
                    else:
                        raise InstanceUnavailable("Clippiz is already running")
            try:
                listener = Listener(self._address, family=_family(), authkey=self._key)
            except OSError as exc:
                raise InstanceUnavailable("Clippiz is already running") from exc
            self._listener = listener
            self._stopping.clear()
            self._thread = threading.Thread(
                target=self._serve, name="clippiz-instance", daemon=True
            )
            self._thread.start()

    @staticmethod
    def _accept_raw(listener: Listener) -> Any:
        """Accept a raw connection without blocking the accept loop on auth."""
        inner = getattr(listener, "_listener", None)
        if inner is not None and hasattr(inner, "accept"):
            return inner.accept()
        return listener.accept()

    def _serve(self) -> None:
        listener = self._listener
        if listener is None:
            return
        while not self._stopping.is_set():
            try:
                connection = self._accept_raw(listener)
            except (
                AuthenticationError,
                EOFError,
                ConnectionResetError,
                BrokenPipeError,
            ):
                # Malformed/unauthenticated clients must never kill the server.
                if self._stopping.is_set():
                    break
                continue
            except OSError:
                if self._stopping.is_set():
                    break
                time.sleep(0.02)
                continue
            if self._stopping.is_set():
                _close_quietly(connection)
                break
            # Authenticate and handle each connection independently so a raw
            # half-open client (or a slow save request) cannot block a second
            # launch or another CLI call.
            try:
                threading.Thread(
                    target=self._handle_connection,
                    args=(connection,),
                    name="clippiz-instance-conn",
                    daemon=True,
                ).start()
            except Exception:
                _close_quietly(connection)

    @staticmethod
    def _recv_bytes_bounded(
        connection: Any, timeout: float, maxlength: int
    ) -> bytes:
        deadline = time.monotonic() + max(0.05, float(timeout))
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("IPC handshake timed out")
            if connection.poll(min(0.05, remaining)):
                data = connection.recv_bytes(maxlength)
                if data is None:
                    raise ValueError("IPC message is too large")
                return data

    def _authenticate_connection(self, connection: Any) -> None:
        authkey = self._key
        if not authkey:
            raise AuthenticationError("Authentication key is unavailable")
        # Same challenge/response protocol as multiprocessing's
        # deliver_challenge, but with bounded waits so a half-open raw client
        # cannot hold a handshake worker open indefinitely.
        message = os.urandom(40)
        message = b"{%s}%s" % (b"sha256", message)
        connection.send_bytes(_CHALLENGE + message)
        response = self._recv_bytes_bounded(
            connection, _HANDSHAKE_TIMEOUT, 256
        )
        try:
            _verify_challenge(authkey, message, response)
        except AuthenticationError:
            try:
                connection.send_bytes(_FAILURE)
            except (OSError, EOFError):
                pass
            raise
        connection.send_bytes(_WELCOME)
        # Complete the mutual challenge: Client() also challenges the server.
        client_message = self._recv_bytes_bounded(
            connection, _HANDSHAKE_TIMEOUT, 256
        )
        if not client_message.startswith(_CHALLENGE):
            raise AuthenticationError("Expected client challenge")
        challenge = client_message[len(_CHALLENGE):]
        if len(challenge) < _MD5ONLY_MESSAGE_LENGTH:
            raise AuthenticationError("Client challenge too short")
        connection.send_bytes(_create_response(authkey, challenge))
        welcome = self._recv_bytes_bounded(
            connection, _HANDSHAKE_TIMEOUT, 256
        )
        if welcome != _WELCOME:
            raise AuthenticationError("Client did not accept challenge")

    def _handle_connection(self, connection: Any) -> None:
        try:
            try:
                self._authenticate_connection(connection)
            except (AuthenticationError, TimeoutError, OSError, EOFError, ValueError):
                # Bad auth, raw/half-open connects and malformed handshakes are
                # dropped without affecting the listener or other clients.
                return
            try:
                if not connection.poll(_REQUEST_RECV_TIMEOUT):
                    return
                message = connection.recv()
            except AuthenticationError:
                try:
                    connection.send(
                        {"ok": False, "error": "Authentication failed"}
                    )
                except (OSError, EOFError):
                    pass
                return
            except (OSError, EOFError):
                return
            if self._stopping.is_set():
                return
            if not _within_message_limit(message):
                response: dict[str, Any] = {
                    "ok": False,
                    "error": "Request is too large",
                }
            else:
                response = self._dispatch(message)
            if not _within_message_limit(response):
                response = {"ok": False, "error": "Response is too large"}
            try:
                connection.send(response)
            except (AuthenticationError, OSError, EOFError):
                pass
        finally:
            _close_quietly(connection)

    def _dispatch(self, message: Any) -> dict[str, Any]:
        if not isinstance(message, dict):
            return {"ok": False, "error": "Invalid request"}
        if str(message.get("cmd") or "") == "ping":
            return {"ok": True}
        try:
            response = self._handler(message)
        except Exception as exc:  # handler errors must not kill the server
            return {"ok": False, "error": str(exc) or type(exc).__name__}
        if not isinstance(response, dict):
            return {"ok": False, "error": "Invalid handler response"}
        return response

    def stop(self, timeout: float = 2.0) -> None:
        """Stop accepting requests and clean up the local endpoint."""
        with self._lock:
            listener = self._listener
            thread = self._thread
            key = self._key
            self._listener = None
            self._thread = None
            self._stopping.set()
        if listener is None:
            return
        # Bounded wake-up for a blocked accept(); the server sees _stopping
        # and closes the wake connection immediately.
        if key is not None:
            try:
                request_existing(
                    {"cmd": "ping"},
                    timeout=min(0.5, max(0.1, float(timeout) / 2.0)),
                    data_dir=self._root,
                )
            except Exception:
                pass
        try:
            listener.close()
        except Exception:
            pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(max(0.0, min(float(timeout), 1.0)))
        if os.name != "nt":
            try:
                Path(self._address).unlink()
            except OSError:
                pass
