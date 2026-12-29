"""Atomic, no-overwrite file moves/renames inside app-owned folders.

Moves use hard-link + unlink on the same filesystem (atomic no-replace), with
an O_EXCL copy fallback for filesystems that reject hard links. Directory
descriptors opened with O_NOFOLLOW prevent symlinked category folders from
redirecting writes outside the clips folder.
"""

from __future__ import annotations

import errno
import os
import stat
from pathlib import Path
from typing import Optional

_LINK_FALLBACK_ERRNOS = {
    errno.EXDEV,
    errno.EPERM,
    errno.EOPNOTSUPP,
    errno.EMLINK,
    errno.ENOSYS,
}


def _validate_regular_source(source: Path) -> None:
    try:
        source_stat = os.lstat(source)
    except OSError as exc:
        raise FileNotFoundError(f"File not found: {source}") from exc
    if stat.S_ISLNK(source_stat.st_mode) or not stat.S_ISREG(source_stat.st_mode):
        raise ValueError(f"Not a regular file: {source}")


def _validate_name(name: str) -> str:
    if (
        not isinstance(name, str)
        or not name
        or name in (".", "..")
        or "/" in name
        or "\\" in name
        or "\x00" in name
        or any(ord(ch) < 32 for ch in name)
    ):
        raise ValueError(f"Invalid destination filename: {name!r}")
    return name


def _copy_exclusive(
    src_fd: int,
    src_name: str,
    dst_fd: int,
    candidate_name: str,
) -> bool:
    """Copy one file into a new destination with O_EXCL; False on collision."""
    try:
        src_file = os.open(
            src_name, os.O_RDONLY | os.O_NOFOLLOW, dir_fd=src_fd
        )
    except OSError:
        return False
    try:
        try:
            dst_file = os.open(
                candidate_name,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                0o600,
                dir_fd=dst_fd,
            )
        except FileExistsError:
            return False
        try:
            while True:
                chunk = os.read(src_file, 1024 * 1024)
                if not chunk:
                    break
                view = memoryview(chunk)
                while view:
                    written = os.write(dst_file, view)
                    if written <= 0:
                        raise OSError("short write while moving clip")
                    view = view[written:]
            os.fsync(dst_file)
        except OSError:
            try:
                os.close(dst_file)
            except OSError:
                pass
            try:
                os.unlink(candidate_name, dir_fd=dst_fd)
            except OSError:
                pass
            raise
        else:
            os.close(dst_file)
        return True
    finally:
        try:
            os.close(src_file)
        except OSError:
            pass


def move_no_replace(
    source: Path | str,
    dest_dir: Path | str,
    filename: Optional[str] = None,
) -> Path:
    """Move *source* into *dest_dir* without overwriting existing entries.

    Collision suffixes use the existing ``name (2).ext`` convention. The
    destination folder is opened with O_NOFOLLOW, so a symlinked category
    folder is rejected instead of redirecting the move.
    """
    source = Path(source)
    dest_dir = Path(dest_dir)
    _validate_regular_source(source)
    target_name = _validate_name(filename if filename is not None else source.name)

    src_fd = os.open(
        source.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    )
    try:
        dst_fd = os.open(
            dest_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        )
        try:
            stem = Path(target_name).stem or "clip"
            suffix = Path(target_name).suffix
            number = 1
            while True:
                candidate_name = (
                    target_name
                    if number == 1
                    else f"{stem} ({number}){suffix}"
                )
                try:
                    os.link(
                        source.name,
                        candidate_name,
                        src_dir_fd=src_fd,
                        dst_dir_fd=dst_fd,
                        follow_symlinks=False,
                    )
                except FileExistsError:
                    number += 1
                    continue
                except OSError as exc:
                    if exc.errno not in _LINK_FALLBACK_ERRNOS:
                        raise
                    if not _copy_exclusive(
                        src_fd, source.name, dst_fd, candidate_name
                    ):
                        number += 1
                        continue
                os.unlink(source.name, dir_fd=src_fd)
                return dest_dir / candidate_name
        finally:
            os.close(dst_fd)
    finally:
        os.close(src_fd)


def rename_no_replace(source: Path | str, new_name: str) -> Path:
    """Rename *source* inside its folder without overwriting an existing entry."""
    source = Path(source)
    _validate_regular_source(source)
    target_name = _validate_name(new_name)
    if target_name == source.name:
        return source
    src_fd = os.open(
        source.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    )
    try:
        try:
            os.link(
                source.name,
                target_name,
                src_dir_fd=src_fd,
                dst_dir_fd=src_fd,
                follow_symlinks=False,
            )
        except FileExistsError as exc:
            raise FileExistsError(target_name) from exc
        except OSError as exc:
            if exc.errno not in _LINK_FALLBACK_ERRNOS:
                raise
            if not _copy_exclusive(src_fd, source.name, src_fd, target_name):
                raise FileExistsError(target_name) from exc
        os.unlink(source.name, dir_fd=src_fd)
        return source.with_name(target_name)
    finally:
        os.close(src_fd)


def copy_no_replace(
    source: Path | str,
    dest_dir: Path | str,
    filename: Optional[str] = None,
) -> Path:
    """Copy a regular file into *dest_dir* without overwriting anything.

    The source is opened with O_NOFOLLOW and the destination uses O_EXCL plus
    the usual ``name (2).ext`` collision suffix; copied files are owner-only.
    """
    source = Path(source)
    dest_dir = Path(dest_dir)
    _validate_regular_source(source)
    target_name = _validate_name(filename if filename is not None else source.name)
    src_fd = -1
    try:
        src_fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW)
        dst_fd = os.open(dest_dir, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        if src_fd >= 0:
            try:
                os.close(src_fd)
            except OSError:
                pass
        raise
    try:
        stem = Path(target_name).stem or "clip"
        suffix = Path(target_name).suffix
        number = 1
        while True:
            candidate = target_name if number == 1 else f"{stem} ({number}){suffix}"
            try:
                out_fd = os.open(
                    candidate,
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                    0o600,
                    dir_fd=dst_fd,
                )
            except FileExistsError:
                number += 1
                continue
            try:
                while True:
                    chunk = os.read(src_fd, 1024 * 1024)
                    if not chunk:
                        break
                    view = memoryview(chunk)
                    while view:
                        written = os.write(out_fd, view)
                        if written <= 0:
                            raise OSError("short write while copying clip")
                        view = view[written:]
                os.fsync(out_fd)
            except Exception:
                try:
                    os.close(out_fd)
                except OSError:
                    pass
                try:
                    os.unlink(candidate, dir_fd=dst_fd)
                except OSError:
                    pass
                raise
            else:
                os.close(out_fd)
            return dest_dir / candidate
    finally:
        for fd in (src_fd, dst_fd):
            try:
                os.close(fd)
            except OSError:
                pass
