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


if __name__ == "__main__":
    unittest.main()
