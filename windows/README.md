# Clippiz for Windows (MVP)

This is the Windows build of Clippiz. On Windows, Clippiz is a game clipping
app with a **built-in FFmpeg capture backend**: Clippiz provides the gallery,
categories, built-in player, tray icon, global save hotkey, sounds, settings,
and clip management, while its built-in capture uses **FFmpeg `gdigrab`** to
record the desktop into a rolling segment replay buffer. **OBS Studio is no
longer required** and is only an optional legacy backend.

## One-step install (recommended)

Install the latest published release from PowerShell with one command:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install-windows.ps1 | iex"
```

The bootstrap downloads the self-contained installer and
`SHA256SUMS-windows.txt`, verifies the SHA-256 checksum, installs any missing
per-user Python 3.12 and FFmpeg, installs Clippiz under
`%LOCALAPPDATA%\Programs\Clippiz`, creates shortcuts, and launches Clippiz.
It needs internet access but no OBS, winget, or admin password.

If you prefer clicking, download and double-click **`ClippizInstaller.exe`**
from the GitHub release. If you downloaded the source folder, double-click
`install-windows.cmd` (repo root) or `windows\install.cmd` instead.

## Portable exe

`Clippiz.exe` is a single-file app that includes Python, PySide6,
websocket-client, and Clippiz assets. The published v0.1.1 executable does not
include `ffmpeg.exe`, `ffprobe.exe`, or `ffplay.exe`. Put those tools on PATH
or set `CLIPPIZ_FFMPEG_PATH` to the path to `ffmpeg.exe`. Use
`ClippizInstaller.exe` if you want FFmpeg installed automatically. Clips go
to `Videos\Clippiz` and settings live in `%LOCALAPPDATA%\Clippiz`.

## Requirements

- Windows 10 or Windows 11 (x86_64)
- Python 3.10+ (for running from source; not needed for `Clippiz.exe`)
- **FFmpeg** for source runs and portable builds that do not bundle it
- OBS Studio 28+ is **optional legacy only** (not required for built-in capture)

## Built-in capture settings

By default Clippiz uses the built-in FFmpeg capture backend. Configure it in
Clippiz **Settings**:

- `capture_engine`: `builtin` (default) or `obs` (legacy OBS backend)
- `buffer_seconds`: replay buffer length in seconds (default `60`; stop clears
  the buffer)
- `capture_fps`: desktop capture frame rate (default `60`)
- `capture_bitrate_kbps`: video bitrate in kbps (default `12000`)
- `capture_audio_device`: optional DirectShow playback/loopback device name
  for desktop audio (default `""`, no desktop audio)
- `capture_mic_device`: optional DirectShow microphone device name (default
  `""`, no microphone)
- `capture_mode`: `fullscreen` (default, records the whole desktop via
  gdigrab) or `window` (records one selected visible window)
- `capture_window_id` / `capture_window_title`: saved HWND and exact title for
  the selected window; Settings → Capture lists visible windows with
  **Refresh windows**. Window capture requires FFmpeg 7.0 or newer. If the
  selected window closes, capture stops; explicitly select the reopened window
  before restarting. Legacy OBS uses its own scene/sources.

Audio devices are DirectShow names. List them on Windows with:

```powershell
ffmpeg -list_devices true -f dshow -i dummy
```

Enter the device name (or `audio=<name>`) in Settings, or click **Detect audio
devices** to list and pick from available DirectShow devices automatically. The
built-in backend captures the desktop video with optional audio and microphone,
saves clips as timestamped MP4 files in the Clips folder, and clears the replay
buffer when capture is stopped.

## Legacy OBS backend (optional)

OBS Studio is only needed if you explicitly choose OBS Studio (legacy) in
Settings (`capture_engine` = `obs`).

1. Install OBS Studio (or pass `-InstallObs` to `windows\install.ps1`).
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
5. In Clippiz **Settings**, select **OBS Studio (legacy)** and set the OBS host
   (`127.0.0.1`), port (`4455`), and WebSocket password.

Clippiz can start OBS automatically (with `--minimize-to-tray`) if it is not
running and `auto_launch_obs` is enabled. It searches common install paths or
the optional OBS executable path in Settings.

## Installer details

The one-step installer (`install-windows.ps1`, `ClippizInstaller.exe`, or
`windows\install.cmd` from source) runs `windows\install.ps1`, which:

1. Downloads and installs missing **Python 3.12** (python.org) and **FFmpeg**
   (gyan.dev, SHA-256 verified) directly. Python is installed per-user.
   **OBS Studio is not installed by default**; pass `-InstallObs` to also
   install OBS (official GitHub release, may show a UAC prompt).
2. Copies Clippiz into `%LOCALAPPDATA%\Programs\Clippiz` (your clips/config
   stay in `Videos\Clippiz` and `%LOCALAPPDATA%\Clippiz`).
3. Creates a private `.venv` and installs PySide6, websocket-client and pip.
4. Creates Desktop, Start Menu, and tray-launch shortcuts using the Clippiz
   icon, creates `Videos\Clippiz`, and launches Clippiz. The optional
   `-StartWithWindows` writes the same per-user HKCU Run entry that the
   Settings checkbox uses, seeds `start_with_windows` in
   `%LOCALAPPDATA%\Clippiz\config.json` so the first Settings apply keeps it
   enabled, and removes any legacy Startup-folder shortcut. FFmpeg's SHA-256
   checksum is enforced fail-closed (a failed/invalid checksum fetch aborts
   instead of installing unverified binaries).

Options when running the bootstrap or local installer from PowerShell:

```powershell
# From a source checkout:
powershell -ExecutionPolicy Bypass -File windows\install.ps1
powershell -ExecutionPolicy Bypass -File windows\install.ps1 -InstallObs
powershell -ExecutionPolicy Bypass -File windows\install.ps1 -NoFfmpeg
powershell -ExecutionPolicy Bypass -File windows\install.ps1 -StartWithWindows
powershell -ExecutionPolicy Bypass -File windows\install.ps1 -NoLaunch -NoDesktopShortcut

