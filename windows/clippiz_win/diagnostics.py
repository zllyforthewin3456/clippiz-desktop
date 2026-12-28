"""Crash/error logging for the Windows GUI build (which has no console)."""
from __future__ import annotations

import sys
import traceback
from datetime import datetime
from pathlib import Path

from . import paths

ERROR_LOG_FILENAME = "clippiz-error.log"
_MAX_LOG_BYTES = 512 * 1024


def error_log_path() -> Path:
    return paths.data_dir() / ERROR_LOG_FILENAME


def write_error_log(
    context: str,
    detail: str,
    *,
    log_path: Path | None = None,
) -> Path | None:
    """Append a timestamped error record; never raise into the app."""
    target = Path(log_path) if log_path is not None else error_log_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            if target.exists() and target.stat().st_size > _MAX_LOG_BYTES:
                target.write_text("", encoding="utf-8")
        except OSError:
            pass
        stamp = datetime.now().astimezone().isoformat(timespec="seconds")
        entry = f"[{stamp}] {context}\n{str(detail).rstrip()}\n\n"
        with open(target, "a", encoding="utf-8", errors="replace") as handle:
            handle.write(entry)
        return target
    except (OSError, ValueError, TypeError):
        return None


def install_excepthook(previous=None):
    """Install a diagnostic excepthook for otherwise-silent GUI tracebacks."""
    old_hook = sys.excepthook if previous is None else previous

    def _hook(exc_type, exc_value, exc_tb) -> None:
        if issubclass(exc_type, KeyboardInterrupt):
            try:
                old_hook(exc_type, exc_value, exc_tb)
            except Exception:
                pass
            return
        detail = "".join(
            traceback.format_exception(exc_type, exc_value, exc_tb)
        )
        write_error_log("Unhandled exception", detail)
        try:
            old_hook(exc_type, exc_value, exc_tb)
        except Exception:
            pass

    sys.excepthook = _hook
    return old_hook
