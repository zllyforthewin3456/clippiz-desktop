"""Clipboard sharing helpers for the Windows Clippiz build.

Windows paste targets receive short-lived MP4 copies with container and stream
metadata removed. Originals are never modified.
"""
from __future__ import annotations

import hashlib
import os
import re
import struct
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Iterable

from . import paths, winutil

SHARE_MAX_FILES = 12
SHARE_MAX_AGE_DAYS = 1 / 24
DEFAULT_CONVERT_TIMEOUT = 180.0
CF_HDROP = 15
GMEM_MOVEABLE = 0x0002

_EXPORT_RE = re.compile(r"Clippiz-([0-9a-f]{24})-([0-9a-f]{16})\.mp4")
_LEGACY_EXPORT_RE = re.compile(r".+-[0-9a-f]{16}\.mp4")


class ShareError(RuntimeError):
    """Raised when a clip cannot be prepared or copied to the clipboard."""


def _share_dir(share_dir: Path | str | None = None) -> Path:
    target = Path(share_dir) if share_dir is not None else paths.cache_dir() / "share"
    target.mkdir(parents=True, exist_ok=True)
    try:
        target.chmod(0o700)
    except OSError:
        pass
    return target


def _source_key(source: Path) -> str:
    path = os.path.normcase(os.path.abspath(source))
    return hashlib.sha256(path.encode("utf-8", "surrogatepass")).hexdigest()[:24]


def _source_version(stat_result: os.stat_result) -> str:
    version = f"{stat_result.st_mtime_ns}:{stat_result.st_size}".encode("ascii")
    return hashlib.sha256(version).hexdigest()[:16]


def prune_share_cache(
    share_dir: Path | str | None = None,
    *,
    keep: Path | None = None,
    max_files: int = SHARE_MAX_FILES,
    max_age_days: float = SHARE_MAX_AGE_DAYS,
    source_paths: Iterable[Path] | None = None,
) -> list[Path]:
    """Remove old/extra converted MP4s; never follows symlinks."""
    folder = Path(share_dir) if share_dir is not None else paths.cache_dir() / "share"
    if folder.is_symlink() or not folder.is_dir():
        return []
    entries: list[tuple[Path, float]] = []
    try:
        children = list(folder.iterdir())
    except OSError:
        return []
    sources = None
    if children and source_paths is not None:
        sources = {_source_key(path): path for path in source_paths}
    for child in children:
        try:
            if child.is_symlink() or not child.is_file():
                continue
            if child.name.startswith(".clippiz-share-") and child.suffix == ".part":
                if time.time() - child.stat().st_mtime > SHARE_MAX_AGE_DAYS * 86400:
                    child.unlink()
                continue
            if child.suffix.lower() != ".mp4":
                continue
            entries.append((child, child.stat().st_mtime))
        except OSError:
            continue
    entries.sort(key=lambda item: item[1], reverse=True)
    now = time.time()
    removed: list[Path] = []
    for index, (entry, mtime) in enumerate(entries):
        if keep is not None and entry.name == Path(keep).name:
            continue
        too_many = index >= max_files
        too_old = max_age_days > 0 and now - mtime > max_age_days * 86400
        export = _EXPORT_RE.fullmatch(entry.name)
        orphan = False
        if sources is not None and export is not None:
            try:
                orphan = _source_version(sources[export[1]].stat()) != export[2]
            except (KeyError, FileNotFoundError):
                orphan = True
            except OSError:
                pass
        legacy = export is None and bool(_LEGACY_EXPORT_RE.fullmatch(entry.name))
        if not (too_many or too_old or orphan or legacy):
            continue
        try:
            entry.unlink()
            removed.append(entry)
        except OSError:
            continue
    return removed


