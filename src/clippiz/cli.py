"""Command line entry point for Clippiz.

Examples::

    ./clippiz                 open the clip gallery (GUI)
    ./clippiz daemon          run the capture daemon in the foreground
    ./clippiz start-daemon    start the daemon in the background
    ./clippiz save [seconds]  save the replay buffer via the daemon
    ./clippiz status [--json]
    ./clippiz reload          re-read config and restart capture if needed
    ./clippiz restart         restart capture
    ./clippiz stop-capture    stop recording but keep the daemon running
    ./clippiz start-capture   resume recording after stop-capture
    ./clippiz include-line    print the line to add to niri's config.kdl
    ./clippiz clips           list saved clips
    ./clippiz encoders        list encoders supported by gsr
    ./clippiz doctor          check the environment
"""

from __future__ import annotations

import argparse
import datetime
import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

from . import __version__, autostart, categories, client, clip_meta, config, desktop, favorites, frame, gsr, maintenance, media, merge, niri, paths, player_state, safe_fs, share, theme_config, trash, trim
from .clip_names import normalize_clip_filename

CLIP_EXTENSIONS = (".mp4", ".mkv", ".mov", ".webm")
APP_NAME = "Clippiz"


# ----------------------------------------------------------------- helpers
def _notify(title: str, body: str, urgency: str = "normal") -> None:
    notify = shutil.which("notify-send")
    if not notify:
        return
    try:
        subprocess.Popen(
            [
                notify,
                "-a",
                APP_NAME,
                "-u",
                urgency,
                "-i",
                "media-record-symbolic",
                "-t",
                "4000",
                title,
                body,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
        )
    except OSError:
        pass


def _fmt_uptime(seconds: Any) -> str:
    try:
        total = int(float(seconds or 0))
    except (TypeError, ValueError):
        total = 0
    total = max(0, total)
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


def _fmt_size(num: int) -> str:
    value = float(num)
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if value < 1024 or unit == "TB":
            return f"{int(value)} {unit}" if unit == "B" else f"{value:.1f} {unit}"
        value /= 1024
    return f"{num} B"


def _state_label(state: str) -> str:
    return {
        "running": "Recording",
        "starting": "Starting / waiting for screen picker",
        "error": "Error",
        "stopped": "Stopped",
    }.get(state, state or "unknown")


def _capture_source_label(source: str) -> str:
    try:
        return gsr.capture_source_label({"capture_source": source})
    except Exception:
        return str(source)


def _daemon_status_or_none(timeout: float = 1.5) -> Optional[dict]:
    try:
        return client.daemon_status(timeout=timeout)
    except Exception:
        return None


# ---------------------------------------------------------------- commands
def cmd_gui(args: argparse.Namespace) -> int:
    if getattr(args, "minimized", False):
        # The tray/daemon owns background operation, so a tray-only login does
        # not need a hidden GTK process retaining the whole UI toolkit in RAM.
        if os.environ.get("CLIPPIZ_NO_AUTOSTART", "").lower() in (
            "1",
            "true",
            "yes",
            "on",
        ):
            return 0
        try:
            client.ensure_daemon(wait=10.0, start_capture=False)
        except client.DaemonError as exc:
            print(f"Could not start Clippiz tray service: {exc}", file=sys.stderr)
            return 1
        return 0
    try:
        from . import gallery
    except Exception as exc:  # pragma: no cover - shown to the user
        print(f"Could not load the GUI: {exc}", file=sys.stderr)
        return 1
    return gallery.run()


def cmd_daemon(args: argparse.Namespace) -> int:
    from .daemon import run_daemon_foreground

    return run_daemon_foreground()


def cmd_start_daemon(args: argparse.Namespace) -> int:
    try:
        status = client.ensure_daemon(wait=10.0)
    except client.DaemonError as exc:
        print(f"Could not start daemon: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps(status, indent=2))
    else:
        print(
            f"Daemon running (pid {status.get('gsr_pid') or '?'}): "
            f"{_state_label(status.get('state', ''))} — {status.get('message', '')}"
        )
    return 0


def _read_daemon_pid() -> Optional[int]:
    try:
        return int(paths.DAEMON_PID.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return None


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    # A zombie still answers kill(0); treat it as gone.
    try:
        stat = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8", errors="replace")
        if stat.rsplit(")", 1)[1].split()[0] == "Z":
            return False
    except (OSError, IndexError):
        pass
    return True


def cmd_stop_daemon(args: argparse.Namespace) -> int:
    status = _daemon_status_or_none(timeout=1.0)
    if status is None:
        print("Clippiz daemon is not running")
        return 0
    daemon_pid = _read_daemon_pid()
    try:
        client.request("shutdown", timeout=3.0)
    except client.DaemonUnavailable:
        print("Clippiz daemon is not running")
        return 0
    except client.DaemonError as exc:
        print(f"Could not stop daemon: {exc}", file=sys.stderr)
        return 1
    # Wait for the daemon process itself to exit.  It removes its control
    # socket before giving gsr a grace period to stop, so "socket gone" is not
    # enough: a following start-daemon would race the old flock holder.
    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline:
        sock_gone = _daemon_status_or_none(timeout=0.25) is None
        proc_gone = daemon_pid is None or not _pid_alive(daemon_pid)
        if sock_gone and proc_gone:
            print("Stopped Clippiz daemon.")
            return 0
        time.sleep(0.1)
    print("Stop requested; the daemon is still shutting down (see logs/daemon.log).")
    return 0


def cmd_save(args: argparse.Namespace) -> int:
    seconds: Optional[int] = None
    if args.seconds is not None:
        seconds = args.seconds
    elif args.positional_seconds is not None:
        seconds = args.positional_seconds
    payload: dict[str, Any] = {}
    if seconds is not None:
        if seconds <= 0:
            print("Seconds must be greater than 0", file=sys.stderr)
            return 2
        payload["seconds"] = int(seconds)

    def give_up(msg: str) -> int:
        print(msg, file=sys.stderr)
        _notify("Clippiz", msg, urgency="critical")
        return 1

    try:
        try:
            clip = client.request("save", payload or None, timeout=200.0)
        except client.DaemonUnavailable:
            # Hotkey after login / before the gallery was opened: start the
            # daemon automatically so the hotkey works standalone.
            status = client.ensure_daemon(wait=10.0)
            deadline = time.monotonic() + 40.0
            picker_notice_at = time.monotonic() + 1.0
            notified_picker = False
            while True:
                state = str(status.get("state") or "unknown")
                if state == "running":
                    break
                if state == "error":
                    detail = (
                        status.get("last_error")
                        or status.get("message")
                        or "Capture failed to start"
                    )
                    return give_up(f"Capture is not running: {detail}")
                if (
                    not notified_picker
                    and status.get("capture_source") == "portal"
                    and time.monotonic() >= picker_notice_at
                ):
                    notified_picker = True
                    print(
                        "Waiting for the screen picker — choose a monitor or window…",
                        file=sys.stderr,
                    )
                    _notify(
                        "Clippiz",
                        "Choose a screen in the portal picker to start capture; "
                        "your clip will be saved right after.",
                    )
                if time.monotonic() >= deadline:
                    return give_up(
                        "Timed out waiting for capture to start (no screen was picked "
                        "in the portal dialog)."
                    )
                time.sleep(0.25)
                latest = client.daemon_status(timeout=0.7)
                if latest is not None:
                    status = latest
                else:
                    # Daemon vanished while starting; surface a useful error.
                    return give_up("Capture service stopped while starting")
            clip = client.request("save", payload or None, timeout=200.0)
    except client.DaemonError as exc:
        return give_up(str(exc))
    except Exception as exc:  # defensive: hotkey path should always notify
        return give_up(f"Could not save clip: {exc}")

    path = clip.get("path", "") if isinstance(clip, dict) else ""
    if not path:
        return give_up("Capture service did not return a clip path")
    if not getattr(args, "quiet", False):
        size = clip.get("size")
        print(path)
        if size:
            print(f"Saved {clip.get('filename', Path(path).name)} ({_fmt_size(int(size))})",
                  file=sys.stderr)
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    status = _daemon_status_or_none(timeout=2.0)
    if status is None:
        if getattr(args, "json", False):
            print(json.dumps({"running": False}))
        else:
            print("Clippiz capture daemon is not running")
        return 1
    if getattr(args, "json", False):
        print(json.dumps(status, indent=2))
        return 0
    state = status.get("state", "unknown")
    print(f"State:       {_state_label(state)}" + (
        f" (gsr pid {status.get('gsr_pid')})" if status.get("gsr_pid") else ""
    ))
    if status.get("message"):
        print(f"Details:     {status['message']}")
    if state == "running" and status.get("uptime"):
        print(f"Uptime:      {_fmt_uptime(status.get('uptime'))}")
    if status.get("last_error") and state == "error":
        print(f"Error:       {status['last_error']}")
    if status.get("save_in_progress"):
        print("Saving:      a clip is being saved right now")
    print(f"Buffer:      {status.get('buffer_seconds', '?')} s, {status.get('fps', '?')} fps"
          if status.get("fps") else f"Buffer:      {status.get('buffer_seconds', '?')} s")
    print(f"Capture:     {gsr.capture_mode_label(status)}")
    if status.get("capture_source") == "portal":
        token_state = "saved" if status.get("portal_token_saved") else "not saved yet"
        print(f"Portal token: {token_state}")
    enc = status.get("encoder", "?")
    codec = status.get("codec", "?")
    print(f"Encoding:    {enc} / {codec}")
    if desktop.is_niri_session():
        try:
            connected = bool(niri.status().get("connected"))
        except Exception:
            connected = False
        note = "" if connected else " (add the niri include line once)"
        print(f"Hotkey:      {status.get('hotkey', '?')}{note}")
    else:
        print(f"Hotkey:      bind {desktop.save_shortcut_command()} in your desktop settings")
    if status.get("active_profile"):
        print(f"App profile: {status['active_profile']}")
    last = status.get("last_clip")
    if isinstance(last, dict) and last.get("path"):
        print(f"Last clip:   {last['path']}")
    if status.get("failures_recent"):
        print(f"Crash count: {status['failures_recent']} in the last 2 minutes")
    return 0


def cmd_reload(args: argparse.Namespace) -> int:
    try:
        result = client.request("reload", timeout=20.0)
    except client.DaemonUnavailable:
        # Daemon offline: still refresh config + niri binds on disk so the
        # next start picks them up.
        try:
            cfg = config.load_config()
            if desktop.is_niri_session():
                niri.write_binds(cfg["hotkey"])
            print("Daemon is not running; config will apply on the next start.")
            return 0
        except Exception as exc:
            print(f"Could not reload: {exc}", file=sys.stderr)
            return 1
    except client.DaemonError as exc:
        print(f"Reload failed: {exc}", file=sys.stderr)
        return 1
    changed = result.get("changed") or []
    if result.get("restarted"):
        print("Reloaded; restarting capture for changed: " + ", ".join(changed))
    elif changed and result.get("stopped"):
        print(
            "Reloaded; capture is stopped, so changed settings will apply "
            "when capture starts."
        )
    elif changed:
        print("Reloaded; restarting capture for changed: " + ", ".join(changed))
    else:
        print("Reloaded; nothing affecting capture changed.")
    if result.get("hotkey_file_updated"):
        print("Hotkey file updated: " + str(paths.NIRI_BINDS_FILE))
    return 0


def cmd_restart(args: argparse.Namespace) -> int:
    try:
        client.request("restart", timeout=10.0)
    except client.DaemonUnavailable:
        print("Clippiz daemon is not running", file=sys.stderr)
        return 1
    except client.DaemonError as exc:
        print(f"Restart failed: {exc}", file=sys.stderr)
        return 1
    print("Capture restarting…")
    return 0


def cmd_stop_capture(args: argparse.Namespace) -> int:
    try:
        client.request("stop-capture", timeout=20.0)
    except client.DaemonUnavailable:
        print("Clippiz daemon is not running", file=sys.stderr)
        return 1
    except client.DaemonError as exc:
        print(f"Stop capture failed: {exc}", file=sys.stderr)
        return 1
    print("Capture stopped.")
    return 0


def cmd_start_capture(args: argparse.Namespace) -> int:
    try:
        client.request("restart", timeout=10.0)
    except client.DaemonUnavailable:
        print("Clippiz daemon is not running", file=sys.stderr)
        return 1
    except client.DaemonError as exc:
        print(f"Start capture failed: {exc}", file=sys.stderr)
        return 1
    print("Capture starting…")
    return 0


def cmd_include_line(args: argparse.Namespace) -> int:
    cfg = config.load_config()
    try:
        niri.write_binds(cfg["hotkey"])
    except Exception as exc:
        print(f"Warning: could not write {paths.NIRI_BINDS_FILE}: {exc}", file=sys.stderr)
    print(niri.include_line())
    return 0


def cmd_disable_hotkey(args: argparse.Namespace) -> int:
    try:
        ok, message = niri.remove_include()
    except Exception as exc:
        print(f"Could not disable hotkey: {exc}", file=sys.stderr)
        return 1
    if not ok:
        print(message, file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps({"enabled": False, "message": message}, indent=2))
    else:
        print(message)
    return 0


def cmd_enable_hotkey(args: argparse.Namespace) -> int:
    cfg = config.load_config()
    hotkey = str(cfg.get("hotkey") or "")
    try:
        niri.write_binds(hotkey)
        ok, message = niri.ensure_include()
    except Exception as exc:
        print(f"Could not enable hotkey: {exc}", file=sys.stderr)
        return 1
    if not ok:
        print(message, file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "hotkey": hotkey,
                    "enabled": True,
                    "message": message,
                    "binds_file": str(paths.NIRI_BINDS_FILE),
                },
                indent=2,
            )
        )
    else:
        print(message)
    return 0


def cmd_hotkey_status(args: argparse.Namespace) -> int:
    if not desktop.is_niri_session():
        command = desktop.save_shortcut_command()
        if getattr(args, "json", False):
            print(json.dumps({"connected": None, "command": command}, indent=2))
        else:
            print(f"Create a custom keyboard shortcut in your desktop settings:\n  {command}")
        return 0
    cfg = config.load_config()
    st = niri.status()
    result = {
        "hotkey": cfg.get("hotkey"),
        "include_line": st.get("include_line"),
        "connected": st.get("connected"),
        "binds_file": st.get("binds_file"),
        "niri_config": st.get("niri_config"),
    }
    if getattr(args, "json", False):
        print(json.dumps(result, indent=2))
    else:
        print(f"Hotkey:      {result['hotkey']}")
        print(f"Binds file:  {result['binds_file']}")
        print(f"Included by niri config: {'yes' if result['connected'] else 'no'}")
        if not result["connected"]:
            print("Add this line to your niri config.kdl (then niri reloads automatically):")
            print(f'  {result["include_line"]}')
    return 0


def _list_clip_entries() -> list[tuple[Path, os.stat_result]]:
    """Return regular clip files and their lstat snapshots, newest first.

    Symlinks are ignored both for clip files and category folders, and stats
    are captured once so concurrent deletes/renames cannot crash listing.
    """
    root = paths.CLIPS_DIR
    try:
        if not root.is_dir() or root.is_symlink():
            return []
        entries = list(root.iterdir())
    except OSError:
        return []
    found: list[tuple[Path, os.stat_result]] = []

    def add(path: Path) -> None:
        if path.suffix.lower() not in CLIP_EXTENSIONS:
            return
        try:
            st = os.lstat(path)
        except OSError:
            return
        if stat.S_ISREG(st.st_mode):
            found.append((path, st))

    for entry in entries:
        try:
            st = os.lstat(entry)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            add(entry)
        elif (
            stat.S_ISDIR(st.st_mode)
            and not stat.S_ISLNK(st.st_mode)
            and not entry.name.startswith(".")
        ):
            try:
                children = list(entry.iterdir())
            except OSError:
                continue
            for child in children:
                add(child)
    found.sort(
        key=lambda item: (
            item[1].st_mtime,
            item[0].name.casefold(),
            str(item[0]),
        ),
        reverse=True,
    )
    return found


def _list_clips() -> list[Path]:
    return [path for path, _st in _list_clip_entries()]


def _filter_sort_clip_entries(
    entries: list[tuple[Path, os.stat_result]],
    *,
    category: Optional[str] = None,
    uncategorized: bool = False,
    search: str = "",
    sort_mode: str = "newest",
    limit: Optional[int] = None,
    favorites_only: bool = False,
    recent_days: Optional[float] = None,
    older_than_days: Optional[float] = None,
    min_size_bytes: Optional[int] = None,
    max_size_bytes: Optional[int] = None,
    durations: Optional[dict[tuple[str, int, int], float]] = None,
) -> list[tuple[Path, os.stat_result]]:
    def clip_category(path: Path) -> str:
        return "" if path.parent == paths.CLIPS_DIR else path.parent.name

    result = list(entries)
    if favorites_only:
        fav_keys = favorites.load_favorites()
        result = [(path, st) for path, st in result if favorites.clip_key(path) in fav_keys]
    if recent_days is not None:
        try:
            days = max(0.0, float(recent_days))
        except (TypeError, ValueError):
            days = 0.0
        cutoff = time.time() - days * 86400.0
        result = [(path, st) for path, st in result if st.st_mtime >= cutoff]
    if older_than_days is not None:
        try:
            older_days = max(0.0, float(older_than_days))
        except (TypeError, ValueError):
            older_days = 0.0
        cutoff = time.time() - older_days * 86400.0
        result = [(path, st) for path, st in result if st.st_mtime <= cutoff]
    if min_size_bytes is not None:
        result = [(path, st) for path, st in result if st.st_size >= int(min_size_bytes)]
    if max_size_bytes is not None:
        result = [(path, st) for path, st in result if st.st_size <= int(max_size_bytes)]
    if category is not None:
        needle_cat = category.strip().casefold()
        result = [
            (path, st)
            for path, st in result
            if clip_category(path).casefold() == needle_cat
        ]
    elif uncategorized:
        result = [(path, st) for path, st in result if not clip_category(path)]
    needle = (search or "").strip().casefold()
    if needle:
        result = [
            (path, st)
            for path, st in result
            if needle in path.name.casefold()
            or needle in clip_category(path).casefold()
        ]
    duration_map = clip_meta.load_duration_cache() if durations is None else durations

    def duration_key(item: tuple[Path, os.stat_result]) -> Optional[float]:
        path, st = item
        return duration_map.get((str(path), st.st_mtime_ns, st.st_size))

    if sort_mode == "oldest":
        result.sort(key=lambda item: (item[1].st_mtime, item[0].name.casefold()))
    elif sort_mode == "name_asc":
        result.sort(key=lambda item: (item[0].name.casefold(), item[1].st_mtime))
    elif sort_mode == "name_desc":
        result.sort(
            key=lambda item: (item[0].name.casefold(), item[1].st_mtime),
            reverse=True,
        )
    elif sort_mode == "largest":
        result.sort(
            key=lambda item: (item[1].st_size, item[1].st_mtime, item[0].name.casefold()),
            reverse=True,
        )
    elif sort_mode == "smallest":
        result.sort(
            key=lambda item: (item[1].st_size, -item[1].st_mtime, item[0].name.casefold())
        )
    elif sort_mode == "favorite":
        fav_keys = favorites.load_favorites()

        def favorite_order(item: tuple[Path, os.stat_result]) -> tuple:
            path, st = item
            return (
                0 if favorites.clip_key(path) in fav_keys else 1,
                -st.st_mtime,
                path.name.casefold(),
            )

        result.sort(key=favorite_order)
    elif sort_mode in ("longest", "shortest"):
        def duration_order(item: tuple[Path, os.stat_result]) -> tuple:
            seconds = duration_key(item)
            if seconds is None:
                return (1, 0.0, -item[1].st_mtime, item[0].name.casefold())
            ordered = -seconds if sort_mode == "longest" else seconds
            return (0, ordered, -item[1].st_mtime, item[0].name.casefold())

        result.sort(key=duration_order)
    else:
        result.sort(
            key=lambda item: (item[1].st_mtime, item[0].name.casefold()),
            reverse=True,
        )
    if limit is not None:
        result = result[: max(0, int(limit))]
    return result


def cmd_clips(args: argparse.Namespace) -> int:
    entries = _list_clip_entries()
    clips = _filter_sort_clip_entries(
        entries,
        category=getattr(args, "category", None),
        uncategorized=bool(getattr(args, "uncategorized", False)),
        search=str(getattr(args, "search", "") or ""),
        sort_mode=str(getattr(args, "sort", "newest") or "newest"),
        limit=getattr(args, "limit", None),
        favorites_only=bool(getattr(args, "favorites", False)),
        recent_days=getattr(args, "recent", None),
        older_than_days=getattr(args, "older_than", None),
        min_size_bytes=getattr(args, "min_size", None),
        max_size_bytes=getattr(args, "max_size", None),
        durations=None,
    )
    if getattr(args, "paths", False) and not getattr(args, "json", False):
        for p, _st in clips:
            print(str(p))
        return 0
    duration_map = clip_meta.load_duration_cache()
    if getattr(args, "json", False):
        favorite_keys = favorites.load_favorites()
        out = []
        for p, st in clips:
            category = "" if p.parent == paths.CLIPS_DIR else p.parent.name
            seconds = duration_map.get((str(p), st.st_mtime_ns, st.st_size))
            out.append(
                {
                    "path": str(p),
                    "name": p.name,
                    "category": category,
                    "size": st.st_size,
                    "mtime": st.st_mtime,
                    "duration": seconds,
                    "favorite": favorites.clip_key(p) in favorite_keys,
                }
            )
        print(json.dumps(out, indent=2))
        return 0
    if not clips:
        filtered = any(
            (
                getattr(args, "category", None) is not None,
                bool(getattr(args, "uncategorized", False)),
                bool(getattr(args, "search", "")),
                getattr(args, "limit", None) is not None,
            )
        )
        prefix = "No matching clips in" if filtered else "No clips in"
        print(f"{prefix} {paths.CLIPS_DIR}")
        return 0
    for p, st in clips:
        try:
            when = datetime.datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d %H:%M:%S")
            category = "" if p.parent == paths.CLIPS_DIR else p.parent.name
            display = f"{category}/{p.name}" if category else p.name
            seconds = duration_map.get((str(p), st.st_mtime_ns, st.st_size))
            duration_text = ""
            if seconds is not None and getattr(args, "with_duration", False):
                total = max(0, int(round(float(seconds))))
                mins, secs = divmod(total, 60)
                duration_text = f"{mins}:{secs:02d}  "
            print(f"{when}  {_fmt_size(st.st_size):>10}  {duration_text}{display}")
        except (OSError, ValueError, OverflowError):
            continue
    return 0


def _parse_config_value(raw: str) -> Any:
    text = raw.strip()
    for parser in (json.loads,):
        try:
            return parser(text)
        except (ValueError, TypeError):
            pass
    lowered = text.casefold()
    if lowered in ("true", "yes", "on"):
        return True
    if lowered in ("false", "no", "off"):
        return False
    return raw


def cmd_favorites(args: argparse.Namespace) -> int:
    action = getattr(args, "favorites_action", None) or "list"
    keys = favorites.load_favorites()
    if action == "list":
        pruned = favorites.prune_missing(keys)
        if pruned != keys:
            favorites.save_favorites(pruned)
            keys = pruned
        ordered = sorted(keys, key=str.casefold)
        if getattr(args, "json", False):
            print(json.dumps([str(paths.CLIPS_DIR / key) for key in ordered], indent=2))
        elif not ordered:
            print("No favorite clips")
        else:
            for key in ordered:
                print(str(paths.CLIPS_DIR / key))
        return 0
    if action in ("add", "remove", "toggle"):
        try:
            target = _resolve_play_target(getattr(args, "clip", None))
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        if action == "toggle":
            state, saved = favorites.toggle_favorite(target)
            if not saved:
                print("Could not save favorites", file=sys.stderr)
                return 1
        else:
            key = favorites.clip_key(target)
            if action == "add":
                keys.add(key)
            else:
                keys.discard(key)
            if not favorites.save_favorites(keys):
                print("Could not save favorites", file=sys.stderr)
                return 1
            state = action == "add"
        if getattr(args, "json", False):
            print(json.dumps({"path": str(target), "favorite": state}, indent=2))
        else:
            print(f"{'Added' if state else 'Removed'} favorite: {target}")
        return 0
    print(f"Unknown favorites action: {action}", file=sys.stderr)
    return 2


def cmd_open_folder(args: argparse.Namespace) -> int:
    category = getattr(args, "category", None)
    if category is not None:
        try:
            category = categories.validate_category_name(category)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        folder = paths.CLIPS_DIR / category
        if folder.is_symlink() or not folder.is_dir():
            print(f"Category '{category}' does not exist", file=sys.stderr)
            return 1
    else:
        folder = paths.CLIPS_DIR
    folder.mkdir(parents=True, exist_ok=True)
    opener = shutil.which("xdg-open")
    if not opener:
        print("xdg-open is not installed", file=sys.stderr)
        return 1
    command = [opener, str(folder)]
    if getattr(args, "json", False):
        print(json.dumps({"path": str(folder), "command": command}, indent=2))
    else:
        print(str(folder))
    if not getattr(args, "print_only", False):
        try:
            subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                start_new_session=True,
                close_fds=True,
            )
        except OSError as exc:
            print(f"Could not open folder: {exc}", file=sys.stderr)
            return 1
    return 0