# From the downloaded one-command bootstrap:
Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install-windows.ps1" -OutFile install-windows.ps1
powershell -ExecutionPolicy Bypass -File .\install-windows.ps1 -StartWithWindows
```

The bootstrap also supports `-Version`, `-Repo`, `-BaseUrl`, and `-LocalSource`.
For a private GitHub release, set `CLIPPIZ_GITHUB_TOKEN` in the launch
environment. Avoid passing credentials on the command line. The installer
ignores the general `GITHUB_TOKEN` and `GH_TOKEN` variables.

It needs internet access for the official Python/FFmpeg downloads (and OBS if
`-InstallObs` is used) and PyPI packages, but does **not** require winget or
App Installer. Built-in capture works immediately after install: open Clippiz
and click **Start Capture**.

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
needs internet access for the Python/FFmpeg downloads and PyPI packages (OBS is
optional and installed only with `-InstallObs`; no winget required). Running
`build_installer.ps1` locally also writes `ClippizInstaller.ps1` and
`ClippizInstaller.cmd` beside the EXE as fallbacks if you prefer not to use the
EXE; the published `dist\windows` folder contains just the two EXEs and their
`.sha256` files. The installer is not code-signed yet, so SmartScreen may warn.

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

## Command line

Works with `windows\run_clippiz.py` (source) or the bundled
`Clippiz.exe` (use the same subcommands/options):

```powershell
.venv\Scripts\python windows\run_clippiz.py --version
.venv\Scripts\python windows\run_clippiz.py                 # open GUI
.venv\Scripts\python windows\run_clippiz.py --minimized     # open hidden to tray
.venv\Scripts\python windows\run_clippiz.py gui --minimized
.venv\Scripts\python windows\run_clippiz.py save            # full buffer
.venv\Scripts\python windows\run_clippiz.py save 30
.venv\Scripts\python windows\run_clippiz.py save --seconds 30 --quiet
.venv\Scripts\python windows\run_clippiz.py status [--json]
.venv\Scripts\python windows\run_clippiz.py start-capture
.venv\Scripts\python windows\run_clippiz.py stop-capture
.venv\Scripts\python windows\run_clippiz.py restart
.venv\Scripts\python windows\run_clippiz.py reload
.venv\Scripts\python windows\run_clippiz.py open            # focus running app (also: show)
.venv\Scripts\python windows\run_clippiz.py quit
.venv\Scripts\python windows\run_clippiz.py clips [--json] [--category NAME]
.venv\Scripts\python windows\run_clippiz.py doctor
```

Windows has **no separate daemon process**: the running Clippiz app owns the
tray icon, hotkey, and capture/replay buffer. `status`, `start-capture`,
`stop-capture`, `restart`, `reload`, `save`, `open`/`show`, and `quit` talk to
the running app over authenticated single-instance IPC; if the app is not
running they return a clear offline message (exit code 1, except `quit` which
is idempotent). `clips` and `doctor` work offline; `clips` reads the configured
clips folder safely and supports JSON output and category filtering, while
`doctor` reports `[PASS]` / `[WARN]` / `[FAIL]` for config loadability, clips
folder writability, FFmpeg/ffprobe/ffplay discovery and version, optional OBS,
Start-with-Windows registry state, and whether the app is running. `doctor`
never installs or modifies anything and exits non-zero on critical failures
(missing/unrunnable FFmpeg, unreadable config, unwritable clips folder).

If Clippiz is already running (including built-in capture), `save` asks the
running app to save the replay buffer, so the saved path, automatic foreground
game category/template, sound, and tray/status feedback are identical to
clicking **Save Clip** or pressing the hotkey. `save 30` / `--seconds 30`
limits built-in capture saves to roughly the last 30 seconds (OBS legacy
reports that partial saves are not supported instead of silently saving a
different length). If no app is running, `save` falls back to a direct legacy
OBS save (built-in capture requires the app and capture to be running).
`start-capture`/`stop-capture`/`restart` update the normal status/tray/active
profile and return structured errors instead of modal dialogs; `reload`
re-reads `config.json`, applies clips folder/category styles/profiles/hotkey/
startup settings, refreshes the gallery, and restarts capture only when
capture-relevant settings changed. Launching Clippiz a second time focuses the
existing window instead of starting another tray icon/hotkey instance;
`--minimized` launches that are already running exit quietly.

The default hotkey is **Ctrl+Shift+S**; change it in Settings. Closing the
main window keeps Clippiz in the system tray; right-click the tray icon to
open, save, start/stop capture, or quit.

## Build a standalone exe

```powershell
powershell -ExecutionPolicy Bypass -File windows\build_windows.ps1
```

This uses PyInstaller to create a single-file `dist\windows\Clippiz.exe`. The
executable is windowed (no console window), uses `windows\clippiz.ico`, and
bundles Python, PySide6/Qt Multimedia, websocket-client, the Clippiz
SVG/sounds and shared category/media logic. It also bundles `ffmpeg.exe`,
`ffprobe.exe`, and `ffplay.exe` when found on PATH or in the Clippiz install
folder. The build
script lists every runtime `clippiz`/`clippiz_win` module and `websocket`,
`winreg`, and `winsound` as hidden imports so a fresh PC cannot hit a missing
module on startup.

CLI invocations of the windowed exe (`--version`, `--help`, `status`,
`save`, `clips`, `doctor`, capture controls, etc.) attach to the parent
console and reopen `CONOUT$`/`CONIN$` only when needed, or wrap redirected
inherited stdout/stderr handles; normal GUI launches, double-clicks,
`--minimized`, and `gui` do **not** attach or flash a console window. Because
the exe is still GUI-subsystem, running it from `cmd.exe` may return the
prompt before output finishes; redirect output (`Clippiz.exe clips --json >
clips.json`) or use `ClippizCLI.cmd` from the installer if you need a
synchronous console. GUI startup failures and unhandled slot exceptions are
written to `%LOCALAPPDATA%\Clippiz\clippiz-error.log`.

The resulting exe does not need OBS or a Python installation. A build without
bundled FFmpeg needs it on the target PC. For the one-step installer that also
sets up shortcuts (with optional `-InstallObs`), use
`windows\install.cmd` or `build_installer.ps1` above.

## App theme folder (personalization)

Clippiz creates `%LOCALAPPDATA%\Clippiz\theme` automatically on startup
(or `<CLIPPIZ_WIN_DATA_DIR>\theme` when that override is set) and seeds it
with `theme.json` and `README.md` templates without overwriting existing
files. Edit `theme.json` to personalize the Windows app, then use
**Settings → Hotkey & Startup → App theme folder → Reload theme** (or restart
Clippiz); **Open folder** opens the folder in Explorer.

Supported manifest fields (same format as Linux, loaded through shared
`src/clippiz/theme_config.py`):

- `name`: theme label shown in Settings
- `app_name`: header/window/player/settings display name (e.g. `My Clippiz`)
- `accent`: primary highlight/button color (`#rrggbb`); optional
  `accent_bright`, `accent_dark`, `accent_text` overrides
