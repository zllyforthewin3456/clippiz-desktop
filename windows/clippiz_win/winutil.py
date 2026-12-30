"""Small Windows helper functions with graceful non-Windows fallbacks."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

IS_WINDOWS = os.name == "nt" or sys.platform == "win32"


@dataclass(frozen=True)
class ForegroundWindow:
    pid: int
    process_name: str
    title: str


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    process_name: str = ""
    pid: int = 0


_IGNORED_WINDOW_TITLES = frozenset(
    {
        "program manager",
        "default ime",
        "msctfime ui",
    }
)


_IGNORED_FOREGROUND_PROCESSES = frozenset(
    {
        "explorer.exe",
        "shellexperiencehost.exe",
        "searchhost.exe",
        "startmenuexperiencehost.exe",
        "lockapp.exe",
        "textinputhost.exe",
        "applicationframehost.exe",
        "obs64.exe",
        "immersivecontrolpanel.exe",
    }
)


def foreground_window() -> ForegroundWindow | None:
    """Return the current Windows foreground process/title, or None."""
    if not IS_WINDOWS:
        return None
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        user32.GetForegroundWindow.restype = wintypes.HWND
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [
            wintypes.HWND,
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        kernel32.OpenProcess.argtypes = [
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return None
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        length = max(0, int(user32.GetWindowTextLengthW(hwnd)))
        title_buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(hwnd, title_buffer, length + 1)
        title = title_buffer.value.strip()

        process_name = ""
        PROC_QUERY_LIMITED_INFORMATION = 0x1000
        handle = kernel32.OpenProcess(
            PROC_QUERY_LIMITED_INFORMATION, False, int(pid.value)
        )
        if handle:
            try:
                capacity = 1024
                path_buffer = ctypes.create_unicode_buffer(capacity)
                size = wintypes.DWORD(capacity)
                if kernel32.QueryFullProcessImageNameW(
                    handle, 0, path_buffer, ctypes.byref(size)
                ):
                    process_name = Path(path_buffer.value).name
            finally:
                kernel32.CloseHandle(handle)
        return ForegroundWindow(
            pid=int(pid.value), process_name=process_name, title=title
        )
    except Exception:
        return None


def _process_name_for_pid(pid: int) -> str:
    if not IS_WINDOWS or not pid:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        kernel32 = ctypes.windll.kernel32
        kernel32.OpenProcess.argtypes = [
            wintypes.DWORD,
            wintypes.BOOL,
            wintypes.DWORD,
        ]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.QueryFullProcessImageNameW.argtypes = [
            wintypes.HANDLE,
            wintypes.DWORD,
            wintypes.LPWSTR,
            ctypes.POINTER(wintypes.DWORD),
        ]
        kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return ""
        try:
            capacity = 1024
            buffer = ctypes.create_unicode_buffer(capacity)
            size = wintypes.DWORD(capacity)
            if kernel32.QueryFullProcessImageNameW(
                handle, 0, buffer, ctypes.byref(size)
            ):
                return Path(buffer.value).name
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ""
    return ""


def filter_windows(
    windows: list[WindowInfo], *, self_pid: int | None = None
) -> list[WindowInfo]:
    """Remove empty/own/tool/duplicate windows and sort by title."""
    own_pid = os.getpid() if self_pid is None else int(self_pid)
    filtered: list[WindowInfo] = []
    seen: set[int] = set()
    for window in windows:
        try:
            hwnd = int(window.hwnd)
        except (TypeError, ValueError, AttributeError):
            continue
        title = str(getattr(window, "title", "") or "").strip()
        if not hwnd or not title:
            continue
        if title.casefold() in _IGNORED_WINDOW_TITLES:
            continue
        try:
            pid = int(getattr(window, "pid", 0) or 0)
        except (TypeError, ValueError):
            pid = 0
        if own_pid and pid == own_pid:
            continue
        process_name = str(getattr(window, "process_name", "") or "").strip()
        if process_name.casefold() == "clippiz.exe":
            continue
        if hwnd in seen:
            continue
        seen.add(hwnd)
        filtered.append(
            WindowInfo(
                hwnd=hwnd,
                title=title[:512],
                process_name=process_name,
                pid=pid,
            )
        )
    filtered.sort(key=lambda item: (item.title.casefold(), item.hwnd))
    return filtered


def _enumerate_windows_ctypes() -> list[WindowInfo]:
    if not IS_WINDOWS:
        return []
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [
            wintypes.HWND,
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        user32.GetWindowTextW.restype = ctypes.c_int
        user32.GetWindowThreadProcessId.argtypes = [
            wintypes.HWND,
            ctypes.POINTER(wintypes.DWORD),
        ]
        user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetWindowLongW.restype = ctypes.c_long
        enum_proc = ctypes.WINFUNCTYPE(
            wintypes.BOOL, wintypes.HWND, wintypes.LPARAM
        )
        user32.EnumWindows.argtypes = [enum_proc, wintypes.LPARAM]
        user32.EnumWindows.restype = wintypes.BOOL
        results: list[WindowInfo] = []
        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x80

        def callback(hwnd, _lparam):
            try:
                handle = int(hwnd or 0)
                if not handle or not user32.IsWindowVisible(handle):
                    return True
                ex_style = int(user32.GetWindowLongW(handle, GWL_EXSTYLE))
                if ex_style & WS_EX_TOOLWINDOW:
                    return True
                length = max(0, int(user32.GetWindowTextLengthW(handle)))
                if length <= 0:
                    return True
                buffer = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(handle, buffer, length + 1)
                title = buffer.value.strip()
                if not title:
                    return True
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(handle, ctypes.byref(pid))
                pid_value = int(pid.value)
                process_name = _process_name_for_pid(pid_value)
                results.append(
                    WindowInfo(
                        hwnd=handle,
                        title=title,
                        process_name=process_name,
                        pid=pid_value,
                    )
                )
            except Exception:
                pass
            return True

        user32.EnumWindows(enum_proc(callback), 0)
        return results
    except Exception:
        return []


def list_windows(
    *,
    enumerator=None,
    self_pid: int | None = None,
) -> list[WindowInfo]:
    """Enumerate visible top-level windows with non-empty titles."""
    if enumerator is not None:
        try:
            raw = list(enumerator() or [])
        except Exception:
            return []
        return filter_windows(raw, self_pid=self_pid)
    if not IS_WINDOWS:
        return []
    return filter_windows(
        _enumerate_windows_ctypes(), self_pid=self_pid
    )


def is_window_open(hwnd: int, *, is_window=None) -> bool:
    """Return True if *hwnd* still refers to an existing visible window."""
    try:
        handle = int(hwnd)
    except (TypeError, ValueError, OverflowError):
        return False
    if is_window is not None:
        try:
            return bool(is_window(handle))
        except Exception:
            return False
    if not IS_WINDOWS or handle <= 0:
        return False
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.IsWindow.argtypes = [wintypes.HWND]
        user32.IsWindow.restype = wintypes.BOOL
        user32.IsWindowVisible.argtypes = [wintypes.HWND]
        user32.IsWindowVisible.restype = wintypes.BOOL
        return bool(user32.IsWindow(handle) and user32.IsWindowVisible(handle))
    except Exception:
        return False


def window_title_for_hwnd(hwnd: int, *, get_title=None) -> str:
    try:
        handle = int(hwnd)
    except (TypeError, ValueError, OverflowError):
        return ""
    if get_title is not None:
        try:
            return str(get_title(handle) or "").strip()
        except Exception:
            return ""
    if not IS_WINDOWS or handle <= 0:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextLengthW.restype = ctypes.c_int
        user32.GetWindowTextW.argtypes = [
            wintypes.HWND,
            wintypes.LPWSTR,
            ctypes.c_int,
        ]
        user32.GetWindowTextW.restype = ctypes.c_int
        length = max(0, int(user32.GetWindowTextLengthW(handle)))
        if length <= 0:
            return ""
        buffer = ctypes.create_unicode_buffer(length + 1)
        user32.GetWindowTextW(handle, buffer, length + 1)
        return buffer.value.strip()
    except Exception:
        return ""


def window_available(
    hwnd: int,
    title: str,
    *,
    is_window=None,
    get_title=None,
    windows: list[WindowInfo] | None = None,
) -> bool:
    """Check that the configured capture window still exists with its title."""
    expected = str(title or "").strip()
    if not expected:
        return False
    try:
        handle = int(hwnd or 0)
    except (TypeError, ValueError, OverflowError):
        handle = 0
    if windows is not None:
        return any(
            str(item.title or "").strip() == expected
            and (not handle or int(item.hwnd) == handle)
            for item in windows
        )
    if is_window is not None or get_title is not None:
        if handle:
            if is_window is not None and not bool(is_window(handle)):
                return False
            if get_title is not None:
                current = str(get_title(handle) or "").strip()
                if current:
                    return current == expected
        return False
    if not IS_WINDOWS:
        return False
    if handle and is_window_open(handle):
        current = window_title_for_hwnd(handle)
        if current:
            return current == expected
    if handle:
        # If the saved hwnd is stale, still allow a visible window with the
        # exact configured title (gdigrab selects by title).
        try:
            if any(
                item.title.strip() == expected for item in list_windows()
            ):
                return True
        except Exception:
            return False
        return False
    try:
        return any(item.title.strip() == expected for item in list_windows())
    except Exception:
        return False


class ForegroundTracker:
    """Remember the last meaningful foreground app while Clippiz/desktop owns focus."""

    def __init__(self, *, query=None, self_pid: int | None = None) -> None:
        self._query = query or foreground_window
        self._self_pid = os.getpid() if self_pid is None else int(self_pid)
        self._last: ForegroundWindow | None = None

    @property
    def last(self) -> ForegroundWindow | None:
        return self._last

    def observe(self, window: ForegroundWindow | None) -> ForegroundWindow | None:
        if window is None:
            return self._last
        try:
            pid = int(window.pid or 0)
        except (TypeError, ValueError):
            pid = 0
        if pid and pid == self._self_pid:
            return self._last
        process_name = str(window.process_name or "").strip()
        title = str(window.title or "").strip()
        if process_name.casefold() in _IGNORED_FOREGROUND_PROCESSES:
            return self._last
        if not process_name and not title:
            return self._last
        self._last = ForegroundWindow(
            pid=pid, process_name=process_name, title=title
        )
        return self._last

    def poll(self) -> ForegroundWindow | None:
        try:
            window = self._query()
        except Exception:
            window = None
        return self.observe(window)


def hidden_creationflags() -> int:
    if not IS_WINDOWS:
        return 0
    return int(getattr(subprocess, "CREATE_NO_WINDOW", 0))


def run_hidden(
    cmd: list[str],
    *,
    timeout: float = 10.0,
    check: bool = False,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        check=check,
        creationflags=hidden_creationflags(),
    )


def popen_hidden(cmd: list[str], **kwargs) -> subprocess.Popen:
    kwargs.setdefault("stdin", subprocess.DEVNULL)
    kwargs.setdefault("stdout", subprocess.DEVNULL)
    kwargs.setdefault("stderr", subprocess.DEVNULL)
    kwargs.setdefault("creationflags", hidden_creationflags())
    return subprocess.Popen(cmd, **kwargs)


def open_path(path: Path) -> None:
    target = str(path)
    if IS_WINDOWS:
        os.startfile(target)  # type: ignore[attr-defined]
        return
    opener = shutil.which("xdg-open")
    if not opener:
        raise OSError("No file opener available")
    subprocess.Popen(
        [opener, target],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )


def reveal_path(path: Path) -> None:
    """Open a file's folder in Explorer with the file selected (or open folder)."""
    target = Path(path)
    if target.is_file():
        parent = target.parent
    else:
        parent = target if target.is_dir() else target.parent
    if not IS_WINDOWS:
        open_path(parent)
        return
    if parent.exists() and target.exists():
        try:
            subprocess.Popen(
                ["explorer.exe", "/select,", str(target)],
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
            return
        except OSError:
            pass
    os.startfile(str(parent))  # type: ignore[attr-defined]


def find_obs_executable(configured: str = "") -> Path | None:
    """Find obs64.exe from an explicit path, PATH, or common install folders."""
    raw = (configured or "").strip()
    if not raw:
        raw = os.environ.get("CLIPPIZ_OBS_PATH", "").strip()
    if raw:
        candidate = Path(os.path.expandvars(os.path.expanduser(raw)))
        if candidate.is_dir():
            candidate = candidate / "obs64.exe"
        if candidate.is_file():
            return candidate
        return None

    found = shutil.which("obs64") or shutil.which("obs64.exe")
    if found:
        return Path(found)

    roots: list[Path] = []
    for env_name, suffix in (
        ("ProgramFiles", Path("obs-studio") / "bin" / "64bit"),
        ("ProgramFiles(x86)", Path("obs-studio") / "bin" / "64bit"),
        ("LOCALAPPDATA", Path("Programs") / "obs-studio" / "bin" / "64bit"),
    ):
        base = os.environ.get(env_name, "").strip()
        if base:
            roots.append(Path(base) / suffix / "obs64.exe")
    for candidate in roots:
        if candidate.is_file():
            return candidate
    return None


def _bundled_tool_roots() -> list[Path]:
    roots: list[Path] = []
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            roots.append(Path(meipass))
        try:
            roots.append(Path(sys.executable).resolve().parent)
        except OSError:
            pass
    return roots


def find_ffmpeg_executable(configured: str = "") -> Path | None:
    """Find ffmpeg from an explicit path, env var, bundle, PATH, or install."""
    raw = (configured or "").strip()
    if not raw:
        raw = os.environ.get("CLIPPIZ_FFMPEG_PATH", "").strip()
    if raw:
        candidate = Path(os.path.expandvars(os.path.expanduser(raw)))
        if candidate.is_dir():
            for name in ("ffmpeg.exe", "ffmpeg"):
                nested = candidate / name
                if nested.is_file():
                    return nested
            return None
        if candidate.is_file():
            return candidate
        return None

    for root in _bundled_tool_roots():
        for relative in (
            Path("ffmpeg.exe"),
            Path("ffmpeg"),
            Path("tools") / "ffmpeg" / "bin" / "ffmpeg.exe",
        ):
            candidate = root / relative
            if candidate.is_file():
                return candidate

    for name in ("ffmpeg", "ffmpeg.exe"):
        found = shutil.which(name)
        if found:
            return Path(found)

    candidates: list[Path] = []
    local = os.environ.get("LOCALAPPDATA", "").strip()
    if local:
        base = Path(local)
        candidates.append(
            base / "Programs" / "Clippiz" / "tools" / "ffmpeg" / "bin" / "ffmpeg.exe"
        )
        candidates.append(base / "Microsoft" / "WinGet" / "Links" / "ffmpeg.exe")
    for env_name, suffix in (
        ("ProgramFiles", Path("ffmpeg") / "bin" / "ffmpeg.exe"),
        ("ProgramFiles(x86)", Path("ffmpeg") / "bin" / "ffmpeg.exe"),
    ):
        base = os.environ.get(env_name, "").strip()
        if base:
            candidates.append(Path(base) / suffix)
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def find_sibling_tool(ffmpeg_executable: Path | str | None, name: str) -> Path | None:
    """Find another ffmpeg tool (ffprobe/ffplay) next to ffmpeg or on PATH."""
    if ffmpeg_executable:
        ffmpeg = Path(ffmpeg_executable)
        suffix = ".exe" if ffmpeg.suffix.lower() == ".exe" else ""
        sibling = ffmpeg.with_name(name + suffix)
        if sibling.is_file():
            return sibling
    for candidate_name in (name, name + ".exe"):
        found = shutil.which(candidate_name)
        if found:
            return Path(found)
    return None


def parse_dshow_audio_devices(text: str) -> list[str]:
    """Extract DirectShow audio device names from FFmpeg's device listing."""
    devices: list[str] = []
    in_audio = False
    for line in str(text or "").splitlines():
        if "DirectShow video devices" in line:
            in_audio = False
            continue
        if "DirectShow audio devices" in line:
            in_audio = True
            continue
        if not in_audio:
            continue
        payload = line.split("]", 1)[-1].strip()
        if not payload or payload.startswith("Alternative name"):
            continue
        if payload.startswith("dummy:"):
            continue
        if len(payload) >= 2 and payload[0] == '"' and payload[-1] == '"':
            name = payload[1:-1].strip()
            if name and name not in devices:
                devices.append(name)
    return devices


def list_dshow_audio_devices(
    ffmpeg_path: Path | str | None = None,
    *,
    run_command=None,
    timeout: float = 8.0,
) -> list[str]:
    """Ask FFmpeg for the DirectShow audio devices available on Windows."""
    ffmpeg = (
        Path(ffmpeg_path)
        if ffmpeg_path is not None
        else find_ffmpeg_executable()
    )
    if ffmpeg is None:
        return []
    runner = run_command or run_hidden
    try:
        result = runner(
            [
                str(ffmpeg),
                "-hide_banner",
                "-list_devices",
                "true",
                "-f",
                "dshow",
                "-i",
                "dummy",
            ],
            timeout=timeout,
        )
    except Exception:
        return []
    combined = "\n".join(
        part
        for part in (
            str(getattr(result, "stdout", "") or ""),
            str(getattr(result, "stderr", "") or ""),
        )
        if part
    )
    return parse_dshow_audio_devices(combined)


def build_startup_command() -> str:
    """Command line used to launch Clippiz minimized when Windows starts."""
    executable = Path(sys.executable)
    if getattr(sys, "frozen", False):
        return f'"{executable}" --minimized'
    script = Path(__file__).resolve().parents[1] / "run_clippiz.py"
    if IS_WINDOWS:
        pythonw = executable.with_name("pythonw.exe")
        if pythonw.is_file():
            executable = pythonw
    return f'"{executable}" "{script}" --minimized'


def startup_shortcut_paths() -> list[Path]:
    """Legacy Startup-folder launchers created by older installers."""
    appdata = os.environ.get("APPDATA", "").strip()
    if not appdata:
        return []
    startup = (
        Path(appdata)
        / "Microsoft"
        / "Windows"
        / "Start Menu"
        / "Programs"
        / "Startup"
    )
    return [startup / "Clippiz.lnk", startup / "Clippiz Tray.lnk"]


def remove_legacy_startup_shortcuts() -> None:
    for path in startup_shortcut_paths():
        try:
            if path.is_file() or path.is_symlink():
                path.unlink()
        except OSError:
            pass


def read_start_with_windows_command() -> str:
    """Return the current Clippiz HKCU Run value, or '' when absent."""
    if not IS_WINDOWS:
        return ""
    try:
        import winreg  # type: ignore[import-not-found]

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_READ,
        ) as key:
            value, _kind = winreg.QueryValueEx(key, "Clippiz")
            return str(value or "")
    except (FileNotFoundError, OSError):
        return ""


