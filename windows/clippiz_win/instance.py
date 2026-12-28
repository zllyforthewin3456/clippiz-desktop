"""Single-instance IPC for the Windows Clippiz app and its CLI.

A running Clippiz instance listens on a per-user local socket (a named pipe on
Windows, a Unix socket elsewhere for source runs/tests). A second GUI launch is
forwarded to the existing window, and ``Clippiz.exe save`` can ask the running
built-in capture backend to save a clip.

Only the standard library is used here so CLI commands keep working without
importing Qt. Requests are authenticated with a random key stored in the
private app data folder; the socket carries small JSON-like dicts and never
exposes clip contents.
"""
from __future__ import annotations

import hashlib
import os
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


def request_existing(
    message: dict[str, Any],
    *,
    timeout: float = DEFAULT_REQUEST_TIMEOUT,
    data_dir: Path | str | None = None,
) -> dict[str, Any]:
    """Send one request to a running instance and return its response.

    Raises :class:`InstanceUnavailable` when no instance is listening.
    """
    if not isinstance(message, dict):
        raise InstanceProtocolError("Request must be a dictionary")
    root = _root(data_dir)
    key = _read_key(root)
    if key is None:
        raise InstanceUnavailable("Clippiz is not running")
    address = instance_address(root)
    if os.name != "nt" and not Path(address).exists():
        raise InstanceUnavailable("Clippiz is not running")
    connection: Any = None
    try:
        try:
            connection = Client(address, family=_family(), authkey=key)
        except AuthenticationError as exc:
            raise InstanceProtocolError(
                "Could not authenticate with the running Clippiz instance"
            ) from exc
        except (FileNotFoundError, ConnectionRefusedError, ConnectionResetError,
                BrokenPipeError, EOFError) as exc:
            raise InstanceUnavailable("Clippiz is not running") from exc
        except OSError as exc:
            # Windows reports a missing pipe as FileNotFoundError, while a
            # busy/closed pipe can surface as a generic OSError.
            raise InstanceUnavailable("Clippiz is not running") from exc
        try:
            connection.send(message)
        except (AuthenticationError, OSError, EOFError) as exc:
            raise InstanceProtocolError(
                f"Could not contact the running Clippiz instance: {exc}"
            ) from exc
        deadline = time.monotonic() + max(0.1, float(timeout))
        try:
            while True:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise InstanceProtocolError(
                        "Timed out waiting for the running Clippiz instance"
                    )
                if connection.poll(min(0.25, remaining)):
                    break
            response = connection.recv()
        except (AuthenticationError, OSError, EOFError) as exc:
            raise InstanceProtocolError(
                f"The running Clippiz instance closed the connection: {exc}"
            ) from exc
        if not isinstance(response, dict):
            raise InstanceProtocolError("The running Clippiz instance sent an invalid reply")
        return response
    finally:
        if connection is not None:
            _close_quietly(connection)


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
                        request_existing({"cmd": "ping"}, timeout=0.4, data_dir=self._root)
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
            except (OSError, EOFError):
                break
            if self._stopping.is_set():
                _close_quietly(connection)
                break
            try:
                try:
                    message = connection.recv()
                except (AuthenticationError, OSError, EOFError) as exc:
                    response: dict[str, Any] = {
                        "ok": False,
                        "error": f"Could not read request: {exc}",
                    }
                else:
                    if self._stopping.is_set():
                        break
                    response = self._dispatch(message)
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
        # Wake a blocked accept() with one authenticated connection before
        # closing the listener; this also works on Unix sockets.
        if key is not None:
            try:
                wake = Client(self._address, family=_family(), authkey=key)
                _close_quietly(wake)
            except Exception:
                pass
        try:
            listener.close()
        except Exception:
            pass
        if thread is not None and thread is not threading.current_thread():
            thread.join(max(0.0, float(timeout)))
        if os.name != "nt":
            try:
                Path(self._address).unlink()
            except OSError:
                pass
