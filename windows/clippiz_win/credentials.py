"""Protect Windows OBS credentials with the current user's DPAPI key."""

from __future__ import annotations

import base64
import ctypes
from ctypes import wintypes


class _DataBlob(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("data", wintypes.LPVOID)]


def _transform(data: bytes, function: str) -> bytes:
    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.LocalFree.argtypes = (wintypes.HLOCAL,)
    kernel.LocalFree.restype = wintypes.HLOCAL
    transform = getattr(crypt32, function)
    transform.argtypes = (
        ctypes.POINTER(_DataBlob), wintypes.LPVOID, wintypes.LPVOID,
        wintypes.LPVOID, wintypes.LPVOID, wintypes.DWORD, ctypes.POINTER(_DataBlob),
    )
    transform.restype = wintypes.BOOL
    buffer = ctypes.create_string_buffer(data)
    source = _DataBlob(len(data), ctypes.addressof(buffer))
    result = _DataBlob()
    try:
        if not transform(ctypes.byref(source), None, None, None, None, 1, ctypes.byref(result)):
            raise ctypes.WinError(ctypes.get_last_error())
        return ctypes.string_at(result.data, result.size)
    finally:
        ctypes.memset(buffer, 0, ctypes.sizeof(buffer))
        if result.data:
            ctypes.memset(result.data, 0, result.size)
            kernel.LocalFree(result.data)


def protect(password: str) -> str:
    encrypted = _transform(password.encode("utf-8"), "CryptProtectData")
    return base64.b64encode(encrypted).decode("ascii")


def unprotect(encoded: str) -> str:
    encrypted = base64.b64decode(encoded, validate=True)
    return _transform(encrypted, "CryptUnprotectData").decode("utf-8")