def cmd_theme_status(args: argparse.Namespace) -> int:
    from . import theme as theme_mod

    palette = theme_mod.reload_theme()
    fields = (
        "name",
        "app_name",
        "accent",
        "accent_bright",
        "accent_dark",
        "background",
        "surface",
        "text",
        "icon_path",
        "background_image",
        "manifest_exists",
        "theme_dir",
    )
    payload = {key: palette.get(key) for key in fields}
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
    else:
        for key in fields:
            print(f"{key}={payload[key]}")
    return 0


def cmd_config(args: argparse.Namespace) -> int:
    action = getattr(args, "settings_action", None) or "get"
    cfg = config.load_config()
    if action == "list":
        if getattr(args, "json", False):
            print(json.dumps(cfg, indent=2, sort_keys=True))
        else:
            for key in sorted(cfg):
                value = cfg[key]
                text = json.dumps(value) if isinstance(value, (dict, list)) else str(value)
                print(f"{key}={text}")
        return 0
    if action == "get":
        key = args.key
        if key not in config.DEFAULTS:
            print(f"Unknown config key: {key}", file=sys.stderr)
            return 1
        value = cfg.get(key)
        if getattr(args, "json", False):
            print(json.dumps({"key": key, "value": value}, indent=2))
        elif isinstance(value, (dict, list)):
            print(json.dumps(value))
        else:
            print(value)
        return 0
    if action == "reset":
        if not getattr(args, "yes", False):
            print("Refusing to reset config without --yes", file=sys.stderr)
            return 2
        cfg = config.reset_config()
        if getattr(args, "json", False):
            print(json.dumps(cfg, indent=2, sort_keys=True))
        else:
            print("Reset config to defaults")
        return 0
    if action == "export":
        payload = json.dumps(cfg, indent=2, sort_keys=True) + "\n"
        target = getattr(args, "file", None)
        if target:
            try:
                Path(target).expanduser().write_text(payload, encoding="utf-8")
            except OSError as exc:
                print(f"Could not export config: {exc}", file=sys.stderr)
                return 1
            print(Path(target).expanduser())
        else:
            print(payload, end="")
        return 0
    if action == "diff":
        source = Path(args.file).expanduser()
        try:
            raw = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Could not read config file: {exc}", file=sys.stderr)
            return 1
        if not isinstance(raw, dict):
            print("Config file must contain a JSON object", file=sys.stderr)
            return 1
        other = config.normalize_config(raw)
        changes = []
        for key in sorted(set(cfg) | set(other)):
            old_val = cfg.get(key)
            new_val = other.get(key)
            if old_val != new_val:
                changes.append({"key": key, "current": old_val, "file": new_val})
        if getattr(args, "json", False):
            print(json.dumps({"file": str(source), "changed": changes}, indent=2))
        elif not changes:
            print("No differences")
        else:
            for item in changes:
                print(f"{item['key']}: {item['current']!r} -> {item['file']!r}")
        return 0
    if action == "import":
        source = Path(args.file).expanduser()
        try:
            raw = json.loads(source.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"Could not read config file: {exc}", file=sys.stderr)
            return 1
        if not isinstance(raw, dict):
            print("Config file must contain a JSON object", file=sys.stderr)
            return 1
        try:
            imported = config.save_config(raw)
        except Exception as exc:
            print(f"Could not import config: {exc}", file=sys.stderr)
            return 1
        if getattr(args, "json", False):
            print(json.dumps(imported, indent=2, sort_keys=True))
        else:
            print(f"Imported {len(imported)} settings from {source}")
        return 0
    if action == "set":
        key = args.key
        if key not in config.DEFAULTS:
            print(f"Unknown config key: {key}", file=sys.stderr)
            return 1
        value = _parse_config_value(args.value)
        try:
            updated = config.update_config(**{key: value})
        except Exception as exc:
            print(f"Could not update config: {exc}", file=sys.stderr)
            return 1
        if getattr(args, "json", False):
            print(json.dumps({"key": key, "value": updated.get(key)}, indent=2))
        else:
            print(f"{key}={updated.get(key)}")
        return 0
    print(f"Unknown config action: {action}", file=sys.stderr)
    return 2


