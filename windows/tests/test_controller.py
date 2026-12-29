from __future__ import annotations

import unittest
from pathlib import Path

from clippiz_win.controller import ObsController
from clippiz_win.obs import ObsError


class _FakeClient:
    def __init__(self, cfg, on_event, *, fail_connect=False, active=False) -> None:
        self.cfg = cfg
        self._on_event = on_event
        self.fail_connect = fail_connect
        self.connected = False
        self.active = active
        self.calls: list[str] = []
        self.saved_path = r"C:\Users\test\Videos\Clippiz\Replay.mp4"

    def connect(self) -> None:
        if self.fail_connect:
            raise ObsError("connection refused")
        self.connected = True

    def disconnect(self) -> None:
        self.connected = False

    def request(self, request_type: str, request_data=None, timeout=None):
        self.calls.append(request_type)
        if request_type == "GetReplayBufferState":
            return {"outputActive": self.active}
        if request_type == "StartReplayBuffer":
            self.active = True
            self._on_event("ReplayBufferStateChanged", {"outputActive": True})
            return {}
        if request_type == "StopReplayBuffer":
            self.active = False
            self._on_event("ReplayBufferStateChanged", {"outputActive": False})
            return {}
        if request_type == "SaveReplayBuffer":
            self._on_event("ReplayBufferSaved", {"savedReplayPath": self.saved_path})
            return {}
        raise ObsError(f"unexpected request {request_type}")


def _cfg(**overrides):
    cfg = {
        "obs_host": "127.0.0.1",
        "obs_port": 4455,
        "obs_password": "",
        "auto_launch_obs": False,
        "obs_path": "",
        "obs_launch_timeout_seconds": 3,
    }
    cfg.update(overrides)
    return cfg