- `background`, `background_alt`: ambient window gradient colors
- `surface`, `surface_alt`: card/panel/input colors
- `text`: primary text color
- Optional `muted`, `border`, `surface_hover`, `header_bg`, `background_dark`
- `icon`: optional app icon image inside the theme folder
  (`.svg`, `.png`, `.jpg`, `.jpeg`, `.webp`; max 8 MiB) used for the header
  brand, window/tray/app icon, and folder-style category swatches
- `background_image`: optional window/ambient background image inside the
  theme folder (max 32 MiB; drawn cover-style behind the palette gradient)

Windows defaults when fields are missing/invalid:
`accent=#3b82f6`, `background=#070c16`, `background_alt=#0e1b30`,
`surface=#0c1627`, `surface_alt=#111e33`, `text=#eaf2ff`,
`app_name=Clippiz`. Invalid colors/JSON/fields fall back safely; icon and
background paths must stay inside the theme folder (traversal/symlinks are
rejected by the shared loader). **Reload theme** re-reads `theme.json`,
regenerates the Qt palette/stylesheet/icon/app name live across the main
window, open player windows, tray tooltip/icon/menu labels, category chips and
the Settings dialog itself, and shows feedback. The executable/app identity
and data paths stay stable; only display branding changes.

## Data and configuration

