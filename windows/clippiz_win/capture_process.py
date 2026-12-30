"""Start Windows capture inside a job that cannot outlive Clippiz."""

from __future__ import annotations

import ctypes
import os
import subprocess
from contextlib import ExitStack
from ctypes import wintypes


class _JobLimits(ctypes.Structure):
    _fields_ = [
        ("process_time", ctypes.c_int64),
        ("job_time", ctypes.c_int64),
        ("flags", wintypes.DWORD),
        ("min_working_set", ctypes.c_size_t),
        ("max_working_set", ctypes.c_size_t),
        ("active_processes", wintypes.DWORD),
        ("affinity", ctypes.c_size_t),
        ("priority", wintypes.DWORD),
        ("scheduling", wintypes.DWORD),
    ]


class _ExtendedJobLimits(ctypes.Structure):
    _fields_ = [
        ("limits", _JobLimits),
        ("io_counters", ctypes.c_uint64 * 6),
        ("memory_limits", ctypes.c_size_t * 4),
    ]


class _StartupInfo(ctypes.Structure):
    _fields_ = [
        ("size", wintypes.DWORD),
        ("reserved", wintypes.LPWSTR),
        ("desktop", wintypes.LPWSTR),
        ("title", wintypes.LPWSTR),
        ("position_and_size", wintypes.DWORD * 7),
        ("flags", wintypes.DWORD),
        ("show_window", wintypes.WORD),
        ("reserved_size", wintypes.WORD),
        ("reserved_data", wintypes.LPVOID),
        ("stdin", wintypes.HANDLE),
        ("stdout", wintypes.HANDLE),
        ("stderr", wintypes.HANDLE),
        ("attributes", wintypes.LPVOID),
    ]


class _ProcessInfo(ctypes.Structure):
    _fields_ = [
        ("process", wintypes.HANDLE),
        ("thread", wintypes.HANDLE),
        ("pid", wintypes.DWORD),
        ("thread_id", wintypes.DWORD),
    ]


class _CaptureProcess:
    def __init__(self, api, process: int, job: int, pid: int) -> None:
        self._api = api
        self._process = process
        self._job = job
        self.pid = pid
        self.returncode: int | None = None

    def _close(self) -> None:
        if self._job:
            self._api.CloseHandle(self._job)
            self._job = 0
        if self._process:
            self._api.CloseHandle(self._process)
            self._process = 0

    def __del__(self) -> None:
        self._close()

    def poll(self) -> int | None:
        if self._process and self._api.WaitForSingleObject(self._process, 0) == 0:
            self.returncode = self._api.GetExitCodeProcess(self._process)
            self._close()
        return self.returncode

    def wait(self, timeout: float) -> int:
        if self._process:
            result = self._api.WaitForSingleObject(self._process, int(timeout * 1000))
            if result != 0:
                raise subprocess.TimeoutExpired("FFmpeg capture", timeout)
            self.returncode = self._api.GetExitCodeProcess(self._process)
            self._close()
        return self.returncode

    def terminate(self) -> None:
        if self._process:
            self._api.TerminateProcess(self._process, 1)

    kill = terminate


def start_capture_process(cmd: list[str], *, cwd: str, stderr) -> _CaptureProcess:
    import msvcrt
    import _winapi

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.argtypes = (wintypes.LPVOID, wintypes.LPCWSTR)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD,
    )
    kernel.InitializeProcThreadAttributeList.argtypes = (
        wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
        ctypes.POINTER(ctypes.c_size_t),
    )
    kernel.UpdateProcThreadAttribute.argtypes = (
        wintypes.LPVOID, wintypes.DWORD, ctypes.c_size_t, wintypes.LPVOID,
        ctypes.c_size_t, wintypes.LPVOID, wintypes.LPVOID,
    )
    kernel.DeleteProcThreadAttributeList.argtypes = (wintypes.LPVOID,)
    kernel.DeleteProcThreadAttributeList.restype = None
    kernel.CreateProcessW.argtypes = (
        wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.LPVOID, wintypes.LPVOID,
        wintypes.BOOL, wintypes.DWORD, wintypes.LPVOID, wintypes.LPCWSTR,
        ctypes.POINTER(_StartupInfo), ctypes.POINTER(_ProcessInfo),
    )
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        limits = _ExtendedJobLimits()
        limits.limits.flags = 0x2000  # JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits)):
            raise ctypes.WinError(ctypes.get_last_error())
        with ExitStack() as cleanup:
            null = cleanup.enter_context(open(os.devnull, "r+b", buffering=0))
            handles = []
            for stream in (null, stderr):
                fd = os.dup(stream.fileno())
                cleanup.callback(os.close, fd)
                handle = msvcrt.get_osfhandle(fd)
                os.set_handle_inheritable(handle, True)
                handles.append(handle)

            size = ctypes.c_size_t()
            kernel.InitializeProcThreadAttributeList(None, 2, 0, ctypes.byref(size))
            attributes = ctypes.create_string_buffer(size.value)
            if not kernel.InitializeProcThreadAttributeList(attributes, 2, 0, ctypes.byref(size)):
                raise ctypes.WinError(ctypes.get_last_error())
            cleanup.callback(kernel.DeleteProcThreadAttributeList, attributes)
            inherited = (wintypes.HANDLE * 2)(*handles)
            jobs = (wintypes.HANDLE * 1)(job)
            # Assign the job during process creation, before FFmpeg can record.
            for attribute, value in ((0x20002, inherited), (0x2000D, jobs)):
                if not kernel.UpdateProcThreadAttribute(
                    attributes, 0, attribute, value, ctypes.sizeof(value), None, None
                ):
                    raise ctypes.WinError(ctypes.get_last_error())

            startup = _StartupInfo()
            startup.size = ctypes.sizeof(startup)
            startup.flags = 0x100  # STARTF_USESTDHANDLES
            startup.stdin, startup.stdout = handles[0], handles[0]
            startup.stderr = handles[1]
            startup.attributes = ctypes.addressof(attributes)
            info = _ProcessInfo()
            command_line = ctypes.create_unicode_buffer(subprocess.list2cmdline(cmd))
            flags = subprocess.CREATE_NO_WINDOW | 0x80000  # EXTENDED_STARTUPINFO_PRESENT
            if not kernel.CreateProcessW(
                cmd[0], command_line, None, None, True, flags,
                None, cwd, ctypes.byref(startup), ctypes.byref(info),
            ):
                raise ctypes.WinError(ctypes.get_last_error())
            _winapi.CloseHandle(info.thread)
            return _CaptureProcess(_winapi, info.process, job, info.pid)
    except BaseException:
        _winapi.CloseHandle(job)
        raise