class ControllerTests(unittest.TestCase):
    def test_status_is_lock_free_while_connect_holds_lock(self) -> None:
        import threading
        import time

        controller = ObsController(client_factory=lambda cfg, on_event: _FakeClient(cfg, on_event))
        controller.configure(_cfg())
        entered = threading.Event()
        release = threading.Event()

        def hold() -> None:
            with controller._lock:
                entered.set()
                release.wait(2.0)

        worker = threading.Thread(target=hold, daemon=True)
        worker.start()
        self.assertTrue(entered.wait(1.0))
        try:
            started = time.monotonic()
            status = controller.status()
            self.assertIn("state", status)
            self.assertLess(time.monotonic() - started, 0.3)
        finally:
            release.set()
            worker.join(1.0)

    def test_connect_status_start_stop_save(self) -> None:
        clients: list[_FakeClient] = []

        def factory(cfg, on_event):
            client = _FakeClient(cfg, on_event)
            clients.append(client)
            return client

        controller = ObsController(client_factory=factory)
        cfg = _cfg()
        status = controller.refresh(cfg)
        self.assertTrue(status["connected"])
        self.assertEqual(status["state"], "connected")
        self.assertEqual(len(clients), 1)

        status = controller.start(cfg)
        self.assertEqual(status["state"], "running")
        self.assertEqual(clients[0].calls[-1], "StartReplayBuffer")

        saved = controller.save(cfg)
        self.assertEqual(saved, clients[0].saved_path)
        self.assertEqual(controller.status()["saved_counter"], 1)

        status = controller.stop(cfg)
        self.assertEqual(status["state"], "connected")
        self.assertEqual(clients[0].calls[-1], "StopReplayBuffer")

        controller.disconnect()
        self.assertFalse(controller.status()["connected"])

    def test_save_requires_active_replay_buffer(self) -> None:
        controller = ObsController(client_factory=lambda cfg, cb: _FakeClient(cfg, cb))
        with self.assertRaises(ObsError) as ctx:
            controller.save(_cfg())
        self.assertIn("Replay Buffer is not running", str(ctx.exception))
        self.assertEqual(controller.status()["state"], "connected")

    def test_obs_save_with_seconds_reports_unsupported_clearly(self) -> None:
        calls = []

        def factory(cfg, cb):
            client = _FakeClient(cfg, cb)
            calls.append(client)
            return client

        controller = ObsController(client_factory=factory)
        with self.assertRaises(ObsError) as ctx:
            controller.save(_cfg(), seconds=30)
        self.assertIn("built-in capture", str(ctx.exception))
        self.assertIn("legacy OBS", str(ctx.exception))
        self.assertEqual(calls, [])
        with self.assertRaises(ObsError) as ctx:
            controller.save(_cfg(), seconds=0)
        self.assertIn("positive", str(ctx.exception))

    def test_auto_launch_retries_until_connect(self) -> None:
        launched: list[Path] = []
        attempts = {"count": 0}

        def factory(cfg, on_event):
            attempts["count"] += 1
            return _FakeClient(cfg, on_event, fail_connect=attempts["count"] < 3)

        now = {"time": 0.0}

        def fake_sleep(dt: float) -> None:
            now["time"] += dt

        controller = ObsController(
            client_factory=factory,
            find_obs=lambda configured: Path("C:/OBS/obs64.exe"),
            launch_obs=lambda exe: launched.append(Path(exe)) or True,
            clock=lambda: now["time"],
            sleep=fake_sleep,
        )
        status = controller.refresh(_cfg(auto_launch_obs=True), allow_launch=True)
        self.assertEqual(status["state"], "connected")
        self.assertEqual(launched, [Path("C:/OBS/obs64.exe")])
        self.assertEqual(attempts["count"], 3)

    def test_auto_launch_missing_obs_reports_error(self) -> None:
        controller = ObsController(
            client_factory=lambda cfg, cb: _FakeClient(cfg, cb, fail_connect=True),
            find_obs=lambda configured: None,
        )
        status = controller.refresh(_cfg(auto_launch_obs=True), allow_launch=True)
        self.assertEqual(status["state"], "disconnected")
        self.assertIn("connection refused", status["message"])

    def test_configure_change_disconnects_old_client(self) -> None:
        clients: list[_FakeClient] = []

        def factory(cfg, on_event):
            client = _FakeClient(cfg, on_event)
            clients.append(client)
            return client

        controller = ObsController(client_factory=factory)
        controller.refresh(_cfg())
        self.assertTrue(clients[0].connected)
        controller.configure(_cfg(obs_password="new-password"))
        self.assertFalse(clients[0].connected)
        controller.refresh(_cfg(obs_password="new-password"))
        self.assertEqual(len(clients), 2)
        self.assertTrue(clients[1].connected)
        controller.disconnect()

    def test_error_paths_start_stop_refresh_and_disconnect(self) -> None:
        class _FlakyClient(_FakeClient):
            def __init__(self, cfg, cb, *, fail_request=None, disconnect_error=False) -> None:
                super().__init__(cfg, cb)
                self.fail_request = fail_request or set()
                self.active_state = False
                self.disconnect_error = disconnect_error

            def disconnect(self) -> None:
                if self.disconnect_error:
                    raise RuntimeError("disconnect boom")
                super().disconnect()

            def request(self, request_type, request_data=None, timeout=None):
                self.calls.append(request_type)
                if request_type == "GetReplayBufferState":
                    if "GetReplayBufferState" in self.fail_request:
                        raise ObsError("state failed")
                    return {"outputActive": self.active_state}
                if request_type == "StartReplayBuffer":
                    if "StartReplayBuffer" in self.fail_request:
                        self.active_state = True
                        raise ObsError("already active?")
                    self.active_state = True
                    return {}
                if request_type == "StopReplayBuffer":
                    if "StopReplayBuffer" in self.fail_request:
                        self.active_state = False
                        raise ObsError("stop failed")
                    self.active_state = False
                    return {}
                if request_type == "SaveReplayBuffer":
                    if "SaveReplayBuffer" in self.fail_request:
                        raise ObsError("save failed")
                    return {}
                raise ObsError(f"unexpected request {request_type}")

        clients: list[_FlakyClient] = []

        def factory(cfg, cb):
            client = _FlakyClient(cfg, cb, **factory.kwargs)
            clients.append(client)
            return client

        factory.kwargs = {}
        # Refresh state failure while connected -> error state.
        controller = ObsController(client_factory=factory)
        factory.kwargs = {"fail_request": {"GetReplayBufferState"}}
        status = controller.refresh(_cfg())
        self.assertEqual(status["state"], "error")
        self.assertIn("Replay Buffer unavailable", status["message"])
        self.assertTrue(status["connected"])

        # Refresh state failure after connection drops -> disconnected + client cleared.
        class _RefreshDropClient(_FlakyClient):
            def request(self, request_type, request_data=None, timeout=None):
                if request_type == "GetReplayBufferState":
                    self.connected = False
                    raise ObsError("connection lost")
                return super().request(request_type, request_data, timeout)

        dropped_controller = ObsController(
            client_factory=lambda cfg, cb: _RefreshDropClient(cfg, cb)
        )
        status = dropped_controller.refresh(_cfg())
        self.assertEqual(status["state"], "disconnected")
        self.assertFalse(status["connected"])

        # Start fails but state reports already active -> running.
        factory.kwargs = {"fail_request": {"StartReplayBuffer"}}
        controller = ObsController(client_factory=factory)
        status = controller.start(_cfg())
        self.assertEqual(status["state"], "running")

        # Stop fails after report inactive -> connected.
        factory.kwargs = {"fail_request": {"StopReplayBuffer"}}
        controller = ObsController(client_factory=factory)
        controller.start(_cfg())
        status = controller.stop(_cfg())
        self.assertEqual(status["state"], "connected")

        # Start fails with inactive state and connected client -> error + raises.
        class _StartFailConnected(_FlakyClient):
            def request(self, request_type, request_data=None, timeout=None):
                if request_type == "StartReplayBuffer":
                    raise ObsError("cannot start")
                if request_type == "GetReplayBufferState":
                    return {"outputActive": False}
                return super().request(request_type, request_data, timeout)

        controller = ObsController(
            client_factory=lambda cfg, cb: _StartFailConnected(cfg, cb)
        )
        with self.assertRaises(ObsError):
            controller.start(_cfg())
        self.assertEqual(controller.status()["state"], "error")
        self.assertTrue(controller.status()["connected"])

        # Start fails and connection dropped -> client cleared/disconnected.
        class _StartFailDropped(_FlakyClient):
            def request(self, request_type, request_data=None, timeout=None):
                if request_type == "StartReplayBuffer":
                    self.connected = False
                    raise ObsError("gone")
                if request_type == "GetReplayBufferState":
                    raise ObsError("gone2")
                return super().request(request_type, request_data, timeout)

        controller = ObsController(
            client_factory=lambda cfg, cb: _StartFailDropped(cfg, cb)
        )
        with self.assertRaises(ObsError):
            controller.start(_cfg())
        self.assertEqual(controller.status()["state"], "disconnected")
        self.assertFalse(controller.status()["connected"])

        # Stop fails with active state -> raises + error state.
        class _StopFailActive(_FlakyClient):
            def request(self, request_type, request_data=None, timeout=None):
                if request_type == "StopReplayBuffer":
                    raise ObsError("stop boom")
                if request_type == "GetReplayBufferState":
                    return {"outputActive": True}
                return super().request(request_type, request_data, timeout)

        controller = ObsController(
            client_factory=lambda cfg, cb: _StopFailActive(cfg, cb)
        )
        controller.ensure_connected(_cfg())
        with self.assertRaises(ObsError):
            controller.stop(_cfg())
        self.assertEqual(controller.status()["state"], "error")

        # Save requires state request; state failure wraps error.
        factory.kwargs = {"fail_request": {"GetReplayBufferState"}}
        controller = ObsController(client_factory=factory)
        with self.assertRaises(ObsError) as ctx:
            controller.save(_cfg())
        self.assertIn("Could not read OBS Replay Buffer state", str(ctx.exception))

        # Save request failure marks error.
        class _SaveFailClient(_FlakyClient):
            def request(self, request_type, request_data=None, timeout=None):
                if request_type == "GetReplayBufferState":
                    return {"outputActive": True}
                if request_type == "SaveReplayBuffer":
                    raise ObsError("save boom")
                return {}

        controller = ObsController(
            client_factory=lambda cfg, cb: _SaveFailClient(cfg, cb)
        )
        with self.assertRaises(ObsError):
            controller.save(_cfg())
        self.assertEqual(controller.status()["state"], "error")

        # Save timeout (no event) returns empty path.
        class _NoEventSaveClient(_FlakyClient):
            def request(self, request_type, request_data=None, timeout=None):
                if request_type == "GetReplayBufferState":
                    return {"outputActive": True}
                return {}

        now = {"time": 0.0}
        controller = ObsController(
            client_factory=lambda cfg, cb: _NoEventSaveClient(cfg, cb),
            clock=lambda: now["time"],
            sleep=lambda dt: now.update(time=now["time"] + dt),
            save_event_timeout=0.05,
        )
        # Force cond.wait to return quickly by advancing clock in a timer thread
        # or using timeout path: patch _cond.wait to advance clock.
        controller._cond.wait = lambda timeout=None: now.update(time=now["time"] + 1.0)
        self.assertEqual(controller.save(_cfg()), "")
        self.assertEqual(controller.status()["state"], "running")

        # Invalid seconds values.
        controller = ObsController(client_factory=factory)
        for bad in ("bad", float("nan"), -1):
            with self.assertRaises(ObsError):
                controller.save(_cfg(), seconds=bad)

        # Disconnect swallows client errors; configure also ignores old errors.
        client = _FlakyClient(_cfg(), lambda *_: None, disconnect_error=True)
        controller = ObsController(client_factory=lambda cfg, cb: client)
        controller.ensure_connected(_cfg())
        controller.disconnect()
        self.assertFalse(controller.status()["connected"])
        client2 = _FlakyClient(_cfg(), lambda *_: None, disconnect_error=True)
        controller = ObsController(client_factory=lambda cfg, cb: client2)
        controller.ensure_connected(_cfg())
        controller.configure(_cfg(obs_port=4456))


if __name__ == "__main__":
    unittest.main()
