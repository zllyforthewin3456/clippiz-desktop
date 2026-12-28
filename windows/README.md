# Clippiz for Windows (MVP)

This is the Windows build of Clippiz. On Windows, Clippiz is an **OBS-backed
game clipping app**: Clippiz provides the gallery, categories, built-in player,
tray icon, global save hotkey, sounds, settings, and clip management, while
**OBS Studio** handles screen/game capture, audio, encoding, and the replay
buffer.

> Status: source MVP. It needs Windows + OBS live testing before a packaged
> Windows release is published.

## Requirements

- Windows 10 or Windows 11 (x86_64)
- Python 3.10+ (for running from source)
- OBS Studio 28+ (recent OBS 30+ recommended) with obs-websocket enabled
- `ffmpeg`/`ffprobe` on `PATH` (recommended for thumbnails; `ffplay` also
  plays custom sounds; built-in WAV sounds work without ffmpeg)

## OBS setup

1. Install OBS Studio.
2. Enable the WebSocket server in OBS:
   **Tools → WebSocket Server Settings → Enable WebSocket server**.
   The default port is `4455`; set a password if you want one.
3. Configure the replay buffer in OBS:
   **Settings → Output → Output Mode: Advanced → Replay Buffer**:
   - Check **Enable Replay Buffer**.
   - Set **Maximum Replay Time** (the clip length Clippiz saves).
   - Set **Replay Buffer Directory** to your clips folder, usually
     `%USERPROFILE%\Videos\Clippiz` (create it if needed). If you choose a
     different folder, set the same folder in Clippiz **Settings → Clips
     folder**.
4. Configure your OBS scene, game/window/display capture, audio sources, and
   encoder settings as usual. These are controlled by OBS, not Clippiz.
5. In Clippiz **Settings**, set the OBS host (`127.0.0.1`), port (`4455`), and
   WebSocket password.

Clippiz can start OBS automatically (with `--minimize-to-tray`) if it is not
running and `auto_launch_obs` is enabled. It searches common install paths or
the optional OBS executable path in Settings.

## One-step installer (recommended)

On Windows, copy the Clippiz folder there and double-click:

```text
windows\install.cmd
```

It runs `windows\install.ps1`, which:

1. Downloads and installs missing **Python 3.12** (python.org), **OBS Studio**
   (official GitHub release), and **FFmpeg** (gyan.dev, SHA-256 verified)
   directly. Python is installed per-user; OBS Studio may show a UAC prompt.
2. Copies Clippiz into `%LOCALAPPDATA%\Programs\Clippiz` (your clips/config
   stay in `Videos\Clippiz` and `%LOCALAPPDATA%\Clippiz`).
3. Creates a private `.venv` and installs PySide6, websocket-client and pip.
4. Creates Desktop, Start Menu, and tray-launch shortcuts using the Clippiz
   icon, creates `Videos\Clippiz`, and launches Clippiz.