- Config: `%LOCALAPPDATA%\Clippiz\config.json`
- Favorites: `%LOCALAPPDATA%\Clippiz\favorites.json` (clips-folder-relative
  paths, atomic writes, pruned when files disappear, remapped on
  move/rename, removed on delete)
- Category styles: `%LOCALAPPDATA%\Clippiz\category_meta.json` (colors/icons
  validated against the shared palette and moved/removed with categories)
- Player resume positions: `%LOCALAPPDATA%\Clippiz\player_positions.json`
  (bounded atomic per-clip positions; cleared at natural end)
- Single-instance IPC key/socket: `%LOCALAPPDATA%\Clippiz\instance.key` and a
  per-user local named pipe (private to the Windows user session); cold starts
  are serialized with a per-data-dir Windows named mutex
- Crash/error log (GUI builds): `%LOCALAPPDATA%\Clippiz\clippiz-error.log`
- App theme: `%LOCALAPPDATA%\Clippiz\theme\theme.json`, `README.md`, and
  optional custom icon/background images
- Thumbnail cache: `%LOCALAPPDATA%\Clippiz\cache\thumbs`
- Clips: `%USERPROFILE%\Videos\Clippiz` by default (configurable)
- Environment overrides: `CLIPPIZ_WIN_DATA_DIR`, `CLIPPIZ_WIN_CLIPS_DIR`,
  `CLIPPIZ_FFMPEG_PATH`, `CLIPPIZ_OBS_PATH`

