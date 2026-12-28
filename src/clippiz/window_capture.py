"""Specific App/Game window capture helpers for niri (Wayland).

On niri, gsr cannot capture an arbitrary Wayland window by window id.  niri's
supported way to capture a single window is its **Dynamic Cast Target**:

1. The portal screen picker offers a special "niri Dynamic Cast Target" entry.
2. After the screencast stream is created, run
   ``niri msg action set-dynamic-cast-window --id <window-id>`` to make the
   dynamic stream show only that window.
3. If the target window closes, niri clears the dynamic target; Clippiz
   detects that and stops capture instead of falling back to Full Screen.

This module wraps niri's JSON IPC (``niri msg --json windows/casts``) and those
dynamic-cast actions. The rest of the app is Arch Linux + niri only; if niri is
not available these functions raise WindowCaptureError with an explanation.
"""

from __future__ import annotations

import json
import shutil
import subprocess
import time
from dataclasses import dataclass
from typing import Any, Optional

DYNAMIC_TARGET_HELP = (
    "Specific App/Game uses niri's Dynamic Cast Target on Wayland. When the "
    "screen picker opens, choose “niri Dynamic Cast Target”; Clippiz then "
    "switches the cast to the selected application window. If anything else "
    "is chosen (or the window closes), capture stops instead of recording the "
    "full screen."
)


class WindowCaptureError(RuntimeError):
    """Raised when niri window listing / dynamic cast control is unavailable."""


@dataclass(frozen=True)
class WindowInfo:
    id: int
    app_id: str
    title: str
    pid: int = 0
    focused: bool = False
    focus_timestamp: int = 0


def _niri_bin() -> str:
    niri = shutil.which("niri")
    if not niri:
        raise WindowCaptureError(
            "Specific App/Game capture requires niri (Wayland) with the niri "
            "IPC command (`niri msg`); choose Full Screen on this session."
        )
    return niri


def _niri_json(args: list[str], timeout: float = 5.0) -> Any:
    niri = _niri_bin()
    try:
        result = subprocess.run(
            [niri, "msg", "--json", *args],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise WindowCaptureError(f"Could not query niri: {exc}") from exc
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or "").strip().splitlines()
        detail = lines[-1] if lines else f"exit code {result.returncode}"
        raise WindowCaptureError(f"niri msg {' '.join(args)} failed: {detail}")
    try:
        return json.loads(result.stdout or "[]")
    except json.JSONDecodeError as exc:
        raise WindowCaptureError("niri returned invalid JSON") from exc


def window_label(info: WindowInfo) -> str:
    app = info.app_id.strip()
    title = info.title.strip()
    if app and title and title.casefold() != app.casefold():
        return f"{app} — {title}"
    return title or app or f"Window {info.id}"


def list_windows(timeout: float = 5.0) -> list[WindowInfo]:
    """Return currently open niri application windows, sorted by app/title."""
    data = _niri_json(["windows"], timeout=timeout)
    if not isinstance(data, list):
        raise WindowCaptureError("niri returned unexpected window data")
    windows: list[WindowInfo] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        try:
            window_id = int(item.get("id"))
        except (TypeError, ValueError):
            continue
        if window_id <= 0:
            continue
        try:
            pid = int(item.get("pid") or 0)
        except (TypeError, ValueError):
            pid = 0
        try:
            focus_timestamp = int(item.get("focus_timestamp") or 0)
        except (TypeError, ValueError):
            focus_timestamp = 0
        windows.append(
            WindowInfo(
                id=window_id,
                app_id=str(item.get("app_id") or "").strip(),
                title=str(item.get("title") or "").strip(),
                pid=pid,
                focused=bool(item.get("is_focused")),
                focus_timestamp=max(0, focus_timestamp),
            )
        )
    windows.sort(
        key=lambda w: (w.app_id.casefold(), w.title.casefold(), w.id)
    )
    return windows


def query_focused_window(
    timeout: float = 1.0,
) -> tuple[Optional[WindowInfo], bool]:
    """Return (focused_window, ok).

    ``ok`` is False when niri could not be queried (missing binary, timeout,
    invalid JSON), distinguishing a failure from a successful empty result.
    """
    try:
        windows = list_windows(timeout=timeout)
    except WindowCaptureError:
        return None, False
    for window in windows:
        if window.focused:
            return window, True
    return None, True