Options when running from PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File windows\install.ps1
powershell -ExecutionPolicy Bypass -File windows\install.ps1 -NoObs -NoFfmpeg
powershell -ExecutionPolicy Bypass -File windows\install.ps1 -StartWithWindows
powershell -ExecutionPolicy Bypass -File windows\install.ps1 -NoLaunch -NoDesktopShortcut
```

It needs internet access for the official Python/OBS/FFmpeg downloads and
PyPI packages, but does **not** require winget or App Installer. The installer
does not modify OBS internals: after install, enable OBS's WebSocket server
and Replay Buffer once (steps below).

### Build a single installer EXE

To create a single file you can copy to another Windows PC:

```powershell
powershell -ExecutionPolicy Bypass -File windows\build_installer.ps1
```

This embeds the current Clippiz Windows files into the install script and uses
`ps2exe` (auto-installed from PowerShell Gallery if needed) to produce:

```text
dist\windows\ClippizInstaller.exe
```

The generated EXE is standalone for the app files, but the target PC still
needs internet access for the Python/OBS/FFmpeg downloads and PyPI packages
(no winget required). `dist\windows\ClippizInstaller.ps1` and
`ClippizInstaller.cmd` are left alongside as fallbacks if you prefer not to use
the EXE. The installer is not code-signed yet, so SmartScreen may warn.

## Run from source

PowerShell:

```powershell
py -3 -m venv .venv
.venv\Scripts\python -m pip install -r windows\requirements.txt
.venv\Scripts\python windows\run_clippiz.py
```

Start hidden in the system tray:

```powershell
.venv\Scripts\python windows\run_clippiz.py --minimized
```

Command-line save (connects to OBS, sends Save Replay Buffer, exits):

```powershell
.venv\Scripts\python windows\run_clippiz.py save
.venv\Scripts\python windows\run_clippiz.py --version
```

The default hotkey is **Ctrl+Shift+S**; change it in Settings. Closing the
main window keeps Clippiz in the system tray; right-click the tray icon to
open, save, start/stop capture, or quit.

## Build a standalone exe

```powershell
powershell -ExecutionPolicy Bypass -File windows\build_windows.ps1
```

This uses PyInstaller to create `dist\windows\Clippiz.exe`. The executable is
windowed (no console), uses `windows\clippiz.ico`, and bundles the Clippiz
SVG/sounds and shared category logic. OBS Studio is still required on the
target machine. For the one-step installer that also sets up Python/OBS/
FFmpeg and shortcuts, use `windows\install.cmd` or `build_installer.ps1` above.

## Data and configuration

- Config: `%LOCALAPPDATA%\Clippiz\config.json`
- Thumbnail cache: `%LOCALAPPDATA%\Clippiz\cache\thumbs`
- Clips: `%USERPROFILE%\Videos\Clippiz` by default (configurable)
- Environment overrides: `CLIPPIZ_WIN_DATA_DIR`, `CLIPPIZ_WIN_CLIPS_DIR`,
  `CLIPPIZ_OBS_PATH`

`auto_categorize` defaults to `true` in `config.json`; set it to `false` (or
uncheck the Settings box) to keep all clips directly in the clips folder.
The OBS WebSocket password is stored locally in `config.json` as plain text
for this MVP. Do not share that file.

## Features in this MVP

- Save Clip button, tray action, global hotkey, and `save` CLI command
- Start/Stop OBS Replay Buffer from the gallery or tray
- Clip gallery with thumbnails, duration/size/date, category filtering,
  moving clips, and deleting clips/categories
- **Automatic game/app categories (on by default):** when you save a clip
  from the app, tray, or global hotkey, Clippiz checks the foreground window
  and moves the OBS-saved clip into a category created for that game/app
  (e.g. `VALORANT-Win64-Shipping.exe` + title `Valorant` → `Valorant/`,
  `javaw.exe` + `Minecraft* 1.21` → `Minecraft 1.21/`). Opening Clippiz,
  Explorer, or the taskbar keeps the last remembered game. Disable it with
  **Auto-categorize clips by foreground game/app** in Settings.
- Built-in Qt Multimedia player (with external-player fallback button)
- Clip-saved sounds (`chime`, `pop`, `success`, custom file, off)
- OBS auto-launch and connection settings
- Dark theme and SVG logo shared with the Linux app

## Current limitations

- Requires OBS Studio; there is no native Windows capture engine yet.
- Replay duration, capture sources, audio devices, encoder/quality, and output
  path are configured in OBS, not in Clippiz.
- Specific-app/game capture uses OBS scenes/sources (not niri's Dynamic Cast
  Target).
- Auto-categorization only moves files saved inside Clippiz's configured clips
  folder from a UI/tray/hotkey save. Make OBS's Replay Buffer Directory match
  the Clips folder setting (see OBS setup above) so saved clips are organized
  automatically; `run_clippiz.py save` leaves the clip wherever OBS saved it.
- Live OBS/Windows capture, hotkeys, tray, and built-in playback still need
  verification on a real Windows machine.
- No installer/MSI or code-signed exe yet; only the PyInstaller build script.

## Tests

```powershell
$env:PYTHONPATH = "$PWD\windows;$PWD\src"
python -m unittest discover -s windows\tests -v
```

The UI smoke test requires PySide6 and uses Qt's offscreen platform in CI.
The pure-Python auto-category tests (`windows/tests/test_auto_category.py`)
cover Windows process/title naming, safe category creation/moving, collision
handling, foreground tracking, and disabled/outside-folder refusals.