def cmd_categories(args: argparse.Namespace) -> int:
    action = getattr(args, "categories_action", None) or "list"
    as_json = bool(getattr(args, "json", False))
    if action == "list":
        names = categories.list_categories()
        counts: dict[str, int] = {name: 0 for name in names}
        sizes: dict[str, int] = {name: 0 for name in names}
        for path, st in _list_clip_entries():
            if path.parent != paths.CLIPS_DIR and path.parent.name in counts:
                counts[path.parent.name] += 1
                sizes[path.parent.name] += int(st.st_size)
        meta = categories.load_category_meta()
        if as_json:
            rows = []
            for name in names:
                color, icon = categories.category_style(meta, name)
                rows.append(
                    {
                        "name": name,
                        "clips": counts[name],
                        "size": sizes[name],
                        "color": color,
                        "icon": icon,
                    }
                )
            print(json.dumps(rows, indent=2))
        elif not names:
            print("No categories")
        else:
            for name in names:
                color, icon = categories.category_style(meta, name)
                print(
                    f"{name}: {counts[name]} clip(s), {_fmt_size(sizes[name])} "
                    f"[{color}/{icon}]"
                )
        return 0
    if action == "create":
        color = getattr(args, "color", None)
        icon = getattr(args, "icon", None)
        try:
            if color:
                if color not in categories.CATEGORY_COLOR_HEX:
                    raise ValueError(f"Unknown category color: {color}")
            if icon:
                if icon not in categories.CATEGORY_ICON_NAMES:
                    raise ValueError(f"Unknown category icon: {icon}")
            name = categories.create_category(args.name)
        except (ValueError, FileExistsError, OSError) as exc:
            print(f"Could not create category: {exc}", file=sys.stderr)
            return 1
        if color or icon:
            try:
                categories.set_category_meta(name, color or "", icon or "")
            except ValueError as exc:
                print(f"Category created, but style failed: {exc}", file=sys.stderr)
                return 1
        if as_json:
            payload_cat: dict[str, Any] = {"created": name}
            if color or icon:
                payload_cat.update({"color": color or "", "icon": icon or ""})
            print(json.dumps(payload_cat, indent=2))
        else:
            print(f"Created category: {name}")
        return 0
    if action == "rename":
        old_clean = args.old
        try:
            old_clean = categories.validate_category_name(args.old)
            renamed = categories.rename_category(old_clean, args.new)
        except (ValueError, FileNotFoundError, FileExistsError, OSError) as exc:
            print(f"Could not rename category: {exc}", file=sys.stderr)
            return 1
        categories.rename_category_meta(old_clean, renamed)
        player_state.remap_prefix_positions(
            paths.CLIPS_DIR / old_clean, paths.CLIPS_DIR / renamed
        )
        fav_keys = favorites.load_favorites()
        prefix = old_clean + "/"
        remapped = set()
        fav_changed = False
        for key in fav_keys:
            if key.startswith(prefix):
                remapped.add(renamed + "/" + key[len(prefix):])
                fav_changed = True
            else:
                remapped.add(key)
        if fav_changed:
            favorites.save_favorites(remapped)
        if as_json:
            print(json.dumps({"old": args.old, "name": renamed}, indent=2))
        else:
            print(f"Renamed category: {args.old} -> {renamed}")
        return 0
    if action == "style":
        color = getattr(args, "color", None)
        icon = getattr(args, "icon", None)
        if not color and not icon:
            print("Specify --color and/or --icon", file=sys.stderr)
            return 2
        try:
            name = categories.validate_category_name(args.name)
            if name not in categories.list_categories():
                raise FileNotFoundError(f"Category '{name}' does not exist")
            current_color, current_icon = categories.category_style(
                categories.load_category_meta(), name
            )
            ok = categories.set_category_meta(
                name,
                color if color is not None else current_color,
                icon if icon is not None else current_icon,
            )
        except (ValueError, FileNotFoundError, OSError) as exc:
            print(f"Could not update category style: {exc}", file=sys.stderr)
            return 1
        if not ok:
            print("Could not save category style", file=sys.stderr)
            return 1
        if as_json:
            print(json.dumps({"name": name, "color": color or current_color, "icon": icon or current_icon}, indent=2))
        else:
            print(f"Updated style for {name}")
        return 0
    if action == "clear-empty":
        removed = categories.prune_empty_categories()
        if removed:
            categories.prune_category_meta()
        if as_json:
            print(json.dumps({"removed": removed}, indent=2))
        else:
            print(f"Removed {len(removed)} empty category folder(s)")
            for name in removed:
                print(f"  {name}")
        return 0
    if action == "delete":
        if not args.yes:
            print("Refusing to delete a category without --yes (clips move to Uncategorized)", file=sys.stderr)
            return 2
        try:
            name_clean = categories.validate_category_name(args.name)
            moved_map = categories.delete_category_with_map(name_clean)
            moved = list(moved_map.values())
        except (ValueError, FileNotFoundError, OSError) as exc:
            print(f"Could not delete category: {exc}", file=sys.stderr)
            return 1
        categories.delete_category_meta(name_clean)
        player_state.remap_positions(moved_map)
        fav_keys = favorites.load_favorites()
        updated_favs = set(fav_keys)
        fav_changed = False
        for old_path, new_path in moved_map.items():
            old_key = f"{name_clean}/{old_path.name}"
            new_key = favorites.clip_key(new_path)
            if old_key in updated_favs:
                updated_favs.discard(old_key)
                updated_favs.add(new_key)
                fav_changed = True
        if fav_changed:
            favorites.save_favorites(updated_favs)
        if as_json:
            print(
                json.dumps(
                    {
                        "deleted": args.name,
                        "moved_to_uncategorized": [str(path) for path in moved],
                    },
                    indent=2,
                )
            )
        else:
            print(f"Deleted category: {args.name} (moved {len(moved)} clip(s) to Uncategorized)")
        return 0
    print(f"Unknown categories action: {action}", file=sys.stderr)
    return 2