`auto_categorize` defaults to `true` in `config.json`; set it to `false` (or
uncheck the Settings box) to keep all clips directly in the clips folder.
`start_with_windows` defaults to `false`; enable it in Settings to launch
minimized to the tray via the current user's Windows Run registry key.
Gallery view state is persisted in `gallery_search` (up to 200 chars),
`gallery_sort` (`newest`, `oldest`, `name_asc`, `name_desc`, `largest`,
`smallest`), and `gallery_filter` (`__all__`, `""` uncategorized,
`__favorites__`, or a category name). Storage controls are `retention_days`
(default `0`, clamp 0–3650), `max_clips` (default `0`, clamp 0–100000), and
`min_free_space_gb` (default `1`, clamp 0–100000; `0` disables warnings).
Player preferences are also stored in `config.json`: `player_volume` (0–100),
`player_muted`, `player_width`, `player_height`, `player_fullscreen`,
`player_hotkeys_enabled`, and `player_hotkey_*` (`play_pause`, `skip_back`,
`skip_forward`, `mute`, `fullscreen`, `jump_start`, `jump_end`; defaults
`Space`, `Left`, `Right`, `M`, `F`, `Home`, `End`; `None` disables an action).
Player changes never restart capture.

Per-app intelligence uses `clip_name_template` (default `""`; supported
placeholders `{app}`, `{title}`, `{date}`, `{time}`, `{profile}`),
`app_profiles_enabled` (default `true`), and `app_profiles` (up to 40 validated
profiles). Each profile has `name`, `match_process` (process basename wildcard,
case-insensitive, supports `*`), `match_title` (case-insensitive substring),
optional `category`, and optional built-in capture overrides
`buffer_seconds` (5–600), `capture_fps` (15–120),
`capture_bitrate_kbps` (1000–100000), `capture_audio_device`, and
`capture_mic_device`; omitted/blank overrides inherit the base config. Matching
is first-profile-wins. Metadata-only profiles (name/category/matcher changes)
never restart capture; capture-setting profile switches debounce ~1s and
restart built-in FFmpeg capture automatically. Legacy OBS never auto-restarts
on profile switches and still uses the profile for category/naming.
Windows encrypts the optional OBS password for the current user with DPAPI.
Clippiz migrates an existing plaintext password when it opens the config.
Remote OBS addresses require `wss://`; plain `ws://` is supported on loopback
only.

## Features in this MVP

- Save Clip button, tray action, global hotkey, and `save [seconds]` CLI
  command (the CLI forwards to the running app for both built-in and legacy
  OBS capture, and falls back to direct OBS save when no app is running)
- Tray extras: **Save last → 30/60 seconds** (built-in capture selects the
  recent completed ring segments losslessly; OBS legacy reports that partial
  saves are unsupported) and **Open clips folder**
- Single-instance app: launching Clippiz again focuses the running window, and
  authenticated local IPC forwards CLI saves/launch requests between processes
- Built-in FFmpeg capture backend: Start/Stop capture with a rolling segment
  replay buffer; clips saved as timestamped MP4 files. Capture source selector
  supports **Full desktop** (default) or **Specific window** chosen from a
  refreshable visible-window list in Settings → Capture; the active source is
  shown in gallery status/tooltips
- Optional legacy OBS Studio backend (OBS WebSocket + Replay Buffer)
- Clip gallery with thumbnails, duration/size/date, category filtering,
  search by clip/category name, six sort modes, persisted search/sort/filter
  state, multi-select batch move/delete, and a right-click clip menu
- Favorites: star/unstar clips, **★ Favorites** filter, persisted in
  `favorites.json` and remapped on moves/renames and removed on delete
- Category styles: **Style category…** chooses colors/icons from the shared
  palette, shown in the category selector and clip items; styles persist in
  `category_meta.json` and follow category rename/delete
- Clip actions/context menu: Play, Trim clip…, Copy clip to clipboard, Copy
  selected clips, Merge selected clips, Open in folder, Copy path, Rename…,
  Add/Remove favorite, Move to category…, Delete