def prepare_mp4_for_paste(
    clip_path: Path | str,
    *,
    share_dir: Path | str | None = None,
    timeout: float = DEFAULT_CONVERT_TIMEOUT,
    run_command: Callable[..., Any] | None = None,
    ffmpeg_finder: Callable[[str], Path | None] | None = None,
) -> Path:
    """Return a clipboard-friendly MP4 path for *clip_path*."""
    source = Path(clip_path)
    try:
        if not source.is_file():
            raise ShareError("Clip file no longer exists")
        source_stat = source.stat()
    except OSError as exc:
        raise ShareError("Clip file is no longer available") from exc
    finder = ffmpeg_finder or winutil.find_ffmpeg_executable
    ffmpeg = finder("")
    if ffmpeg is None:
        raise ShareError(
            "FFmpeg was not found; it is needed to prepare a private share copy."
        )
    folder = _share_dir(share_dir)
    digest = _source_version(source_stat)
    destination = folder / f"Clippiz-{_source_key(source)}-{digest}.mp4"
    try:
        if (
            destination.is_file()
            and not destination.is_symlink()
            and destination.stat().st_size > 0
        ):
            os.utime(destination, None)
            prune_share_cache(folder, keep=destination)
            return destination
    except OSError:
        pass

    fd, tmp_name = tempfile.mkstemp(
        prefix=".clippiz-share-", suffix=".part", dir=str(folder)
    )
    os.close(fd)
    tmp_path: Path | None = Path(tmp_name)
    cmd = [
        str(ffmpeg),
        "-hide_banner",
        "-loglevel",
        "error",
        "-nostdin",
        "-y",
        "-i",
        str(source),
        "-map",
        "0:v:0?",
        "-map",
        "0:a:0?",
        "-map_metadata", "-1",
        "-map_metadata:s", "-1",
        "-map_chapters", "-1",
    ]
    if source.suffix.lower() == ".mp4":
        cmd.extend(["-c", "copy"])
    else:
        cmd.extend([
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "23",
            "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "160k",
        ])
    cmd.extend([
        "-movflags",
        "+faststart",
        "-f",
        "mp4",
        str(tmp_path),
    ])
    runner = run_command or winutil.run_hidden
    try:
        try:
            result = runner(cmd, timeout=max(1.0, float(timeout)))
        except Exception as exc:
            raise ShareError(f"Could not run FFmpeg to convert the clip: {exc}") from exc
        code = int(getattr(result, "returncode", 1))
        if code != 0:
            detail = str(getattr(result, "stderr", "") or "").strip()
            if len(detail) > 300:
                detail = detail[-300:]
            suffix = f": {detail}" if detail else ""
            raise ShareError(f"Could not convert clip to MP4 (exit code {code}){suffix}")
        try:
            size = tmp_path.stat().st_size
        except OSError:
            size = 0
        if size <= 0:
            raise ShareError("FFmpeg did not produce a converted clip.")
        try:
            current = source.stat()
            if (current.st_mtime_ns, current.st_size) != (
                source_stat.st_mtime_ns, source_stat.st_size
            ):
                raise ShareError("The original clip changed while preparing the share copy.")
            os.replace(tmp_path, destination)
        except OSError as exc:
            raise ShareError(f"Could not finalize converted clip: {exc}") from exc
        tmp_path = None
        prune_share_cache(folder, keep=destination)
        return destination
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass


def dropfiles_payload(file_paths: list[Path | str]) -> bytes:
    """Encode a Windows DROPFILES clipboard payload (wide-char CF_HDROP)."""
    paths_list = [Path(item) for item in file_paths]
    if not paths_list:
        raise ValueError("At least one file is required")
    entries = []
    for item in paths_list:
        try:
            resolved = item.resolve()
        except OSError:
            resolved = item
        path_text = str(resolved)
        if "\x00" in path_text:
            raise ValueError("Clipboard paths cannot contain NUL characters")
        entries.append(path_text + "\0")
    wide = ("".join(entries) + "\0").encode("utf-16-le")
    # DROPFILES: DWORD pFiles=20, POINT(0,0), BOOL fNC=0, BOOL fWide=1.
    header = struct.pack("<IiiII", 20, 0, 0, 0, 1)
    return header + wide


def copy_files_to_clipboard(file_paths: list[Path | str], *, hwnd: int) -> None:
    """Put one or more files on the Windows clipboard as CF_HDROP."""
    paths_list = [Path(item) for item in file_paths]
    if not paths_list:
        raise ShareError("No clip selected")
    for item in paths_list:
        if not item.is_file():
            raise ShareError(f"Clip file no longer exists: {item}")
    payload = dropfiles_payload(paths_list)
    if not winutil.IS_WINDOWS:
        raise ShareError("File clipboard sharing is only available on Windows")
    if not hwnd:
        raise ShareError("Could not find the Clippiz window for clipboard sharing.")
    import ctypes
    from ctypes import wintypes

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.OpenClipboard.argtypes = [wintypes.HWND]
    user32.OpenClipboard.restype = wintypes.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wintypes.BOOL
    user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    user32.SetClipboardData.restype = ctypes.c_void_p
    user32.CloseClipboard.argtypes = []
    user32.CloseClipboard.restype = wintypes.BOOL
    kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = ctypes.c_void_p
    kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    kernel32.GlobalUnlock.restype = wintypes.BOOL
    kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    kernel32.GlobalFree.restype = ctypes.c_void_p

    # EmptyClipboard needs a window owner for SetClipboardData to succeed.
    # Retry briefly because other apps can hold the clipboard open.
    opened = False
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        if user32.OpenClipboard(hwnd):
            opened = True
            break
        time.sleep(0.05)
    if not opened:
        raise ShareError("Could not open the Windows clipboard. Try again.")
    try:
        if not user32.EmptyClipboard():
            raise ShareError("Could not clear the Windows clipboard.")
        hglobal = kernel32.GlobalAlloc(GMEM_MOVEABLE, len(payload))
        if not hglobal:
            raise ShareError("Could not allocate clipboard memory.")
        pointer = kernel32.GlobalLock(hglobal)
        if not pointer:
            kernel32.GlobalFree(hglobal)
            raise ShareError("Could not lock clipboard memory.")
        try:
            ctypes.memmove(pointer, payload, len(payload))
        finally:
            kernel32.GlobalUnlock(hglobal)
        if not user32.SetClipboardData(CF_HDROP, hglobal):
            kernel32.GlobalFree(hglobal)
            raise ShareError("Could not place the clip on the Windows clipboard.")
    finally:
        user32.CloseClipboard()
