"""niri integration: generate a KDL binds file the user includes.

The app never edits ~/.config/niri itself. Instead it writes a ready-to-include
file inside the project folder:

    <root>/integrations/niri-binds.kdl

and shows the one line the user needs to add to their niri config:

    include optional=true "/path/to/clippiz/integrations/niri-binds.kdl"

niri >= 26.04 supports absolute-path optional includes and live-reloads when
the included file changes, so changing the hotkey in the app takes effect
immediately.
"""
from __future__ import annotations

import os
import re
import shutil
import stat
import subprocess
import tempfile
from pathlib import Path

from . import config, paths


def _kdl_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace('"', '\\"')


def render_binds(hotkey: str) -> str:
    hotkey = config.validate_hotkey(hotkey)
    exe = _kdl_escape(str(paths.ENTRYPOINT))
    return (
        "// Managed by Clippiz. This file is regenerated when the hotkey changes.\n"
        "binds {\n"
        f'    {hotkey} {{ spawn "{exe}" "save"; }}\n'
        "}\n"
    )


_BIND_NODE_RE = re.compile(r"^([A-Za-z0-9_+\-]+)\s*\{")


def _binding_keys(text: str) -> list[str]:
    """Return binding key combinations found inside ``binds { ... }`` blocks."""
    cleaned = _strip_kdl_comments(text)
    stack: list[str] = []
    keys: list[str] = []
    for raw_line in cleaned.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if stack and stack[-1] == "binds":
            match = _BIND_NODE_RE.match(line)
            if match:
                keys.append(match.group(1).casefold())
        in_str = False
        escaped = False
        for index, ch in enumerate(line):
            if in_str:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_str = False
                continue
            if ch == '"':
                in_str = True
                continue
            if ch == "{":
                header = line[:index].strip()
                name = header.split()[-1] if header else ""
                stack.append(name)
            elif ch == "}":
                if stack:
                    stack.pop()
    return keys


def _iter_niri_config_files(niri_cfg: Path | None = None) -> list[Path]:
    start = niri_cfg if niri_cfg is not None else paths.user_niri_config_file()
    if not start.exists():
        return []
    visited: set[Path] = set()
    files: list[Path] = []
    stack: list[Path] = [start]
    while stack:
        path = stack.pop()
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in visited:
            continue
        visited.add(resolved)
        if len(visited) > 200:
            break
        if not resolved.is_file():
            continue
        try:
            text = resolved.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        files.append(resolved)
        for raw in _include_paths(text):
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = resolved.parent / candidate
            stack.append(candidate)
    return files


def find_hotkey_conflicts(
    hotkey: str, niri_cfg: Path | None = None
) -> list[Path]:
    """Return active niri config files that already bind *hotkey*."""
    canonical = config.validate_hotkey(hotkey).casefold()
    try:
        own_binds = paths.NIRI_BINDS_FILE.resolve()
    except OSError:
        own_binds = paths.NIRI_BINDS_FILE
    conflicts: list[Path] = []
    for path in _iter_niri_config_files(niri_cfg):
        if path == own_binds:
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if canonical in set(_binding_keys(text)):
            conflicts.append(path)
    return conflicts


def validate_hotkey_with_niri(hotkey: str, timeout: float = 5.0) -> str | None:
    """Validate a hotkey with niri's parser, returning an error or ``None``.

    The lightweight config validator checks syntax shape, but cannot know
    whether a key name exists in niri (e.g. ``Mod+Shift+NotAKey``). This helper
    asks ``niri validate`` to parse a temporary binds-only config once at Apply
    time. If niri is not installed, it gracefully falls back to the lightweight
    validation and returns ``None``.

    The temporary file is created under the project cache and always removed.
    """
    try:
        content = render_binds(hotkey)
    except ValueError as exc:
        return str(exc)
    conflicts = find_hotkey_conflicts(hotkey)
    if conflicts:
        where = ", ".join(str(path) for path in conflicts[:3])
        if len(conflicts) > 3:
            where += f" (+{len(conflicts) - 3} more)"
        return f"Hotkey {hotkey} is already bound in niri config: {where}"
    niri_bin = shutil.which("niri")
    if not niri_bin:
        return None

    paths.CACHE_DIR.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        prefix=".niri-hotkey-", suffix=".kdl", dir=str(paths.CACHE_DIR)
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            result = subprocess.run(
                [niri_bin, "validate", "-c", tmp_name],
                capture_output=True,
                text=True,
                timeout=max(0.1, float(timeout)),
                check=False,
                env={**os.environ, "NO_COLOR": "1"},
            )
        except subprocess.TimeoutExpired:
            return "niri hotkey validation timed out"
        except OSError:
            # niri may have disappeared after which(shutil.which(...)); use the
            # same fallback as when it is absent.
            return None
        if result.returncode == 0:
            return None
        detail = "\n".join(
            line.strip()
            for line in (result.stderr + "\n" + result.stdout).splitlines()
            if line.strip()
        )
        if not detail:
            detail = f"niri validate exited with status {result.returncode}"
        return f"niri rejected this hotkey: {detail[:500]}"
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass


def write_binds(hotkey: str) -> Path:
    paths.ensure_dirs()
    content = render_binds(hotkey)
    target = paths.NIRI_BINDS_FILE
    fd, tmp_name = tempfile.mkstemp(prefix=".niri-binds-", suffix=".kdl", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, target)
    finally:
        try:
            os.unlink(tmp_name)
        except FileNotFoundError:
            pass
    return target


def ensure_include(timeout: float = 5.0) -> tuple[bool, str]:
    """Add Clippiz's include line to the user's niri config when missing.

    Creates a one-time backup beside the config, validates the candidate with
    ``niri validate`` when available, and atomically replaces the file. Never
    edits the user's config when the include is already active.
    """
    if is_connected():
        return True, "Hotkey is already enabled in niri"
    cfg = paths.user_niri_config_file()
    if not cfg.exists():
        return (
            False,
            f"niri config not found at {cfg}; create it once, then click Enable automatically",
        )
    try:
        target = cfg.resolve() if cfg.is_symlink() else cfg
        original = target.read_text(encoding="utf-8")
        mode = stat.S_IMODE(target.stat().st_mode)
    except OSError as exc:
        return False, f"Could not read niri config: {exc}"
    content = original
    if content and not content.endswith("\n"):
        content += "\n"
    content += include_line() + "\n"

    tmp_path: Path | None = None
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".clippiz-niri-config-", suffix=".kdl", dir=str(target.parent)
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        niri_bin = shutil.which("niri")
        if niri_bin:
            try:
                result = subprocess.run(
                    [niri_bin, "validate", "-c", str(tmp_path)],
                    capture_output=True,
                    text=True,
                    timeout=max(0.1, float(timeout)),
                    check=False,
                    env={**os.environ, "NO_COLOR": "1"},
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return False, f"Could not validate niri config: {exc}"
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or "").strip()
                if not detail:
                    detail = f"niri validate exited with {result.returncode}"
                return False, f"niri rejected the updated config: {detail[:240]}"
        backup = target.with_name(target.name + ".clippiz-backup")
        if not backup.exists():
            try:
                shutil.copy2(target, backup)
            except OSError:
                pass
        os.replace(tmp_path, target)
        tmp_path = None
    except OSError as exc:
        return False, f"Could not update niri config: {exc}"
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass
    if not is_connected():
        return False, "Hotkey include was added but niri status still looks disconnected"
    return True, "Hotkey enabled automatically in niri"


def remove_include(timeout: float = 5.0) -> tuple[bool, str]:
    """Remove Clippiz's include line from the user's niri config safely."""
    if not is_connected():
        return True, "Hotkey include is not present in niri config"
    cfg = paths.user_niri_config_file()
    if not cfg.exists():
        return True, "Hotkey include is not present in niri config"
    try:
        target = cfg.resolve() if cfg.is_symlink() else cfg
        original = target.read_text(encoding="utf-8")
        mode = stat.S_IMODE(target.stat().st_mode)
    except OSError as exc:
        return False, f"Could not read niri config: {exc}"
    own = paths.NIRI_BINDS_FILE
    try:
        own_resolved = own.resolve()
    except OSError:
        own_resolved = own
    kept_lines: list[str] = []
    changed = False
    for line in original.splitlines(keepends=True):
        stripped = line.strip()
        remove = False
        if stripped.startswith("include") and (len(stripped) == 7 or stripped[7] in " \t"):
            match = _QUOTED_RE.search(stripped)
            if match:
                raw = match.group(1).replace('\\"', '"').replace("\\\\", "\\")
                candidate = Path(raw).expanduser()
                if not candidate.is_absolute():
                    candidate = target.parent / candidate
                try:
                    resolved = candidate.resolve()
                except OSError:
                    resolved = candidate
                if candidate == own or resolved == own_resolved:
                    remove = True
        if remove:
            changed = True
        else:
            kept_lines.append(line)
    if not changed:
        return True, "Hotkey include was already absent"
    content = "".join(kept_lines)
    tmp_path: Path | None = None
    try:
        fd, tmp_name = tempfile.mkstemp(
            prefix=".clippiz-niri-remove-", suffix=".kdl", dir=str(target.parent)
        )
        tmp_path = Path(tmp_name)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp_path, mode)
        niri_bin = shutil.which("niri")
        if niri_bin:
            try:
                result = subprocess.run(
                    [niri_bin, "validate", "-c", str(tmp_path)],
                    capture_output=True,
                    text=True,
                    timeout=max(0.1, float(timeout)),
                    check=False,
                    env={**os.environ, "NO_COLOR": "1"},
                )
            except (OSError, subprocess.SubprocessError) as exc:
                return False, f"Could not validate niri config: {exc}"
            if result.returncode != 0:
                detail = (result.stderr or result.stdout or "").strip()
                return False, f"niri rejected the updated config: {detail[:240]}"
        backup = target.with_name(target.name + ".clippiz-backup")
        if not backup.exists():
            try:
                shutil.copy2(target, backup)
            except OSError:
                pass
        os.replace(tmp_path, target)
        tmp_path = None
    except OSError as exc:
        return False, f"Could not update niri config: {exc}"
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink()
            except OSError:
                pass
    if is_connected():
        return False, "Include line was removed but niri status still looks connected"
    return True, "Hotkey include removed from niri config"