- Multi-clip **Copy selected**: all selected clips are converted to MP4
  asynchronously as needed and placed on the clipboard together as a single
  Windows `CF_HDROP` payload; a conversion failure never partially clobbers
  the clipboard
- **Merge selected**: merge two or more selected clips in gallery order into
  `<first-stem>-merged.mp4` (collision-safe ` (2)` etc.) using bundled/
  configured FFmpeg H.264/AAC normalization (first clip size/FPS, letterbox,
  silent audio for muted clips, `+faststart`), asynchronously with busy/status
  feedback; original clips stay untouched
- Frame-accurate clip trimming with bundled/configured FFmpeg into a new
  `-trimmed.mp4` clip (collision-safe ` (2)` suffix, original untouched),
  running asynchronously with wait feedback and duplicate-trim protection
- Storage retention: automatic deletion of old clips (`retention_days`) and
  oldest-over-limit clips (`max_clips`) after startup, Settings apply, clips
  folder changes, and successful saves; low-disk warning label from
  `min_free_space_gb`
- Share clips as clipboard files (`CF_HDROP`) for pasting into other Windows
  apps. FFmpeg makes temporary MP4s without source metadata or chapters.
  Share copies expire after an hour and are removed when Clippiz sees that
  the source is no longer in the library.
- **Automatic game/app categories (on by default):** when you save a clip
  from the app, tray, or global hotkey, Clippiz checks the foreground window
  and moves the saved clip into a category created for that game/app
  (e.g. `VALORANT-Win64-Shipping.exe` + title `Valorant` → `Valorant/`,
  `javaw.exe` + `Minecraft* 1.21` → `Minecraft 1.21/`). Opening Clippiz,
  Explorer, or the taskbar keeps the last remembered game. Disable it with
  **Auto-categorize clips by foreground game/app** in Settings.
- **Per-app intelligence (Settings → Apps):** clip filename templates using
  `{app}`, `{title}`, `{date}`, `{time}`, `{profile}` safely render and
  collision-safely rename saved clips; editable per-app profiles match
  process wildcard and/or title substring, set a category, and override
  built-in capture buffer/FPS/bitrate/audio devices. The active profile is
  shown in the gallery; built-in capture applies capture-setting profiles
  (debounced ~1s) while metadata-only profiles never restart capture. Legacy
  OBS capture is never auto-restarted but profiles still control naming and
  category.
- Rich built-in Qt Multimedia player: ±10 second skip, frame-by-frame
  previous/next, playback speed cycle (0.25×/0.5×/1×/1.5×/2×), loop, volume
  slider + mute, fullscreen, media info (resolution/FPS/codecs), configurable
  keyboard shortcuts, per-clip resume positions, remembered volume/mute/window
  geometry/fullscreen, async **Save frame** JPEG export (`<stem>-frame-<m>m<s>s.jpg`,
  collision-safe, end-of-clip clamped), and external-player fallback button
- Tabbed Settings dialog: **Capture** (including capture source/window
  selector, refresh, audio detection), **Apps**, **Sounds**, **Player**,
  **Storage**, **Hotkey & Startup**, and **OBS (Legacy)** tabs; the Apps tab
  edits the clip filename template and per-app profiles (Add/Edit/Delete with
  validation), and player shortcut remapping rejects duplicate keys without
  restarting capture
- Clip-saved sounds (`chime`, `pop`, `success`, custom file, off)
- Start with Windows minimized to tray (Settings checkbox)
- OBS auto-launch and connection settings (legacy backend only)
- Refined dark-navy UI: ambient gradient backdrop, layered cards with subtle
  borders/shadows and consistent radii, bold brand header with circular icon
  buttons, gradient **Save Clip** pill, capture status card with state-colored
  glow dot + hotkey badge, glassy search/sort filter bar, category filter chips
  with colored swatches and live clip counts, floating selection action bar,
  rich 16:9 clip cards (rounded thumbnails, scrim, frosted play button, category
  badge, favorite star, duration/selection controls, compact Play/favorite/trim/
  more strip), icon action toolbar, empty state, toast notifications, styled
  tabs/dialogs/inputs/scrollbars, and a glassy player with rounded stage,
  centered play overlay, refined control bar and custom seek slider. SVG logo
  shared with the Linux app