def apply_start_with_windows(enabled: bool, command: str | None = None) -> bool:
    """Enable/disable Clippiz in the current user's Windows Run registry key."""
    if not IS_WINDOWS:
        return False
    import winreg  # type: ignore[import-not-found]

    key_path = r"Software\Microsoft\Windows\CurrentVersion\Run"
    value_name = "Clippiz"
    if enabled:
        cmd = command or build_startup_command()
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE
        ) as key:
            winreg.SetValueEx(key, value_name, 0, winreg.REG_SZ, cmd)
    else:
        try:
            with winreg.OpenKey(
                winreg.HKEY_CURRENT_USER, key_path, 0, winreg.KEY_SET_VALUE
            ) as key:
                winreg.DeleteValue(key, value_name)
        except FileNotFoundError:
            pass
    # Keep one mechanism: drop any Startup-folder shortcuts from older
    # installers both when enabling and disabling (unchecking Settings must
    # remove the installer-created startup entry too).
    remove_legacy_startup_shortcuts()
    return bool(enabled)


def launch_obs(executable: Path | str) -> bool:
    exe = Path(executable)
    if not exe.is_file():
        return False
    cmd = [str(exe), "--minimize-to-tray"]
    kwargs: dict = {"cwd": str(exe.parent)}
    if IS_WINDOWS:
        kwargs["creationflags"] = int(getattr(subprocess, "DETACHED_PROCESS", 0)) | int(
            getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        )
    try:
        subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            **kwargs,
        )
        return True
    except OSError:
        return False
