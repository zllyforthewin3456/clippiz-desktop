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
from multiprocessing.connection import AuthenticationError, Client, Listener
from pathlib import Path
from typing import Any, Callable

from . import paths

DEFAULT_REQUEST_TIMEOUT = 5.0
SAVE_REQUEST_TIMEOUT = 240.0
_MAX_MESSAGE_BYTES = 64 * 1024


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

    def _serve(self) -> None:
        listener = self._listener
        if listener is None:
            return
        while not self._stopping.is_set():
            try:
                connection = listener.accept()
            except (AuthenticationError, EOFError, ConnectionResetError, BrokenPipeError):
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
            # Handle each connection independently so a slow save request
            # cannot block a second launch or another CLI call.
            try:
                threading.Thread(
                    target=self._handle_connection,
                    args=(connection,),
                    name="clippiz-instance-conn",
                    daemon=True,
                ).start()
            except Exception:
                _close_quietly(connection)

    def _handle_connection(self, connection: Any) -> None:
        try:
            try:
                message = connection.recv()
            except AuthenticationError:
                response: dict[str, Any] = {
                    "ok": False,
                    "error": "Authentication failed",
                }
            except (OSError, EOFError):
                # Raw client connected and closed without sending anything.
                return
            else:
                if self._stopping.is_set():
                    return
                if not _within_message_limit(message):
                    response = {"ok": False, "error": "Request is too large"}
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