## Current limitations

- Built-in capture can record the full desktop or one selected visible window
  (by exact window title via gdigrab); the window must stay open while
  capturing.
- Unlike Linux, Windows has no background daemon: the running tray app owns
  capture/hotkey/tray lifecycle, and CLI control/status commands require it to
  be running (see **Command line** above).
- Per-app profile capture overrides apply only to the built-in FFmpeg backend
  and restart capture automatically; legacy OBS capture settings are not
  auto-restarted (profiles still apply category/clip naming). Capture source
  and profile window/desktop settings are not applied to legacy OBS.
- Built-in capture needs FFmpeg, whether bundled, available on PATH, or set
  through `CLIPPIZ_FFMPEG_PATH`. Stopping capture clears the replay buffer.
- Trimming and Save frame also use FFmpeg. The installer sets it up if needed.
- **Save last 30/60 seconds** and `save N` are supported by the built-in
  capture backend; legacy OBS does not support partial replay lengths and
  reports a clear error instead.
- Gallery/library actions use safe no-overwrite moves/renames and never follow
  symlinks outside the clips folder (deletion rejects symlink clips and
  symlinked category parents); retention only deletes regular video files in
  the clips folder or one-level category folders.
- Legacy OBS replay duration, capture sources, audio devices, encoder/quality,
  and output path are configured in OBS, not in Clippiz.
- Auto-categorization only moves files saved inside Clippiz's configured clips
  folder from a UI/tray/hotkey save. Built-in clips are saved directly to the
  Clips folder; if using legacy OBS, make OBS's Replay Buffer Directory match
  the Clips folder setting so saved clips are organized automatically.
  `run_clippiz.py save` with no running app falls back to the legacy OBS
  backend and leaves the clip wherever OBS saved it; with the app running it
  forwards to the app for built-in capture too.
- Real bundled FFmpeg trim, merge, frame export, thumbnail, share conversion,
  and TS-segment concat paths are exercised under Wine with the Windows
  FFmpeg build (including Unicode/space paths). Live built-in gdigrab
  capture, legacy OBS capture, Windows hotkeys, tray, clipboard paste into
  third-party apps, and built-in media playback still need verification on a
  real Windows machine.
- No MSI installer or code-signed exe yet; the standalone `Clippiz.exe` and
  `ClippizInstaller.exe` are unsigned and may trigger SmartScreen.

## Tests

```powershell
$env:PYTHONPATH = "$PWD\windows;$PWD\src"
python -m unittest discover -s windows\tests -v
```

The UI smoke test requires PySide6 and uses Qt's offscreen platform in CI.
The pure-Python tests cover Windows process/title naming, safe category
creation/moving, Windows-invalid/reserved category validation, collision
handling, foreground tracking, gallery search/sort/favorites state, safe
rename, async trim, retention/low-disk warnings, single-instance IPC
hardening (including half-open client timeout, timeout alignment, and the
Windows cold-start mutex), frozen-console/startup error-log helpers, lock-free
controller status during long saves, fail-closed installer
checksum/startup config sync, delete symlink guards, and installer
generation. UI smoke tests cover the refined theme/widgets, gallery,
favorites, multi-select batch actions, trim progress/quit deferral, storage
warnings/settings, debounced search, non-blocking status timers during saves,
hotkey native-event parsing, and non-blocking saves. Theme tests cover
Windows defaults, template creation without overwrite, custom palette/icon/
background validation and fallback, path traversal/symlink rejection, default
stylesheet preservation, and live Settings reload/branding propagation.

Real-media tests run automatically whenever FFmpeg/ffprobe are discoverable
(for example under Wine with `CLIPPIZ_FFMPEG_PATH` or `WINEPATH` pointing at
the Windows FFmpeg `bin` folder) and exercise Unicode/space paths through
duration probing, thumbnails, frame export, trim, merge, share conversion,
and native TS-segment concat/save.
