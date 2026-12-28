"""Console stream handling for the frozen windowed Windows executable.

PyInstaller's ``--windowed`` build uses the GUI subsystem and may leave
``sys.stdout``/``sys.stderr`` as ``None`` on real Windows. CLI invocations
attach to the parent console (without creating a new console window) and
reopen the standard streams; double-click/GUI launches keep no console.
"""
from __future__ import annotations

import os
import sys
from typing import Callable

ATTACH_PARENT_PROCESS = 0xFFFFFFFF


def cli_needs_console(argv: list[str] | tuple[str, ...] | None) -> bool:
    """Return True when *argv* is a CLI invocation that should show output.

    GUI launches (no args, ``--minimized`` only, or the explicit ``gui``
    subcommand) must never attach to or flash a console.
    """
    tokens = [
        str(token)
        for token in (argv or [])
        if str(token) != "--minimized"
    ]
    if not tokens:
        return False
    if tokens[0] == "gui":
        return False
    return True


def configure_stream_errors() -> None:
    """Make existing text streams tolerant of unencodable Windows characters."""
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        reconfigure = getattr(stream, "reconfigure", None)
        if not callable(reconfigure):
            continue
        try:
            reconfigure(errors="replace")
        except (OSError, ValueError, TypeError):
            pass


def _attach_parent_process() -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.AttachConsole.argtypes = [wintypes.DWORD]
        kernel32.AttachConsole.restype = wintypes.BOOL
        return bool(kernel32.AttachConsole(ATTACH_PARENT_PROCESS))
    except Exception:
        return False


def _console_available() -> bool:
    if os.name != "nt":
        return False
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.GetConsoleWindow.argtypes = []
        kernel32.GetConsoleWindow.restype = wintypes.HWND
        return bool(kernel32.GetConsoleWindow())
    except Exception:
        return False


def _open_console_stream(name: str):
    if name in ("stdout", "stderr"):
        return open(
            "CONOUT$",
            "w",
            encoding="utf-8",
            errors="replace",
            buffering=1,
        )
    return open("CONIN$", "r", encoding="utf-8", errors="replace")


def _open_redirected_stream(name: str):
    """Wrap an inherited redirected stdout/stderr/stdin handle when present."""
    if os.name != "nt":
        return None
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        std_id = {"stdin": 0xFFFFFFF6, "stdout": 0xFFFFFFF5, "stderr": 0xFFFFFFF4}[name]
        kernel32.GetStdHandle.argtypes = [wintypes.DWORD]
        kernel32.GetStdHandle.restype = wintypes.HANDLE
        handle = kernel32.GetStdHandle(std_id)
        if not handle or handle in (-1, 0xFFFFFFFFFFFFFFFF):
            return None
        kernel32.GetFileType.argtypes = [wintypes.HANDLE]
        kernel32.GetFileType.restype = wintypes.DWORD
        if int(kernel32.GetFileType(handle)) == 0:
            return None
        kernel32.GetCurrentProcess.argtypes = []
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        kernel32.DuplicateHandle.argtypes = [
            wintypes.HANDLE,
            wintypes.HANDLE,
            wintypes.HANDLE,
            ctypes.POINTER(wintypes.HANDLE),
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        kernel32.DuplicateHandle.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        current = kernel32.GetCurrentProcess()
        duplicate = wintypes.HANDLE()
        if not kernel32.DuplicateHandle(
            current,
            handle,
            current,
            ctypes.byref(duplicate),
            0,
            False,
            0x00000002,  # DUPLICATE_SAME_ACCESS
        ):
            return None
        flags = os.O_WRONLY if name != "stdin" else os.O_RDONLY
        try:
            fd = msvcrt.open_osfhandle(int(duplicate.value), flags)
        except OSError:
            kernel32.CloseHandle(duplicate)
            return None
        if name == "stdin":
            return os.fdopen(fd, "r", encoding="utf-8", errors="replace")
        return os.fdopen(
            fd, "w", encoding="utf-8", errors="replace", buffering=1
        )
    except Exception:
        return None


def setup_frozen_console(
    argv: list[str] | tuple[str, ...] | None,
    *,
    platform: str | None = None,
    frozen: bool | None = None,
    attach: Callable[[], bool] | None = None,
    console_available: Callable[[], bool] | None = None,
    open_stream: Callable[[str], object] | None = None,
    open_redirected: Callable[[str], object | None] | None = None,
    get_stream: Callable[[str], object | None] | None = None,
    set_stream: Callable[[str, object], None] | None = None,
) -> bool:
    """Attach a frozen Windows CLI process to its parent console if needed.

    Returns True when at least one standard stream was installed. Injected
    callables keep the decision logic testable without native consoles.
    """
    current_platform = os.name if platform is None else str(platform)
    is_frozen = bool(getattr(sys, "frozen", False)) if frozen is None else bool(frozen)
    if current_platform != "nt" or not is_frozen:
        return False
    if not cli_needs_console(argv):
        return False

    getter = get_stream or (lambda name: getattr(sys, name, None))
    setter = set_stream or (lambda name, value: setattr(sys, name, value))

    def needs_stream(name: str) -> bool:
        stream = getter(name)
        if stream is None:
            return True
        try:
            if getattr(stream, "closed", False):
                return True
            stream_name = getattr(stream, "name", "")
            if isinstance(stream_name, str) and stream_name.lower() in (
                "nul",
                "nul:",
                "/dev/null",
            ):
                return True
        except Exception:
            pass
        return False

    if not needs_stream("stdout") and not needs_stream("stderr"):
        return False

    attached = False
    if attach is not None:
        try:
            attached = bool(attach())
        except Exception:
            attached = False
    else:
        attached = _attach_parent_process()

    has_console = attached
    if not has_console:
        probe = console_available or _console_available
        try:
            has_console = bool(probe())
        except Exception:
            has_console = False
    opener = open_stream or _open_console_stream
    if open_redirected is not None:
        redirected_opener = open_redirected
    elif open_stream is not None:
        redirected_opener = None
    else:
        redirected_opener = _open_redirected_stream
    changed = False
    for name in ("stdout", "stderr", "stdin"):
        if not needs_stream(name):
            continue
        stream = None
        if has_console:
            try:
                stream = opener(name)
            except (OSError, ValueError):
                stream = None
        if stream is None and redirected_opener is not None:
            try:
                stream = redirected_opener(name)
            except Exception:
                stream = None
        if stream is not None:
            setter(name, stream)
            changed = True
    return changed
