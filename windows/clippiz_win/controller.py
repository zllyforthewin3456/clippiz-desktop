"""OBS Replay Buffer controller used by the Windows Clippiz app.

This module is deliberately independent of Qt and OBS sockets (the client is
injectable) so the state machine can be tested on any platform.
"""
from __future__ import annotations

import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Any, Callable

from . import winutil
from .obs import (
    EVENT_REPLAY_BUFFER_SAVED,
    EVENT_REPLAY_BUFFER_STATE_CHANGED,
    ObsClient,
    ObsError,
)


def _default_client_factory(cfg: dict[str, Any], on_event):
    return ObsClient(
        host=str(cfg.get("obs_host") or "127.0.0.1"),
        port=int(cfg.get("obs_port") or 4455),
        password=str(cfg.get("obs_password") or ""),
        timeout=3.0,
        on_event=on_event,
    )


class ObsController:
    """Connects to OBS and controls its Replay Buffer."""

    def __init__(
        self,
        *,
        client_factory: Callable[[dict[str, Any], Callable], Any] | None = None,
        find_obs: Callable[[str], Path | None] | None = None,
        launch_obs: Callable[[Path], bool] | None = None,
        clock: Callable[[], float] | None = None,
        sleep: Callable[[float], None] | None = None,
        save_event_timeout: float = 5.0,
    ) -> None:
        self._client_factory = client_factory or _default_client_factory
        self._find_obs = find_obs or winutil.find_obs_executable
        self._launch_obs = launch_obs or winutil.launch_obs
        self._clock = clock or time.monotonic
        self._sleep = sleep or time.sleep
        self._save_event_timeout = float(save_event_timeout)

        self._lock = threading.RLock()
        self._cond = threading.Condition(self._lock)
        self._client: Any = None
        self._cfg: dict[str, Any] = {}
        self._conn_sig: tuple[str, int, str] | None = None
        self._state = "disconnected"
        self._message = "OBS not connected"
        self._last_error = ""
        self._last_saved_path = ""
        self._saved_counter = 0

    def configure(self, cfg: dict[str, Any]) -> None:
        signature = (
            str(cfg.get("obs_host") or "127.0.0.1").strip(),
            int(cfg.get("obs_port") or 4455),
            str(cfg.get("obs_password") or ""),
        )
        old_client = None
        with self._lock:
            self._cfg = deepcopy(cfg)
            if self._conn_sig is None:
                self._conn_sig = signature
            elif signature != self._conn_sig:
                old_client = self._client
                self._client = None
                self._conn_sig = signature
                self._state = "disconnected"
                self._message = "OBS not connected"
                self._last_error = ""
        if old_client is not None:
            try:
                old_client.disconnect()
            except Exception:
                pass

    def _on_event(self, event_type: str, data: dict[str, Any]) -> None:
        with self._cond:
            if event_type == EVENT_REPLAY_BUFFER_STATE_CHANGED:
                active = bool(data.get("outputActive"))
                self._state = "running" if active else "connected"
                self._message = (
                    "Replay Buffer is recording"
                    if active
                    else "OBS connected — Replay Buffer stopped"
                )
                self._last_error = ""
                self._cond.notify_all()
            elif event_type == EVENT_REPLAY_BUFFER_SAVED:
                path = str(data.get("savedReplayPath") or "")
                self._last_saved_path = path
                self._saved_counter += 1
                self._cond.notify_all()

    def _new_client(self, cfg: dict[str, Any]):
        client = self._client_factory(deepcopy(cfg), self._on_event)
        client.connect()
        return client

    def ensure_connected(self, cfg: dict[str, Any], *, allow_launch: bool = True):
        self.configure(cfg)
        with self._lock:
            existing = self._client
            if existing is not None and getattr(existing, "connected", False):
                return existing
            self._client = None
            last_error: ObsError | None = None
            try:
                client = self._new_client(cfg)
                self._client = client
                self._state = "connected"
                self._message = "OBS connected"
                self._last_error = ""
                return client
            except ObsError as exc:
                last_error = exc
                self._state = "disconnected"
                self._message = str(exc)
                self._last_error = str(exc)

            if not allow_launch or not cfg.get("auto_launch_obs", True):
                assert last_error is not None
                raise last_error

            executable = self._find_obs(str(cfg.get("obs_path") or ""))
            if executable is None:
                assert last_error is not None
                raise ObsError(
                    f"{last_error}. OBS Studio was not found; install OBS or set "
                    "the OBS executable in Settings."
                ) from last_error
            if not self._launch_obs(executable):
                assert last_error is not None
                raise ObsError(
                    f"{last_error}. Could not launch OBS at {executable}."
                ) from last_error

            timeout = float(cfg.get("obs_launch_timeout_seconds") or 12)
            deadline = self._clock() + timeout
            while self._clock() < deadline:
                self._sleep(0.5)
                try:
                    client = self._new_client(cfg)
                    self._client = client
                    self._state = "connected"
                    self._message = "OBS connected"
                    self._last_error = ""
                    return client
                except ObsError as exc:
                    last_error = exc
            self._state = "disconnected"
            self._message = f"OBS did not become ready: {last_error}"
            self._last_error = self._message
            raise ObsError(self._message) from last_error

    def refresh(self, cfg: dict[str, Any], *, allow_launch: bool = False) -> dict[str, Any]:
        try:
            client = self.ensure_connected(cfg, allow_launch=allow_launch)
        except ObsError as exc:
            with self._lock:
                self._state = "disconnected"
                self._message = str(exc)
                self._last_error = str(exc)
            return self.status()

        try:
            data = client.request("GetReplayBufferState")
        except ObsError as exc:
            with self._lock:
                if not getattr(client, "connected", False):
                    self._client = None
                    self._state = "disconnected"
                    self._message = str(exc)
                else:
                    self._state = "error"
                    self._message = f"Replay Buffer unavailable: {exc}"
                self._last_error = str(exc)
            return self.status()

        active = bool(data.get("outputActive"))
        with self._lock:
            if self._client is client:
                self._state = "running" if active else "connected"
                self._message = (
                    "Replay Buffer is recording"
                    if active
                    else "OBS connected — Replay Buffer stopped"
                )
                self._last_error = ""
        return self.status()

    def start(self, cfg: dict[str, Any]) -> dict[str, Any]:
        client = self.ensure_connected(cfg, allow_launch=True)
        try:
            client.request("StartReplayBuffer")
        except ObsError as exc:
            # StartReplayBuffer can fail if the buffer is already active.
            try:
                data = client.request("GetReplayBufferState")
                if bool(data.get("outputActive")):
                    with self._lock:
                        self._state = "running"
                        self._message = "Replay Buffer is recording"
                        self._last_error = ""
                    return self.status()
            except ObsError:
                pass
            with self._lock:
                self._state = "error" if getattr(client, "connected", False) else "disconnected"
                self._message = str(exc)
                self._last_error = str(exc)
                if not getattr(client, "connected", False):
                    self._client = None
            raise
        with self._lock:
            self._state = "running"
            self._message = "Replay Buffer is recording"
            self._last_error = ""
        return self.status()

    def stop(self, cfg: dict[str, Any]) -> dict[str, Any]:
        client = self.ensure_connected(cfg, allow_launch=False)
        try:
            client.request("StopReplayBuffer")
        except ObsError as exc:
            try:
                data = client.request("GetReplayBufferState")
                if not bool(data.get("outputActive")):
                    with self._lock:
                        self._state = "connected"
                        self._message = "OBS connected — Replay Buffer stopped"
                        self._last_error = ""
                    return self.status()
            except ObsError:
                pass
            with self._lock:
                self._state = "error" if getattr(client, "connected", False) else "disconnected"
                self._message = str(exc)
                self._last_error = str(exc)
            raise
        with self._lock:
            self._state = "connected"
            self._message = "OBS connected — Replay Buffer stopped"
            self._last_error = ""
        return self.status()

    def save(
        self, cfg: dict[str, Any], *, seconds: float | None = None
    ) -> str:
        if seconds is not None:
            try:
                requested = float(seconds)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ObsError(
                    "Save duration must be a positive number of seconds."
                ) from exc
            if requested <= 0 or requested != requested:
                raise ObsError(
                    "Save duration must be a positive number of seconds."
                )
            raise ObsError(
                "Saving only the last N seconds requires the built-in capture "
                "backend; legacy OBS saves the replay buffer length configured "
                "in OBS."
            )
        client = self.ensure_connected(cfg, allow_launch=True)
        try:
            state_data = client.request("GetReplayBufferState")
        except ObsError as exc:
            raise ObsError(f"Could not read OBS Replay Buffer state: {exc}") from exc
        if not bool(state_data.get("outputActive")):
            with self._lock:
                self._state = "connected"
                self._message = "OBS connected — Replay Buffer stopped"
            raise ObsError("OBS Replay Buffer is not running. Click Start Capture first.")

        with self._cond:
            before = self._saved_counter
        try:
            client.request("SaveReplayBuffer")
        except ObsError as exc:
            with self._lock:
                self._state = "error" if getattr(client, "connected", False) else "disconnected"
                self._message = str(exc)
                self._last_error = str(exc)
            raise

        with self._cond:
            deadline = self._clock() + self._save_event_timeout
            while self._saved_counter <= before:
                remaining = deadline - self._clock()
                if remaining <= 0:
                    break
                self._cond.wait(min(remaining, 0.5))
            saved = self._last_saved_path if self._saved_counter > before else ""
            self._state = "running"
            self._message = "Replay Buffer is recording"
            self._last_error = ""
        return saved

    def status(self) -> dict[str, Any]:
        # Lock-free snapshot so status polling/IPC never blocks behind a slow
        # OBS connect/launch held under self._lock on another path.
        client = self._client
        return {
            "state": self._state,
            "message": self._message,
            "connected": bool(
                client is not None and getattr(client, "connected", False)
            ),
            "last_error": self._last_error,
            "last_saved_path": self._last_saved_path,
            "saved_counter": self._saved_counter,
        }

    def disconnect(self) -> None:
        with self._lock:
            client = self._client
            self._client = None
            self._state = "disconnected"
            self._message = "OBS not connected"
        if client is not None:
            try:
                client.disconnect()
            except Exception:
                pass