def include_line() -> str:
    return f'include optional=true "{_kdl_escape(str(paths.NIRI_BINDS_FILE))}"'


_QUOTED_RE = re.compile(r'"((?:[^"\\]|\\.)*)"')


def _strip_kdl_comments(text: str) -> str:
    """Remove // line comments and /* */ block comments outside quotes."""
    out: list[str] = []
    i = 0
    n = len(text)
    in_str = False
    escaped = False
    while i < n:
        ch = text[i]
        if in_str:
            out.append(ch)
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_str = False
            i += 1
            continue
        if ch == '"':
            in_str = True
            out.append(ch)
            i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "/":
            while i < n and text[i] != "\n":
                i += 1
            continue
        if ch == "/" and i + 1 < n and text[i + 1] == "*":
            # KDL block comments can nest. Consume the whole outer comment so
            # an include written inside a nested comment is never considered
            # active by the hotkey status check.
            depth = 1
            i += 2
            while i < n and depth:
                if i + 1 < n and text[i] == "/" and text[i + 1] == "*":
                    depth += 1
                    i += 2
                elif i + 1 < n and text[i] == "*" and text[i + 1] == "/":
                    depth -= 1
                    i += 2
                else:
                    i += 1
            out.append(" ")
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def _include_paths(text: str) -> list[str]:
    """Active (uncommented) include paths found in KDL text, in order."""
    cleaned = _strip_kdl_comments(text)
    found: list[str] = []
    for line in cleaned.splitlines():
        stripped = line.strip()
        if not stripped.startswith("include"):
            continue
        if len(stripped) > len("include") and stripped[len("include")] not in " \t":
            continue
        match = _QUOTED_RE.search(stripped)
        if match:
            raw = match.group(1).replace('\\"', '"').replace("\\\\", "\\")
            if raw:
                found.append(raw)
    return found


def is_connected() -> bool:
    """Best-effort check whether the user's niri config includes our binds file.

    Only reads files, never writes outside the project folder. Comments are
    ignored and only files actually reachable through active `include` lines
    from the user's ``config.kdl`` count (relative paths resolve against the
    including file's directory, like niri does).
    """
    niri_cfg = paths.user_niri_config_file()
    if not niri_cfg.exists():
        return False
    try:
        target = paths.NIRI_BINDS_FILE.resolve()
    except OSError:
        target = paths.NIRI_BINDS_FILE
    target_plain = paths.NIRI_BINDS_FILE

    visited: set[Path] = set()
    stack: list[Path] = [niri_cfg]
    while stack:
        path = stack.pop()
        try:
            resolved = path.resolve()
        except OSError:
            continue
        if resolved in visited:
            continue
        visited.add(resolved)
        if len(visited) > 200:
            break
        try:
            text = resolved.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        for raw in _include_paths(text):
            candidate = Path(raw).expanduser()
            if not candidate.is_absolute():
                candidate = resolved.parent / candidate
            if candidate == target_plain or candidate == target:
                return True
            try:
                if candidate.resolve() == target:
                    return True
            except OSError:
                if str(candidate) == str(target_plain):
                    return True
            stack.append(candidate)
    return False


def status() -> dict:
    connected = is_connected()
    return {
        "connected": connected,
        "include_line": include_line(),
        "binds_file": str(paths.NIRI_BINDS_FILE),
        "niri_config": str(paths.user_niri_config_file()),
    }