def focused_window(timeout: float = 1.0) -> Optional[WindowInfo]:
    """Return the currently focused niri window, or None if unavailable."""
    window, _ok = query_focused_window(timeout=timeout)
    return window


def resolve_window(
    window_id: int = 0, app_id: str = "", title: str = ""
) -> Optional[WindowInfo]:
    """Resolve a saved target by id first, then unique app_id/title match."""
    windows = list_windows()
    try:
        wanted_id = int(window_id or 0)
    except (TypeError, ValueError):
        wanted_id = 0
    if wanted_id > 0:
        for window in windows:
            if window.id == wanted_id:
                return window
    wanted_app = str(app_id or "").strip().casefold()
    wanted_title = str(title or "").strip().casefold()
    if not wanted_app and not wanted_title:
        return None
    matches: list[WindowInfo] = []
    for window in windows:
        if wanted_app and window.app_id.casefold() != wanted_app:
            continue
        if wanted_title and window.title.casefold() != wanted_title:
            continue
        matches.append(window)
    if len(matches) == 1:
        return matches[0]
    if not matches and wanted_app and wanted_title:
        app_matches = [
            w for w in windows if w.app_id.casefold() == wanted_app
        ]
        if len(app_matches) == 1:
            return app_matches[0]
    return None


def find_window(window_id: int) -> Optional[WindowInfo]:
    """Return the current window with *window_id*, or None if gone."""
    try:
        wanted = int(window_id)
    except (TypeError, ValueError):
        return None
    for window in list_windows():
        if window.id == wanted:
            return window
    return None


def list_casts() -> list[dict[str, Any]]:
    data = _niri_json(["casts"])
    if not isinstance(data, list):
        raise WindowCaptureError("niri returned unexpected screencast data")
    return [cast for cast in data if isinstance(cast, dict)]


def dynamic_casts(casts: Optional[list[dict[str, Any]]] = None) -> list[dict[str, Any]]:
    items = list_casts() if casts is None else casts
    return [cast for cast in items if cast.get("is_dynamic_target") is True]


def cast_target_window_id(target: Any) -> Optional[int]:
    """Extract windows id from niri's CastTarget JSON representation."""
    if isinstance(target, dict):
        for key in ("Window", "window"):
            if key in target:
                value = target[key]
                if isinstance(value, dict):
                    try:
                        return int(value.get("id"))
                    except (TypeError, ValueError):
                        return None
                if isinstance(value, int):
                    return value
        kind = str(target.get("type") or target.get("kind") or "").lower()
        if kind == "window":
            try:
                return int(target.get("id"))
            except (TypeError, ValueError):
                return None
    return None


def bind_dynamic_cast_window(window_id: int) -> tuple[bool, str]:
    """Point niri's Dynamic Cast Target at *window_id* and verify it.

    Never returns success unless niri reports the dynamic cast targeting that
    exact window id; callers must stop capture on failure instead of falling
    back to Full Screen.
    """
    target = find_window(window_id)
    if target is None:
        return (
            False,
            f"Selected application window is no longer available (window #{window_id}); "
            "capture stopped instead of falling back to Full Screen.",
        )
    cast_wait = time.monotonic() + 1.0
    while True:
        try:
            casts = list_casts()
        except WindowCaptureError as exc:
            return False, str(exc)
        if casts or time.monotonic() >= cast_wait:
            break
        time.sleep(0.05)
    if not dynamic_casts(casts):
        return (
            False,
            "The screen picker selection was not niri Dynamic Cast Target. "
            "Choose “niri Dynamic Cast Target” when starting Specific App/Game "
            "capture; capture stopped instead of recording the full screen.",
        )
    niri = _niri_bin()
    try:
        result = subprocess.run(
            [
                niri,
                "msg",
                "action",
                "set-dynamic-cast-window",
                "--id",
                str(target.id),
            ],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        return False, f"Could not target selected window via niri: {exc}"
    if result.returncode != 0:
        lines = (result.stderr or result.stdout or "").strip().splitlines()
        detail = lines[-1] if lines else f"exit code {result.returncode}"
        return False, f"Could not target selected window via niri: {detail}"

    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        try:
            current = list_casts()
        except WindowCaptureError as exc:
            return False, str(exc)
        if any(
            cast_target_window_id(cast.get("target")) == target.id
            for cast in dynamic_casts(current)
        ):
            return True, ""
        time.sleep(0.1)
    return (
        False,
        f"Could not verify niri Dynamic Cast Target is showing "
        f"{window_label(target)}; capture stopped.",
    )
