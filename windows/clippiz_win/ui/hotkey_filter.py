"""Qt native event filter delivering Windows WM_HOTKEY messages."""
from __future__ import annotations

import ctypes
import sys

from PySide6.QtCore import QAbstractNativeEventFilter


class WinHotkeyFilter(QAbstractNativeEventFilter):
    def __init__(self, hotkey_id: int, callback) -> None:
        super().__init__()
        self._hotkey_id = int(hotkey_id)
        self._callback = callback

    def nativeEventFilter(self, eventType, message):  # noqa: N802 (Qt API)
        if sys.platform != "win32":
            return False, 0
        try:
            try:
                type_bytes = bytes(eventType) if eventType else b""
            except Exception:
                type_bytes = b""
            if type_bytes and type_bytes not in (
                b"windows_generic_MSG",
                b"windows_dispatcher_MSG",
            ):
                return False, 0
            import ctypes.wintypes

            msg = ctypes.wintypes.MSG.from_address(int(message))
            if msg.message == 0x0312 and int(msg.wParam) == self._hotkey_id:
                self._callback()
                return True, 0
        except Exception:
            pass
        return False, 0