def _resolve_play_target(raw: str | None) -> Path:
    if raw:
        candidate = Path(str(raw)).expanduser()
        options = [candidate]
        if not candidate.is_absolute():
            options.append(paths.CLIPS_DIR / candidate)
            if candidate.parent == Path("."):
                # Allow a bare filename from a category folder.
                for match in paths.CLIPS_DIR.glob(f"*/{candidate.name}"):
                    options.append(match)
        for option in options:
            try:
                if option.is_file() and option.suffix.lower() in CLIP_EXTENSIONS:
                    return option
            except OSError:
                continue
        raise FileNotFoundError(f"Clip not found: {raw}")
    clips = _list_clips()
    if not clips:
        raise FileNotFoundError(f"No clips in {paths.CLIPS_DIR}")
    return clips[0]


def cmd_duplicate(args: argparse.Namespace) -> int:
    try:
        source = _resolve_play_target(getattr(args, "clip", None))
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    requested = getattr(args, "name", None) or source.name
    try:
        cleaned = normalize_clip_filename(requested, source.name)
        target = safe_fs.copy_no_replace(source, source.parent, cleaned)
    except (ValueError, FileExistsError, OSError) as exc:
        print(f"Could not duplicate clip: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps({"source": str(source), "path": str(target)}, indent=2))
    else:
        print(str(target))
    return 0


def cmd_merge(args: argparse.Namespace) -> int:
    sources: list[Path] = []
    for raw in args.clips:
        try:
            sources.append(_resolve_play_target(raw))
        except FileNotFoundError as exc:
            print(str(exc), file=sys.stderr)
            return 1
    out_dir = Path(args.output_dir).expanduser() if getattr(args, "output_dir", None) else None
    try:
        result = merge.merge_clips(
            sources,
            output_dir=out_dir,
            output_filename=getattr(args, "output_name", None),
        )
    except merge.MergeError as exc:
        print(f"Could not merge clips: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps({"sources": [str(p) for p in sources], "path": str(result)}, indent=2))
    else:
        print(str(result))
    return 0


def cmd_trim(args: argparse.Namespace) -> int:
    try:
        source = _resolve_play_target(getattr(args, "clip", None))
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    try:
        result = trim.trim_clip(
            source,
            start=float(args.start),
            end=float(args.end),
            output_dir=getattr(args, "output_dir", None),
        )
    except (ValueError, trim.TrimError) as exc:
        print(f"Could not trim clip: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps({"source": str(source), "path": str(result)}, indent=2))
    else:
        print(str(result))
    return 0


def cmd_thumbnail(args: argparse.Namespace) -> int:
    try:
        source = _resolve_play_target(getattr(args, "clip", None))
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    if getattr(args, "output", None):
        dest = Path(args.output).expanduser()
    else:
        dest = source.with_name(f"{source.stem}-thumb.jpg")
    if dest.is_symlink() or dest.is_dir():
        print("Output thumbnail path is not a regular file path", file=sys.stderr)
        return 1
    duration = media.probe_duration(source)
    try:
        result = media.generate_thumbnail(source, dest, duration)
    except Exception as exc:  # noqa: BLE001
        print(f"Could not generate thumbnail: {exc}", file=sys.stderr)
        return 1
    if result is None:
        print("Could not generate thumbnail (ffmpeg missing or decode failed)", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps({"source": str(source), "thumbnail": str(result)}, indent=2))
    else:
        print(str(result))
    return 0


def cmd_frame(args: argparse.Namespace) -> int:
    try:
        source = _resolve_play_target(getattr(args, "clip", None))
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    try:
        result = frame.extract_frame(
            source,
            float(args.position),
            output_dir=getattr(args, "output_dir", None),
        )
    except (ValueError, frame.FrameError) as exc:
        print(f"Could not save frame: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps({"source": str(source), "frame": str(result)}, indent=2))
    else:
        print(str(result))
    return 0


def cmd_move(args: argparse.Namespace) -> int:
    try:
        source = _resolve_play_target(getattr(args, "clip", None))
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    category = args.category.strip() if getattr(args, "category", None) is not None else None
    if category == "":
        category = None
    try:
        target = categories.move_clip(source, category)
    except (ValueError, FileNotFoundError, FileExistsError, OSError) as exc:
        print(f"Could not move clip: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "old_path": str(source),
                    "path": str(target),
                    "category": target.parent.name if target.parent != paths.CLIPS_DIR else "",
                },
                indent=2,
            )
        )
    else:
        print(str(target))
    return 0


def cmd_rename(args: argparse.Namespace) -> int:
    try:
        source = _resolve_play_target(getattr(args, "clip", None))
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    try:
        cleaned = normalize_clip_filename(args.new_name, source.name)
        target = safe_fs.rename_no_replace(source, cleaned)
    except FileExistsError:
        print(f"A clip named '{cleaned}' already exists here", file=sys.stderr)
        return 1
    except (ValueError, OSError) as exc:
        print(f"Could not rename clip: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps({"old_path": str(source), "path": str(target)}, indent=2))
    else:
        print(str(target))
    return 0


def cmd_play(args: argparse.Namespace) -> int:
    try:
        target = _resolve_play_target(getattr(args, "clip", None))
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    command = desktop.external_player_command(
        target,
        target.name,
        loop=bool(getattr(args, "loop", False)),
        muted=bool(getattr(args, "mute", False)),
    )
    if command is None:
        print("No external player found (install ffplay, mpv or xdg-open)", file=sys.stderr)
        return 1
    try:
        subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            close_fds=True,
        )
    except OSError as exc:
        print(f"Could not start player: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps({"path": str(target), "command": command}, indent=2))
    else:
        print(f"Playing: {target}")
    return 0


def cmd_restore_config(args: argparse.Namespace) -> int:
    try:
        cfg = config.restore_backup_config()
    except (FileNotFoundError, ValueError, OSError) as exc:
        print(f"Could not restore config: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps({"restored": True, "config": cfg}, indent=2))
    else:
        print(f"Restored config from {paths.CONFIG_FILE.name}.bak ({len(cfg)} settings)")
    return 0


def cmd_positions(args: argparse.Namespace) -> int:
    action = getattr(args, "positions_action", None) or "list"
    if action == "list":
        positions = player_state.load_positions()
        rows = [
            {"path": key, "seconds": value, "exists": Path(key).is_file()}
            for key, value in sorted(positions.items(), key=lambda item: item[0].casefold())
        ]
        if getattr(args, "json", False):
            print(json.dumps(rows, indent=2))
        elif not rows:
            print("No saved playback positions")
        else:
            for row in rows:
                print(f"{row['seconds']:.1f}s  {row['path']}")
        return 0
    if action == "clear":
        if getattr(args, "all", False):
            if not getattr(args, "yes", False):
                print("Refusing to clear all positions without --yes", file=sys.stderr)
                return 2
            cleared = player_state.clear_all_positions()
            if getattr(args, "json", False):
                print(json.dumps({"cleared": cleared}, indent=2))
            else:
                print(f"Cleared {cleared} saved position(s)")
            return 0
        clip = getattr(args, "clip", None)
        if not clip:
            print("Specify a clip or --all", file=sys.stderr)
            return 2
        try:
            target = _resolve_play_target(clip)
        except FileNotFoundError:
            target = Path(clip).expanduser()
        ok = player_state.clear_position(target)
        if not ok:
            print("Could not clear saved position", file=sys.stderr)
            return 1
        if getattr(args, "json", False):
            print(json.dumps({"path": str(target), "cleared": True}, indent=2))
        else:
            print(f"Cleared saved position: {target}")
        return 0
    print(f"Unknown positions action: {action}", file=sys.stderr)
    return 2


def cmd_autostart(args: argparse.Namespace) -> int:
    action = getattr(args, "autostart_action", None) or "status"
    if action == "status":
        enabled = autostart.is_enabled()
        payload = {"enabled": enabled, "file": str(autostart.autostart_file())}
        if getattr(args, "json", False):
            print(json.dumps(payload, indent=2))
        else:
            print(f"Autostart: {'enabled' if enabled else 'disabled'} ({payload['file']})")
        return 0
    if action in ("on", "off"):
        ok, message = autostart.apply_autostart(action == "on", paths.ENTRYPOINT)
        if not ok:
            print(message, file=sys.stderr)
            return 1
        if getattr(args, "json", False):
            print(json.dumps({"enabled": action == "on", "message": message}, indent=2))
        else:
            print(message)
        return 0
    print(f"Unknown autostart action: {action}", file=sys.stderr)
    return 2


def build_catalog() -> dict[str, Any]:
    duration_map = clip_meta.load_duration_cache()
    favorite_keys = favorites.load_favorites()
    clips = []
    for path, st in _list_clip_entries():
        category = "" if path.parent == paths.CLIPS_DIR else path.parent.name
        clips.append(
            {
                "path": str(path),
                "name": path.name,
                "category": category,
                "size": st.st_size,
                "mtime": st.st_mtime,
                "duration": duration_map.get((str(path), st.st_mtime_ns, st.st_size)),
                "favorite": favorites.clip_key(path) in favorite_keys,
            }
        )
    return {
        "version": __version__,
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "stats": _library_stats(),
        "categories": categories.list_categories(),
        "category_meta": categories.load_category_meta(),
        "clips": clips,
    }


def cmd_duplicates(args: argparse.Namespace) -> int:
    import hashlib

    by_size: dict[int, list[tuple[Path, os.stat_result]]] = {}
    for path, st in _list_clip_entries():
        if st.st_size <= 0:
            continue
        by_size.setdefault(int(st.st_size), []).append((path, st))
    groups: list[dict[str, Any]] = []
    for size, items in by_size.items():
        if len(items) < 2:
            continue
        by_hash: dict[str, list[Path]] = {}
        for path, _st in items:
            digest = hashlib.sha256()
            try:
                with open(path, "rb") as fh:
                    for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                        digest.update(chunk)
            except OSError:
                continue
            by_hash.setdefault(digest.hexdigest(), []).append(path)
        for digest, paths in by_hash.items():
            if len(paths) >= 2:
                groups.append(
                    {
                        "sha256": digest,
                        "size": size,
                        "paths": [str(path) for path in sorted(paths)],
                    }
                )
    groups.sort(key=lambda item: (-len(item["paths"]), item["paths"][0]))
    if getattr(args, "json", False):
        print(json.dumps({"groups": groups}, indent=2))
    elif not groups:
        print("No duplicate clips found")
    else:
        for group in groups:
            print(f"{len(group['paths'])} duplicates ({_fmt_size(int(group['size']))}):")
            for path in group["paths"]:
                print(f"  {path}")
    return 0


def cmd_export_catalog(args: argparse.Namespace) -> int:
    catalog = build_catalog()
    text = json.dumps(catalog, indent=2) + "\n"
    target = getattr(args, "file", None)
    if target:
        path = Path(target).expanduser()
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
        except OSError as exc:
            print(f"Could not write catalog: {exc}", file=sys.stderr)
            return 1
        print(str(path))
    else:
        print(text, end="")
    return 0


def cmd_clip_info(args: argparse.Namespace) -> int:
    try:
        target = _resolve_play_target(getattr(args, "clip", None))
    except FileNotFoundError as exc:
        print(str(exc), file=sys.stderr)
        return 1
    try:
        st = target.stat()
    except OSError as exc:
        print(f"Could not read clip: {exc}", file=sys.stderr)
        return 1
    category = "" if target.parent == paths.CLIPS_DIR else target.parent.name
    durations = clip_meta.load_duration_cache()
    info = {
        "path": str(target),
        "name": target.name,
        "category": category,
        "size": st.st_size,
        "mtime": st.st_mtime,
        "duration": durations.get((str(target), st.st_mtime_ns, st.st_size)),
        "favorite": favorites.clip_key(target) in favorites.load_favorites(),
        "resume_seconds": player_state.get_position(target),
    }
    if getattr(args, "hash", False):
        import hashlib
        digest = hashlib.sha256()
        try:
            with open(target, "rb") as fh:
                for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                    digest.update(chunk)
            info["sha256"] = digest.hexdigest()
        except OSError as exc:
            print(f"Could not hash clip: {exc}", file=sys.stderr)
            return 1
    if getattr(args, "json", False):
        print(json.dumps(info, indent=2))
    else:
        print(f"Path:       {info['path']}")
        print(f"Category:   {info['category'] or 'Uncategorized'}")
        print(f"Size:       {_fmt_size(int(info['size']))}")
        print(f"Modified:   {datetime.datetime.fromtimestamp(info['mtime']).strftime('%Y-%m-%d %H:%M:%S')}")
        if info["duration"] is not None:
            print(f"Duration:   {info['duration']:.2f}s")
        print(f"Favorite:   {'yes' if info['favorite'] else 'no'}")
        print(f"Resume:     {info['resume_seconds']:.2f}s")
        if "sha256" in info:
            print(f"SHA-256:    {info['sha256']}")
    return 0


def cmd_export_clips(args: argparse.Namespace) -> int:
    dest = Path(args.destination).expanduser()
    if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
        print("Destination must be a regular directory", file=sys.stderr)
        return 2
    try:
        dest.mkdir(parents=True, exist_ok=True)
    except OSError as exc:
        print(f"Could not create destination: {exc}", file=sys.stderr)
        return 1
    durations = clip_meta.load_duration_cache()
    fav_keys = favorites.load_favorites()
    exported: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for raw in args.clips:
        try:
            source = _resolve_play_target(raw)
            target = safe_fs.copy_no_replace(source, dest)
        except (FileNotFoundError, OSError, ValueError) as exc:
            errors.append({"source": str(raw), "error": str(exc)})
            continue
        try:
            st = source.stat()
        except OSError:
            st = None
        category = "" if source.parent == paths.CLIPS_DIR else source.parent.name
        exported.append(
            {
                "source": str(source),
                "destination": str(target),
                "category": category,
                "size": target.stat().st_size,
                "mtime": st.st_mtime if st is not None else 0.0,
                "duration": durations.get(
                    (str(source), st.st_mtime_ns, st.st_size)
                ) if st is not None else None,
                "favorite": favorites.clip_key(source) in fav_keys,
            }
        )
    manifest = {
        "exported_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "clips": exported,
        "errors": errors,
    }
    manifest_path = dest / "clippiz-export.json"
    try:
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"Could not write export manifest: {exc}", file=sys.stderr)
        return 1
    if getattr(args, "json", False):
        print(json.dumps(manifest, indent=2))
    else:
        for item in exported:
            print(f"Exported: {item['source']} -> {item['destination']}")
        for item in errors:
            print(f"Failed {item['source']}: {item['error']}", file=sys.stderr)
        print(f"Manifest: {manifest_path}")
    return 1 if errors else 0


def cmd_share(args: argparse.Namespace) -> int:
    raw_clips = getattr(args, "clips", None) or []
    results: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for raw in raw_clips:
        try:
            source = _resolve_play_target(raw)
            prepared = share.prepare_mp4_for_paste(source)
        except FileNotFoundError as exc:
            errors.append({"source": str(raw), "error": str(exc)})
            continue
        except share.ShareError as exc:
            errors.append({"source": str(raw), "error": str(exc)})
            continue
        results.append(
            {
                "source": str(source),
                "path": str(prepared),
                "converted": prepared != source,
            }
        )
    if getattr(args, "json", False):
        if len(raw_clips) == 1 and len(results) == 1:
            print(json.dumps(results[0], indent=2))
        elif len(raw_clips) == 1 and errors:
            print(json.dumps({"error": errors[0]["error"]}, indent=2))
        else:
            print(json.dumps({"items": results, "errors": errors}, indent=2))
    else:
        for item in results:
            print(item["path"])
        for item in errors:
            print(f"Could not prepare {item['source']}: {item['error']}", file=sys.stderr)
    return 1 if errors else 0


def cmd_trash(args: argparse.Namespace) -> int:
    action = getattr(args, "trash_action", None) or "list"
    as_json = bool(getattr(args, "json", False))
    if action == "list":
        entries = trash.list_trash()
        if as_json:
            print(json.dumps(entries, indent=2))
        elif not entries:
            print("Trash is empty")
        else:
            for entry in entries:
                print(f"{entry['id']}  {entry['original']}  ({_fmt_size(int(entry.get('size') or 0))})")
        return 0
    if action == "restore":
        restored = trash.restore_trash_entry(args.id)
        if restored is None:
            print(f"Could not restore trash entry: {args.id}", file=sys.stderr)
            return 1
        if as_json:
            print(json.dumps({"restored": str(restored)}, indent=2))
        else:
            print(f"Restored: {restored}")
        return 0
    if action == "empty":
        if not getattr(args, "yes", False):
            print("Refusing to empty trash without --yes", file=sys.stderr)
            return 2
        removed = trash.empty_trash()
        if as_json:
            print(json.dumps({"removed": removed}, indent=2))
        else:
            print(f"Removed {removed} clip(s) from trash")
        return 0
    if action == "prune":
        if not getattr(args, "yes", False):
            print("Refusing to prune trash without --yes", file=sys.stderr)
            return 2
        removed = trash.prune_trash(float(args.days))
        if as_json:
            print(json.dumps({"days": float(args.days), "removed": removed}, indent=2))
        else:
            print(f"Pruned {removed} trash clip(s) older than {args.days} day(s)")
        return 0
    print(f"Unknown trash action: {action}", file=sys.stderr)
    return 2


def cmd_retention(args: argparse.Namespace) -> int:
    cfg = config.load_config()
    candidates = maintenance.preview_retention(cfg)
    applied: list[Path] = []
    if getattr(args, "apply", False):
        applied = maintenance.enforce_retention(cfg)
    payload = {
        "retention_days": int(cfg.get("retention_days") or 0),
        "max_clips": int(cfg.get("max_clips") or 0),
        "would_delete": [str(path) for path in candidates],
        "deleted": [str(path) for path in applied],
    }
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
    else:
        print(
            f"Policy: keep {payload['retention_days']} days, max {payload['max_clips']} clips"
        )
        for path in payload["deleted"]:
            print(f"Deleted: {path}")
        for path in payload["would_delete"]:
            if path not in payload["deleted"]:
                print(f"Would delete: {path}")
        if not payload["would_delete"] and not payload["deleted"]:
            print("No clips match retention rules")
    return 0


def cmd_cleanup(args: argparse.Namespace) -> int:
    """Run safe housekeeping: stale temp files, share cache, metadata, positions."""
    payload = maintenance.safe_cleanup(trash_days=float(getattr(args, "trash_days", 30.0)))
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
        return 0
    print(f"Removed stale temp files: {len(payload['temp_files'])}")
    print(f"Removed stale share cache files: {len(payload['share_cache'])}")
    print(f"Pruned expired trash clips: {payload['trash_expired']}")
    print(f"Pruned category styles: {len(payload['category_styles'])}")
    print(f"Removed empty categories: {len(payload['empty_categories'])}")
    print(f"Pruned player positions: {len(payload['player_positions'])}")
    print(f"Pruned duration cache entries: {payload['duration_entries']}")
    print(f"Pruned orphan thumbnails: {payload['thumbnails']}")
    print(f"Pruned favorites: {len(payload['favorites'])}")
    print(f"Total removed: {payload.get('total_removed', 0)}")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    category = getattr(args, "category", None)
    if category is not None:
        try:
            category = categories.validate_category_name(category)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 2
        folder = paths.CLIPS_DIR / category
        if folder.is_symlink() or not folder.is_dir():
            print(f"Category '{category}' does not exist", file=sys.stderr)
            return 1
    sources: list[Path] = []
    for raw in (getattr(args, "files", None) or []):
        candidate = Path(raw).expanduser()
        if candidate.is_symlink():
            sources.append(candidate)
        elif candidate.is_dir():
            try:
                children = sorted(
                    (
                        child
                        for child in candidate.iterdir()
                        if child.is_file()
                        and not child.is_symlink()
                        and child.suffix.lower() in CLIP_EXTENSIONS
                    ),
                    key=lambda item: item.name.casefold(),
                )
            except OSError as exc:
                print(f"Could not read folder {candidate}: {exc}", file=sys.stderr)
                return 1
            sources.extend(children)
        else:
            sources.append(candidate)
    if not sources:
        print("No files to import", file=sys.stderr)
        return 2
    imported: list[Path] = []
    errors: list[dict[str, str]] = []
    for source in sources:
        try:
            imported.append(
                categories.import_clip(
                    source,
                    category,
                    move=bool(getattr(args, "move", False)),
                )
            )
        except (ValueError, FileNotFoundError, FileExistsError, OSError) as exc:
            errors.append({"source": str(source), "error": str(exc)})
    if getattr(args, "json", False):
        print(
            json.dumps(
                {
                    "imported": [str(path) for path in imported],
                    "errors": errors,
                },
                indent=2,
            )
        )
    else:
        for path in imported:
            print(f"Imported: {path}")
        for item in errors:
            print(f"Could not import {item['source']}: {item['error']}", file=sys.stderr)
    return 1 if errors else 0


def _library_stats(now: Optional[float] = None) -> dict[str, Any]:
    entries = _list_clip_entries()
    current = time.time() if now is None else float(now)
    cutoff = current - 7 * 86400
    categories: dict[str, int] = {}
    category_sizes: dict[str, int] = {}
    total_size = 0
    recent = 0
    oldest: Optional[float] = None
    newest: Optional[float] = None
    uncategorized = 0
    favorite_keys = favorites.load_favorites()
    favorite_count = 0
    largest_name = ""
    largest_size = 0
    durations = clip_meta.load_duration_cache()
    total_duration = 0.0
    duration_known = 0
    for path, st in entries:
        size = int(st.st_size)
        total_size += size
        category = "" if path.parent == paths.CLIPS_DIR else path.parent.name
        if category:
            categories[category] = categories.get(category, 0) + 1
            category_sizes[category] = category_sizes.get(category, 0) + size
        else:
            uncategorized += 1
        if favorites.clip_key(path) in favorite_keys:
            favorite_count += 1
        if size > largest_size:
            largest_size = size
            largest_name = path.name
        if st.st_mtime >= cutoff:
            recent += 1
        if oldest is None or st.st_mtime < oldest:
            oldest = st.st_mtime
        if newest is None or st.st_mtime > newest:
            newest = st.st_mtime
        duration = durations.get((str(path), st.st_mtime_ns, st.st_size))
        if duration is not None:
            total_duration += float(duration)
            duration_known += 1
    trash_entries = trash.list_trash()
    trash_size = sum(int(item.get("size") or 0) for item in trash_entries)

    def cache_summary(folder: Path, suffix: str) -> tuple[int, int]:
        try:
            items = [
                p for p in folder.iterdir()
                if p.is_file() and not p.is_symlink() and p.suffix.lower() == suffix
            ]
            return len(items), sum(p.stat().st_size for p in items)
        except OSError:
            return 0, 0

    thumb_files, thumb_size = cache_summary(paths.THUMB_DIR, ".jpg")
    share_files, share_size = cache_summary(paths.CACHE_DIR / "share", ".mp4")
    disk_usage = maintenance.disk_space()
    free_bytes = int(disk_usage.free) if disk_usage is not None else -1
    total_bytes = int(disk_usage.total) if disk_usage is not None else -1
    return {
        "disk_free_bytes": free_bytes,
        "disk_total_bytes": total_bytes,
        "root": str(paths.CLIPS_DIR),
        "total_clips": len(entries),
        "trash_clips": len(trash_entries),
        "trash_size": trash_size,
        "thumbnail_files": thumb_files,
        "thumbnail_size": thumb_size,
        "share_cache_files": share_files,
        "share_cache_size": share_size,
        "total_size": total_size,
        "uncategorized": uncategorized,
        "categories": dict(sorted(categories.items(), key=lambda item: item[0].casefold())),
        "category_sizes": dict(sorted(category_sizes.items(), key=lambda item: item[0].casefold())),
        "recent_7d": recent,
        "favorites": favorite_count,
        "largest_clip": largest_name,
        "largest_size": largest_size,
        "duration_known": duration_known,
        "total_duration": round(total_duration, 3),
        "oldest_mtime": oldest,
        "newest_mtime": newest,
    }


def cmd_stats(args: argparse.Namespace) -> int:
    stats = _library_stats()
    if getattr(args, "json", False):
        print(json.dumps(stats, indent=2))
        return 0
    print(f"Library:     {stats['root']}")
    print(f"Clips:       {stats['total_clips']}")
    print(f"Total size:  {_fmt_size(int(stats['total_size']))}")
    if stats.get("disk_free_bytes", -1) >= 0:
        print(f"Disk free:   {_fmt_size(int(stats['disk_free_bytes']))}")
    print(f"Last 7 days: {stats['recent_7d']}")
    print(f"Favorites:   {stats['favorites']}")
    print(f"Uncategorized: {stats['uncategorized']}")
    if stats.get("trash_clips"):
        print(f"Trash:       {stats['trash_clips']} clips · {_fmt_size(int(stats['trash_size']))}")
    if stats.get("thumbnail_files"):
        print(f"Thumbnails:  {stats['thumbnail_files']} files · {_fmt_size(int(stats['thumbnail_size']))}")
    if stats.get("share_cache_files"):
        print(f"Share cache: {stats['share_cache_files']} files · {_fmt_size(int(stats['share_cache_size']))}")
    if stats.get("largest_clip"):
        print(f"Largest clip: {stats['largest_clip']} ({_fmt_size(int(stats['largest_size']))})")
    if stats.get("duration_known"):
        total_seconds = int(round(float(stats["total_duration"])))
        mins, secs = divmod(total_seconds, 60)
        hours, mins = divmod(mins, 60)
        stamp = f"{hours}:{mins:02d}:{secs:02d}" if hours else f"{mins}:{secs:02d}"
        print(f"Known duration: {stamp} ({stats['duration_known']} clips)")
    categories = stats["categories"]
    if categories:
        print("Categories:")
        for name, count in categories.items():
            print(f"  {name}: {count}")
    if stats.get("newest_mtime") is not None:
        newest = datetime.datetime.fromtimestamp(stats["newest_mtime"]).strftime("%Y-%m-%d %H:%M:%S")
        oldest = datetime.datetime.fromtimestamp(stats["oldest_mtime"]).strftime("%Y-%m-%d %H:%M:%S")
        print(f"Newest clip: {newest}")
        print(f"Oldest clip: {oldest}")
    return 0


def _supported_gpu_codecs(info: dict) -> set[str]:
    codecs = set(info.get("video_codecs") or [])
    return codecs


def cmd_encoders(args: argparse.Namespace) -> int:
    if not paths.GSR_BIN.exists():
        print(gsr.download_hint(), file=sys.stderr)
        return 1
    info = gsr.gsr_info()
    codecs = _supported_gpu_codecs(info)
    version = gsr.gsr_version()
    vendor = ""
    for line in info.get("gpu_info") or []:
        if "|" in line:
            k, v = line.split("|", 1)
            if k.strip() == "vendor":
                vendor = v.strip()
    print(f"gpu-screen-recorder {version}" + (f" ({vendor})" if vendor else ""))
    if codecs:
        print("Reported codecs: " + ", ".join(sorted(codecs)))
    for choice in config.ENCODER_CHOICES:
        codec = choice["codec"]
        encoder = choice["encoder"]
        if encoder == "cpu":
            ok = (not codecs) or ("h264_software" in codecs)
        else:
            ok = (not codecs) or (codec in codecs)
        mark = "  " if ok else "! "
        suffix = "" if ok else "  [not reported by gsr --info]"
        print(f"{mark}{choice['label']}  ({encoder}/{codec}){suffix}")
    return 0


def cmd_logs(args: argparse.Namespace) -> int:
    log_map = {
        "daemon": paths.DAEMON_LOG,
        "gui": paths.GUI_LOG,
        "gsr": paths.GSR_LOG,
    }
    which = getattr(args, "which", "daemon") or "daemon"
    selected = list(log_map) if which == "all" else [which]
    if any(name not in log_map for name in selected):
        print(f"Unknown log: {which}", file=sys.stderr)
        return 2
    lines = max(1, int(getattr(args, "lines", 40) or 40))
    payload: dict[str, Any] = {}
    for name in selected:
        path = log_map[name]
        content: list[str] = []
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
            content = text.splitlines()[-lines:]
        except OSError:
            content = []
        payload[name] = {"path": str(path), "lines": content}
    if getattr(args, "json", False):
        print(json.dumps(payload, indent=2))
    else:
        for name in selected:
            info = payload[name]
            print(f"== {name}: {info['path']} ==")
            for line in info["lines"]:
                print(line)
    return 0


def cmd_doctor(args: argparse.Namespace) -> int:
    fails = 0
    warns = 0
    as_json = bool(getattr(args, "json", False))
    checks: list[dict[str, str]] = []
    session = desktop.session_type()
    on_niri = desktop.is_niri_session()

    def record(level: str, label: str, detail: str = "") -> None:
        checks.append({"level": level, "label": label, "detail": detail})
        if as_json:
            return
        prefix = {"ok": "[ OK ]  ", "warn": "[ WARN ]", "fail": "[ FAIL ]"}[level]
        print(f"{prefix} {label}" + (f": {detail}" if detail else ""))

    def ok(label: str, detail: str = "") -> None:
        record("ok", label, detail)

    def warn(label: str, detail: str = "") -> None:
        nonlocal warns
        warns += 1
        record("warn", label, detail)

    def fail(label: str, detail: str = "") -> None:
        nonlocal fails
        fails += 1
        record("fail", label, detail)

    if not as_json:
        print(f"Clippiz {__version__} doctor")
        print(f"Project root: {paths.ROOT}")
        print(
            "Session: "
            f"{session or '?'} / "
            f"{os.environ.get('XDG_CURRENT_DESKTOP', '?')} / "
            f"WAYLAND_DISPLAY={os.environ.get('WAYLAND_DISPLAY', '-')}"
        )
    if session == "wayland":
        missing_env = [
            name
            for name in ("WAYLAND_DISPLAY", "XDG_CURRENT_DESKTOP")
            if not os.environ.get(name)
            and not (name == "WAYLAND_DISPLAY" and os.environ.get("WAYLAND_SOCKET"))
        ]
        if missing_env:
            warn(
                "Desktop session",
                f"{' and '.join(missing_env)} missing; export them with "
                "`dbus-update-activation-environment --systemd "
                "WAYLAND_DISPLAY XDG_CURRENT_DESKTOP`",
            )
    elif not session:
        warn("Desktop session", "Run Clippiz from a Wayland or X11 desktop")

    # Project folders
    try:
        paths.ensure_dirs()
        probe = paths.RUN_DIR / ".write-test"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
        ok("Project folders writable", str(paths.ROOT))
    except OSError as exc:
        fail("Project folders not writable", str(exc))

    # gsr binary and capabilities
    info: dict = {}
    if not paths.GSR_BIN.exists():
        fail("gpu-screen-recorder binary", f"missing at {paths.GSR_BIN}")
    else:
        ok("gpu-screen-recorder binary", str(paths.GSR_BIN))
        version = gsr.gsr_version()
        ok("gpu-screen-recorder version", version)
        info = gsr.gsr_info()
        codecs = info.get("video_codecs") or []
        if codecs:
            ok("Video codecs", ", ".join(codecs))
        else:
            warn("Video codecs", "gsr --info did not list codecs (may still work)")
        if "h264" not in codecs and codecs:
            fail("H.264 hardware encoding", "not reported by gsr --info")
        monitors = gsr.list_monitors()
        if monitors:
            ok(
                "Monitors",
                ", ".join(f"{name} {res}" for name, res in monitors),
            )
        else:
            warn("Monitors", "no monitors listed by gsr")
    if paths.GSR_KMS_SERVER.exists():
        if gsr.kms_server_has_capability():
            ok(
                "gsr-kms-server present",
                f"{paths.GSR_KMS_SERVER} (CAP_SYS_ADMIN granted; direct monitor "
                "capture will not prompt)",
            )
        else:
            ok("gsr-kms-server present", str(paths.GSR_KMS_SERVER))

    # Portal / D-Bus
    if os.environ.get("DBUS_SESSION_BUS_ADDRESS"):
        ok("D-Bus session bus", os.environ["DBUS_SESSION_BUS_ADDRESS"])
    else:
        fail("D-Bus session bus", "DBUS_SESSION_BUS_ADDRESS is not set")
    if on_niri and not shutil.which("niri"):
        warn("niri", "niri IPC command not found on PATH")

    # Helper tools
    for tool, purpose in (
        ("ffmpeg", "clip thumbnails"),
        ("ffprobe", "clip duration/metadata"),
        ("ffplay", "opening clips for playback"),
        ("notify-send", "desktop notifications"),
    ):
        found = shutil.which(tool)
        if found:
            ok(tool, found)
        else:
            warn(tool, f"missing — {purpose} may not work")

    # Theme folder
    try:
        palette = theme_config.load_theme(paths.THEME_DIR)
        detail = f"{palette.get('name') or 'Default'} ({palette.get('app_name') or 'Clippiz'})"
        if palette.get("manifest_exists"):
            ok("Theme folder", detail + " — theme.json loaded")
        else:
            ok("Theme folder", detail + " — using built-in defaults")
        if palette.get("background_image"):
            ok("Theme background image", str(palette["background_image"]))
    except Exception as exc:
        warn("Theme folder", str(exc))

    # Config
    try:
        cfg = config.load_config()
        ok("Config", f"{paths.CONFIG_FILE} ({len(cfg)} settings)")
    except Exception as exc:
        fail("Config", str(exc))
        cfg = dict(config.DEFAULTS)
    source = gsr.capture_source(cfg)
    ok("Capture source", gsr.capture_mode_label(cfg))
    if cfg.get("capture_mode") == "window" and not on_niri:
        fail("Specific App/Game capture", "requires niri; select Full Screen in Settings → Capture")
    elif source == "portal":
        portal = desktop.screencast_portal_available()
        if portal is True:
            ok("Portal screencast backend", "ScreenCast interface available")
        elif portal is False:
            package = desktop.screencast_portal_package() or "your desktop's ScreenCast portal backend"
            fail("Portal screencast backend", f"check xdg-desktop-portal and {package}")
        else:
            warn("Portal screencast backend", "gdbus unavailable; could not check the ScreenCast interface")
    elif not gsr.kms_server_has_capability():
        warn(
            "Direct monitor permission",
            "can be required by the GPU; see Settings → Capture → Direct monitor permission",
        )
    backup_path = paths.CONFIG_FILE.with_name(paths.CONFIG_FILE.name + ".bak")
    if backup_path.is_file() and not backup_path.is_symlink():
        try:
            raw_backup = json.loads(backup_path.read_text(encoding="utf-8"))
            if isinstance(raw_backup, dict):
                ok("Config backup", str(backup_path))
            else:
                warn("Config backup", "backup is not a JSON object")
        except (OSError, ValueError):
            warn("Config backup", "backup is unreadable or invalid JSON")
    usage = maintenance.library_usage()
    ok(
        "Library usage",
        f"{usage['clips']} clips, {_fmt_size(int(usage['total_size']))}"
        + (f", {_fmt_size(int(usage['free_bytes']))} free" if usage.get("free_bytes", -1) >= 0 else ""),
    )
    try:
        trash_entries = trash.list_trash()
        if trash_entries:
            trash_size = sum(int(item.get("size") or 0) for item in trash_entries)
            warn(
                "Trash",
                f"{len(trash_entries)} restorable clip(s), {_fmt_size(trash_size)} "
                "(expires after 30 days or run `clippiz trash empty --yes`)",
            )
        else:
            ok("Trash", "empty")
    except Exception as exc:
        warn("Trash", str(exc))
    try:
        storage_warning = maintenance.disk_space_warning(cfg)
        if storage_warning:
            warn("Disk space", storage_warning)
    except Exception as exc:
        warn("Disk space", str(exc))

    # Portal restore token (session token persisted by gpu-screen-recorder)
    token_mode = str(cfg.get("capture_mode") or "fullscreen")
    if source == "portal" and paths.portal_token_ready(token_mode):
        ok(
            "Portal restore token",
            f"{paths.portal_token_file(token_mode).name} saved — portal capture "
            "can reuse this session when the portal allows it",
        )
    elif source == "portal" and not as_json:
        print(
            "         info: no portal restore token saved yet — pick a screen "
            "once; Clippiz will reuse it on the next portal capture if the portal allows it"
        )

    # niri hotkey include (read-only check)
    if on_niri:
        try:
            ns = niri.status()
            if ns.get("connected"):
                ok("niri hotkey include", str(paths.NIRI_BINDS_FILE))
            else:
                warn(
                    "niri hotkey include not installed",
                    f'add `{niri.include_line()}` to your niri config.kdl',
                )
            if not Path(str(ns.get("binds_file", ""))).exists():
                warn("niri binds file missing", "it is written when the daemon starts")
            hotkey = str(cfg.get("hotkey") or "")
            conflicts = niri.find_hotkey_conflicts(hotkey) if hotkey else []
            if conflicts:
                warn(
                    "Hotkey conflict",
                    f"{hotkey} is also bound in " + ", ".join(str(p) for p in conflicts[:3]),
                )
            elif hotkey:
                ok("Hotkey conflict check", f"{hotkey} is not bound in other niri config files")
        except Exception as exc:
            warn("niri hotkey status", str(exc))
    else:
        ok("Desktop shortcut command", desktop.save_shortcut_command())

    # Daemon state
    status = _daemon_status_or_none(timeout=1.5)
    if status is None:
        warn("Capture daemon", "not running (open Clippiz to start it)")
    elif status.get("state") == "error":
        fail(
            "Capture daemon",
            f"error — {status.get('last_error') or status.get('message', '')}",
        )
    else:
        ok(
            "Capture daemon",
            f"{_state_label(status.get('state', ''))} — {status.get('message', '')}",
        )

    if as_json:
        print(
            json.dumps(
                {
                    "version": __version__,
                    "root": str(paths.ROOT),
                    "session": {
                        "type": session,
                        "desktop": os.environ.get("XDG_CURRENT_DESKTOP", ""),
                        "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
                    },
                    "ok": fails == 0,
                    "failures": fails,
                    "warnings": warns,
                    "checks": checks,
                },
                indent=2,
            )
        )
    else:
        print(f"\nSummary: {fails} failure(s), {warns} warning(s)")
    return 1 if fails else 0


# ------------------------------------------------------------------ parser
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="clippiz",
        description="Clippiz — local game clipping software for Wayland and X11.",
    )
    parser.add_argument("--version", action="version", version=f"Clippiz {__version__}")
    parser.add_argument(
        "--minimized",
        action="store_true",
        help="start hidden in the system tray (with the gallery/system tray)",
    )
    sub = parser.add_subparsers(dest="command")

    p_gui = sub.add_parser("gui", help="open the clip gallery (default)")
    p_gui.add_argument(
        "--minimized",
        action="store_true",
        default=argparse.SUPPRESS,
        help="start hidden in the system tray",
    )
    sub.add_parser("daemon", help="run the capture daemon in the foreground")

    p_start = sub.add_parser("start-daemon", help="start the capture daemon in the background")
    p_start.add_argument("--json", action="store_true", help="print daemon status as JSON")
    sub.add_parser("stop-daemon", help="stop the running capture daemon")

    p_save = sub.add_parser("save", help="save the replay buffer through the daemon")
    p_save.add_argument("positional_seconds", nargs="?", type=int, default=None,
                        help="save only the last N seconds")
    p_save.add_argument("--seconds", type=int, default=None, help="save only the last N seconds")
    p_save.add_argument("--quiet", action="store_true", help="do not print anything on success")

    p_status = sub.add_parser("status", help="show daemon status")
    p_status.add_argument("--json", action="store_true", help="print JSON")

    sub.add_parser("reload", help="re-read config and restart capture if needed")
    sub.add_parser("restart", help="restart capture")
    sub.add_parser("stop-capture", help="stop recording but keep the daemon running")
    sub.add_parser("start-capture", help="resume recording after stop-capture")
    sub.add_parser("include-line", help="print the include line for niri config.kdl")

    p_hk = sub.add_parser("hotkey-status", help="show save shortcut setup for this desktop")
    p_hk.add_argument("--json", action="store_true", help="print JSON")

    p_enable = sub.add_parser("enable-hotkey", help="add Clippiz include to niri config automatically")
    p_enable.add_argument("--json", action="store_true", help="print JSON")
    p_disable = sub.add_parser("disable-hotkey", help="remove Clippiz include from niri config")
    p_disable.add_argument("--json", action="store_true", help="print JSON")

    p_clips = sub.add_parser("clips", help="list/filter/sort saved clips")
    p_clips.add_argument("--json", action="store_true", help="print JSON")
    p_clips.add_argument("--category", default=None, help="only clips in this category")
    p_clips.add_argument(
        "--uncategorized",
        action="store_true",
        help="only clips directly in the clips folder",
    )
    p_clips.add_argument("--search", default="", help="match clip name or category")
    p_clips.add_argument(
        "--sort",
        choices=("newest", "oldest", "name_asc", "name_desc", "largest", "smallest", "longest", "shortest", "favorite"),
        default="newest",
        help="sort order (default: newest)",
    )
    p_clips.add_argument(
        "--with-duration",
        action="store_true",
        help="show cached clip durations in human output",
    )
    p_clips.add_argument("--paths", action="store_true", help="print only full clip paths")
    p_clips.add_argument("--limit", type=int, default=None, help="show at most N clips")
    p_clips.add_argument("--favorites", action="store_true", help="only favorite clips")
    p_clips.add_argument("--recent", type=float, default=None, metavar="DAYS", help="only clips saved in the last N days")
    p_clips.add_argument("--older-than", type=float, default=None, metavar="DAYS", help="only clips older than N days")
    p_clips.add_argument("--min-size", type=int, default=None, metavar="BYTES", help="minimum clip size in bytes")
    p_clips.add_argument("--max-size", type=int, default=None, metavar="BYTES", help="maximum clip size in bytes")

    p_stats = sub.add_parser("stats", help="show library size/category summary")
    p_stats.add_argument("--json", action="store_true", help="print JSON")

    p_import = sub.add_parser("import", help="copy external video clips or folders into the library")
    p_import.add_argument("files", nargs="+", help="video files or folders to import")
    p_import.add_argument("--category", default=None, help="destination category folder")
    p_import.add_argument("--move", action="store_true", help="move source files instead of copying")
    p_import.add_argument("--json", action="store_true", help="print JSON")

    p_cleanup = sub.add_parser("cleanup", help="remove stale caches/temp files")
    p_cleanup.add_argument("--json", action="store_true", help="print JSON")
    p_cleanup.add_argument(
        "--trash-days",
        type=float,
        default=30.0,
        metavar="DAYS",
        help="expire trash entries older than N days (default 30)",
    )

    p_retention = sub.add_parser("retention", help="preview or apply clip retention rules")
    p_retention.add_argument("--apply", action="store_true", help="actually delete matching clips")
    p_retention.add_argument("--json", action="store_true", help="print JSON")

    p_pos = sub.add_parser("positions", help="list/clear saved player resume positions")
    pos_sub = p_pos.add_subparsers(dest="positions_action")
    p_list = pos_sub.add_parser("list", help="list resume positions")
    p_list.add_argument("--json", action="store_true", help="print JSON")
    p_clear = pos_sub.add_parser("clear", help="clear one clip or all positions")
    p_clear.add_argument("clip", nargs="?", default=None)
    p_clear.add_argument("--all", action="store_true", help="clear every saved position")
    p_clear.add_argument("--yes", action="store_true", help="confirm clear --all")
    p_clear.add_argument("--json", action="store_true", help="print JSON")

    p_auto = sub.add_parser("autostart", help="show or toggle login autostart")
    auto_sub = p_auto.add_subparsers(dest="autostart_action")
    a_status = auto_sub.add_parser("status", help="show autostart status")
    a_status.add_argument("--json", action="store_true", help="print JSON")
    for auto_action in ("on", "off"):
        a_cmd = auto_sub.add_parser(auto_action, help=f"turn autostart {auto_action}")
        a_cmd.add_argument("--json", action="store_true", help="print JSON")

    p_catalog = sub.add_parser("export-catalog", help="export a JSON clip library catalog")
    p_catalog.add_argument("file", nargs="?", default=None, help="destination JSON (default stdout)")

    p_exp = sub.add_parser("export-clips", help="copy clips plus a JSON manifest to a folder")
    p_exp.add_argument("destination")
    p_exp.add_argument("clips", nargs="+")
    p_exp.add_argument("--json", action="store_true", help="print JSON")

    p_dups = sub.add_parser("duplicates", help="find byte-identical duplicate clips")
    p_dups.add_argument("--json", action="store_true", help="print JSON")

    p_share = sub.add_parser("share", help="prepare clip(s) as shareable MP4")
    p_share.add_argument("clips", nargs="+", help="clip path or filename")
    p_share.add_argument("--json", action="store_true", help="print JSON")

    p_trash = sub.add_parser("trash", help="list/restore/empty the clip trash")
    trash_sub = p_trash.add_subparsers(dest="trash_action")
    t_list = trash_sub.add_parser("list", help="list trashed clips")
    t_list.add_argument("--json", action="store_true", help="print JSON")
    t_restore = trash_sub.add_parser("restore", help="restore a trashed clip")
    t_restore.add_argument("id")
    t_restore.add_argument("--json", action="store_true", help="print JSON")
    t_empty = trash_sub.add_parser("empty", help="permanently empty the trash")
    t_empty.add_argument("--yes", action="store_true", help="confirm empty")
    t_empty.add_argument("--json", action="store_true", help="print JSON")
    t_prune = trash_sub.add_parser("prune", help="delete trash entries older than N days")
    t_prune.add_argument("--days", type=float, default=30.0)
    t_prune.add_argument("--yes", action="store_true", help="confirm pruning")
    t_prune.add_argument("--json", action="store_true", help="print JSON")

    p_restore_cfg = sub.add_parser("restore-config", help="restore config.json.bak")
    p_restore_cfg.add_argument("--json", action="store_true", help="print JSON")

    p_theme = sub.add_parser("theme-status", help="show active theme folder settings")
    p_theme.add_argument("--json", action="store_true", help="print JSON")

    p_cfg = sub.add_parser("config", help="get or set one config value")
    cfg_sub = p_cfg.add_subparsers(dest="settings_action")
    cfg_list = cfg_sub.add_parser("list", help="print all config values")
    cfg_list.add_argument("--json", action="store_true", help="print JSON")
    cfg_get = cfg_sub.add_parser("get", help="print one config value")
    cfg_get.add_argument("key")
    cfg_get.add_argument("--json", action="store_true", help="print JSON")
    cfg_set = cfg_sub.add_parser("set", help="validate and save one config value")
    cfg_set.add_argument("key")
    cfg_set.add_argument("value")
    cfg_set.add_argument("--json", action="store_true", help="print JSON")
    cfg_reset = cfg_sub.add_parser("reset", help="reset all settings to defaults")
    cfg_reset.add_argument("--yes", action="store_true", help="confirm reset")
    cfg_reset.add_argument("--json", action="store_true", help="print JSON")
    cfg_export = cfg_sub.add_parser("export", help="print or write config JSON")
    cfg_export.add_argument("file", nargs="?", default=None)
    cfg_diff = cfg_sub.add_parser("diff", help="compare a config JSON file with current settings")
    cfg_diff.add_argument("file")
    cfg_diff.add_argument("--json", action="store_true", help="print JSON")
    cfg_import = cfg_sub.add_parser("import", help="validate and load a config JSON file")
    cfg_import.add_argument("file")
    cfg_import.add_argument("--json", action="store_true", help="print JSON")

    p_fav = sub.add_parser("favorites", help="list/add/remove favorite clips")
    fav_sub = p_fav.add_subparsers(dest="favorites_action")
    f_list = fav_sub.add_parser("list", help="list favorites")
    f_list.add_argument("--json", action="store_true", help="print JSON")
    for fav_action in ("add", "remove", "toggle"):
        f_cmd = fav_sub.add_parser(fav_action, help=f"{fav_action} a favorite clip")
        f_cmd.add_argument("clip")
        f_cmd.add_argument("--json", action="store_true", help="print JSON")

    p_open = sub.add_parser("open-folder", help="open the clips folder in the file manager")
    p_open.add_argument("--category", default=None, help="open a category subfolder")
    p_open.add_argument("--print-only", action="store_true", help="print path without opening")
    p_open.add_argument("--json", action="store_true", help="print JSON")

    p_info = sub.add_parser("clip-info", help="show metadata for a clip (latest by default)")
    p_info.add_argument("clip", nargs="?", default=None, help="clip path or filename")
    p_info.add_argument("--hash", action="store_true", help="include SHA-256 checksum")
    p_info.add_argument("--json", action="store_true", help="print JSON")

    p_play = sub.add_parser("play", help="play a clip (latest by default) externally")
    p_play.add_argument("clip", nargs="?", default=None, help="clip path or filename")
    p_play.add_argument("--loop", action="store_true", help="loop playback")
    p_play.add_argument("--mute", action="store_true", help="disable playback audio")
    p_play.add_argument("--json", action="store_true", help="print JSON")

    p_rename = sub.add_parser("rename", help="safely rename a clip without overwriting")
    p_rename.add_argument("clip", help="clip path or filename")
    p_rename.add_argument("new_name", help="new filename (extension preserved if omitted)")
    p_rename.add_argument("--json", action="store_true", help="print JSON")

    p_move = sub.add_parser("move", help="move a clip to a category folder")
    p_move.add_argument("clip", help="clip path or filename")
    p_move.add_argument("category", nargs="?", default="", help="destination category (empty = Uncategorized)")
    p_move.add_argument("--json", action="store_true", help="print JSON")

    p_thumb = sub.add_parser("thumbnail", help="generate a JPEG thumbnail for a clip")
    p_thumb.add_argument("clip", help="clip path or filename")
    p_thumb.add_argument("--output", default=None, help="output JPEG path")
    p_thumb.add_argument("--json", action="store_true", help="print JSON")

    p_frame = sub.add_parser("frame", help="extract a JPEG frame from a clip")
    p_frame.add_argument("clip", help="clip path or filename")
    p_frame.add_argument("position", type=float, nargs="?", default=0.0, help="seconds")
    p_frame.add_argument("--output-dir", default=None, help="destination folder (default: beside clip)")
    p_frame.add_argument("--json", action="store_true", help="print JSON")

    p_trim = sub.add_parser("trim", help="trim a clip to a new MP4")
    p_trim.add_argument("clip", help="clip path or filename")
    p_trim.add_argument("start", type=float, help="start seconds")
    p_trim.add_argument("end", type=float, help="end seconds")
    p_trim.add_argument("--output-dir", default=None, help="destination folder (default: beside clip)")
    p_trim.add_argument("--json", action="store_true", help="print JSON")

    p_merge = sub.add_parser("merge", help="merge two or more clips into one MP4")
    p_merge.add_argument("clips", nargs="+", help="clips to merge in order")
    p_merge.add_argument("--output-dir", default=None, help="destination folder")
    p_merge.add_argument("--output-name", default=None, help="destination MP4 filename")
    p_merge.add_argument("--json", action="store_true", help="print JSON")

    p_cats = sub.add_parser("categories", help="list/manage clip categories")
    cats_sub = p_cats.add_subparsers(dest="categories_action")
    c_list = cats_sub.add_parser("list", help="list categories and clip counts")
    c_list.add_argument("--json", action="store_true", help="print JSON")
    c_new = cats_sub.add_parser("create", help="create a category")
    c_new.add_argument("name")
    c_new.add_argument("--color", default=None, choices=tuple(categories.CATEGORY_COLOR_HEX))
    c_new.add_argument("--icon", default=None, choices=tuple(categories.CATEGORY_ICON_NAMES))
    c_new.add_argument("--json", action="store_true", help="print JSON")
    c_ren = cats_sub.add_parser("rename", help="rename a category")
    c_ren.add_argument("old")
    c_ren.add_argument("new")
    c_ren.add_argument("--json", action="store_true", help="print JSON")
    c_style = cats_sub.add_parser("style", help="set category color/icon")
    c_style.add_argument("name")
    c_style.add_argument("--color", default=None, choices=tuple(categories.CATEGORY_COLOR_HEX))
    c_style.add_argument("--icon", default=None, choices=tuple(categories.CATEGORY_ICON_NAMES))
    c_style.add_argument("--json", action="store_true", help="print JSON")
    c_clear = cats_sub.add_parser("clear-empty", help="remove empty category folders")
    c_clear.add_argument("--json", action="store_true", help="print JSON")
    c_del = cats_sub.add_parser("delete", help="delete a category, moving clips to Uncategorized")
    c_del.add_argument("name")
    c_del.add_argument("--yes", action="store_true", help="confirm deletion")
    c_del.add_argument("--json", action="store_true", help="print JSON")

    p_dup = sub.add_parser("duplicate", help="copy a clip beside itself safely")
    p_dup.add_argument("clip", help="clip path or filename")
    p_dup.add_argument("--name", default=None, help="optional destination filename")
    p_dup.add_argument("--json", action="store_true", help="print JSON")

    sub.add_parser("encoders", help="list encoder options reported by gsr")
    p_logs = sub.add_parser("logs", help="show recent Clippiz log lines")
    p_logs.add_argument("--which", choices=("daemon", "gui", "gsr", "all"), default="daemon")
    p_logs.add_argument("--lines", type=int, default=40)
    p_logs.add_argument("--json", action="store_true", help="print JSON")

    p_doctor = sub.add_parser("doctor", help="check the environment and configuration")
    p_doctor.add_argument("--json", action="store_true", help="print JSON")
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    handlers = {
        None: cmd_gui,
        "gui": cmd_gui,
        "daemon": cmd_daemon,
        "start-daemon": cmd_start_daemon,
        "stop-daemon": cmd_stop_daemon,
        "save": cmd_save,
        "status": cmd_status,
        "reload": cmd_reload,
        "restart": cmd_restart,
        "stop-capture": cmd_stop_capture,
        "start-capture": cmd_start_capture,
        "include-line": cmd_include_line,
        "hotkey-status": cmd_hotkey_status,
        "enable-hotkey": cmd_enable_hotkey,
        "disable-hotkey": cmd_disable_hotkey,
        "clips": cmd_clips,
        "stats": cmd_stats,
        "import": cmd_import,
        "cleanup": cmd_cleanup,
        "retention": cmd_retention,
        "positions": cmd_positions,
        "autostart": cmd_autostart,
        "export-catalog": cmd_export_catalog,
        "export-clips": cmd_export_clips,
        "duplicates": cmd_duplicates,
        "share": cmd_share,
        "trash": cmd_trash,
        "restore-config": cmd_restore_config,
        "config": cmd_config,
        "theme-status": cmd_theme_status,
        "favorites": cmd_favorites,
        "clip-info": cmd_clip_info,
        "open-folder": cmd_open_folder,
        "play": cmd_play,
        "rename": cmd_rename,
        "move": cmd_move,
        "thumbnail": cmd_thumbnail,
        "frame": cmd_frame,
        "trim": cmd_trim,
        "merge": cmd_merge,
        "categories": cmd_categories,
        "duplicate": cmd_duplicate,
        "encoders": cmd_encoders,
        "logs": cmd_logs,
        "doctor": cmd_doctor,
    }
    handler = handlers.get(args.command)
    if handler is None:
        parser.print_help()
        return 2
    return handler(args)


if __name__ == "__main__":
    raise SystemExit(main())
