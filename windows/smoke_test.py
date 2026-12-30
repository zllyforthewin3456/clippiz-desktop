#!/usr/bin/env python3
"""End-to-end Windows smoke driver for the built Clippiz artifacts.

Runs the packaged ``Clippiz.exe selftest``, installs Clippiz through the built
installer, and verifies the installed application can launch and run its
self-test. Intended for native Windows CI after the build job.
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


def _tail(text: str, limit: int = 4000) -> str:
    text = str(text or "")
    return text if len(text) <= limit else text[-limit:]


def _load_report(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {}


def _run(
    cmd: list[str],
    *,
    env: dict[str, str],
    timeout: float,
) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        cmd,
        env=env,
        capture_output=True,
        text=True,
        errors="replace",
        timeout=timeout,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--exe", required=True, help="Built Clippiz.exe path")
    parser.add_argument(
        "--installer", default="", help="Built ClippizInstaller.exe path"
    )
    parser.add_argument(
        "--report", default="", help="Write JSON smoke report to this path"
    )
    args = parser.parse_args(argv)

    exe = Path(args.exe).resolve()
    installer = Path(args.installer).resolve() if args.installer else None
    report: dict[str, Any] = {"ok": False, "phases": {}, "errors": []}
    root = Path(tempfile.mkdtemp(prefix="clippiz-win-smoke-"))

    def fail(message: str) -> None:
        report["errors"].append(str(message))

    try:
        if not exe.is_file():
            fail(f"Built EXE not found: {exe}")
            return 1
        ffmpeg_raw = os.environ.get("CLIPPIZ_FFMPEG_PATH", "").strip()
        ffmpeg = Path(ffmpeg_raw) if ffmpeg_raw else Path(shutil.which("ffmpeg") or "")
        if not ffmpeg.is_file():
            fail("FFmpeg is not available on PATH or CLIPPIZ_FFMPEG_PATH")
            return 1
        ffprobe = ffmpeg.with_name("ffprobe.exe")
        if not ffprobe.is_file():
            ffprobe = ffmpeg.with_name("ffprobe")
        if not ffprobe.is_file():
            fail(f"ffprobe not found beside FFmpeg: {ffmpeg}")
            return 1

        env = os.environ.copy()
        env["CLIPPIZ_FFMPEG_PATH"] = str(ffmpeg)
        env["QT_QPA_PLATFORM"] = "windows"
        env["PYTHONUNBUFFERED"] = "1"
        report["ffmpeg"] = str(ffmpeg)

        # 1. Packaged Clippiz.exe end-to-end selftest.
        exe_report_path = root / "exe-selftest.json"
        try:
            proc = _run(
                [str(exe), "selftest", "--report", str(exe_report_path)],
                env=env,
                timeout=180,
            )
            exe_report = _load_report(exe_report_path)
            phase = {
                "returncode": proc.returncode,
                "report": exe_report,
                "stdout": _tail(proc.stdout),
                "stderr": _tail(proc.stderr),
            }
            report["phases"]["built_exe"] = phase
            if proc.returncode != 0 or not exe_report.get("ok"):
                fail(
                    "Built Clippiz.exe selftest failed "
                    f"(rc={proc.returncode}): {exe_report.get('errors') or phase['stderr'] or phase['stdout']}"
                )
                return 1
        except subprocess.TimeoutExpired as exc:
            fail(f"Built Clippiz.exe selftest timed out: {exc}")
            report["phases"]["built_exe"] = {"timeout": True, "error": str(exc)}
            return 1

        # 2. Installer smoke test.
        if installer is not None:
            if not installer.is_file():
                fail(f"Built installer not found: {installer}")
                return 1
            install_dir = root / "install"
            install_env = env.copy()
            install_env["PATH"] = (
                str(ffmpeg.parent) + os.pathsep + install_env.get("PATH", "")
            )
            try:
                proc = _run(
                    [
                        str(installer),
                        "-InstallDir",
                        str(install_dir),
                        "-NoLaunch",
                        "-NoDesktopShortcut",
                        "-NoStartMenuShortcut",
                    ],
                    env=install_env,
                    timeout=360,
                )
            except subprocess.TimeoutExpired as exc:
                fail(f"Installer timed out: {exc}")
                report["phases"]["installer"] = {"timeout": True}
                return 1
            phase: dict[str, Any] = {
                "returncode": proc.returncode,
                "stdout": _tail(proc.stdout),
                "stderr": _tail(proc.stderr),
                "install_dir": str(install_dir),
            }
            report["phases"]["installer"] = phase
            if proc.returncode != 0:
                fail(
                    f"Installer failed (rc={proc.returncode}): "
                    f"{phase['stderr'] or phase['stdout']}"
                )
                return 1
            required = [
                install_dir / "Clippiz.cmd",
                install_dir / "ClippizCLI.cmd",
                install_dir / ".venv" / "Scripts" / "python.exe",
                install_dir / "app" / "windows" / "run_clippiz.py",
                install_dir / "app" / "windows" / "clippiz_win" / "smoke.py",
            ]
            missing = [str(path) for path in required if not path.is_file()]
            if missing:
                fail(f"Installer did not create expected files: {missing}")
                return 1
            phase["installed_files"] = True

            # Launch the installed app via its generated CLI launcher and run
            # the same end-to-end selftest from the installed virtualenv.
            installed_report = root / "installed-selftest.json"
            cli_cmd = install_dir / "ClippizCLI.cmd"
            proc = _run(
                [
                    "cmd.exe",
                    "/c",
                    str(cli_cmd),
                    "selftest",
                    "--report",
                    str(installed_report),
                ],
                env=install_env,
                timeout=180,
            )
            installed = _load_report(installed_report)
            report["phases"]["installed_app"] = {
                "returncode": proc.returncode,
                "report": installed,
                "stdout": _tail(proc.stdout),
                "stderr": _tail(proc.stderr),
            }
            if proc.returncode != 0 or not installed.get("ok"):
                fail(
                    "Installed app selftest failed "
                    f"(rc={proc.returncode}): {installed.get('errors') or _tail(proc.stderr) or _tail(proc.stdout)}"
                )
                return 1

            # Also launch the GUI through Clippiz.cmd, verify IPC status, and
            # quit cleanly through the installed CLI.
            gui_env = env.copy()
            gui_data = root / "installed-data"
            gui_clips = root / "installed-clips"
            gui_data.mkdir(parents=True, exist_ok=True)
            gui_clips.mkdir(parents=True, exist_ok=True)
            gui_env["CLIPPIZ_WIN_DATA_DIR"] = str(gui_data)
            gui_env["CLIPPIZ_WIN_CLIPS_DIR"] = str(gui_clips)
            launcher = install_dir / "Clippiz.cmd"
            subprocess.Popen(
                ["cmd.exe", "/c", str(launcher), "--minimized"],
                env=gui_env,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                stdin=subprocess.DEVNULL,
            )
            venv_python = install_dir / ".venv" / "Scripts" / "python.exe"
            run_script = install_dir / "app" / "windows" / "run_clippiz.py"
            status_payload: dict[str, Any] = {}
            deadline = time.monotonic() + 30.0
            while time.monotonic() < deadline:
                try:
                    result = _run(
                        [
                            str(venv_python),
                            str(run_script),
                            "status",
                            "--json",
                        ],
                        env=gui_env,
                        timeout=10,
                    )
                except subprocess.TimeoutExpired:
                    result = None
                if result is not None and result.returncode == 0:
                    try:
                        status_payload = json.loads(result.stdout)
                    except (ValueError, json.JSONDecodeError):
                        status_payload = {}
                    if status_payload.get("ok") and status_payload.get("running"):
                        break
                time.sleep(0.5)
            report["phases"]["installed_launcher"] = {
                "status": status_payload,
            }
            if not (status_payload.get("ok") and status_payload.get("running")):
                fail(f"Installed Clippiz.cmd launch did not respond: {status_payload}")
                return 1
            try:
                _run(
                    [str(venv_python), str(run_script), "quit"],
                    env=gui_env,
                    timeout=10,
                )
            except subprocess.TimeoutExpired:
                pass
            deadline = time.monotonic() + 10.0
            stop_poll: subprocess.CompletedProcess[str] | None = None
            while time.monotonic() < deadline:
                try:
                    stop_poll = _run(
                        [
                            str(venv_python),
                            str(run_script),
                            "status",
                            "--json",
                        ],
                        env=gui_env,
                        timeout=5,
                    )
                except subprocess.TimeoutExpired:
                    stop_poll = None
                if stop_poll is not None and stop_poll.returncode != 0:
                    break
                time.sleep(0.4)
            report["phases"]["installed_launcher"]["quit_status_rc"] = (
                None if stop_poll is None else stop_poll.returncode
            )

        report["ok"] = not report["errors"]
        return 0 if report["ok"] else 1
    except Exception as exc:
        fail(f"{type(exc).__name__}: {exc}")
        report["traceback"] = __import__("traceback").format_exc()
        return 1
    finally:
        try:
            if args.report:
                report_path = Path(args.report)
                report_path.parent.mkdir(parents=True, exist_ok=True)
                report_path.write_text(
                    json.dumps(report, indent=2, sort_keys=True),
                    encoding="utf-8",
                )
            print(json.dumps(report, indent=2, sort_keys=True))
        except Exception:
            pass
        shutil.rmtree(root, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
