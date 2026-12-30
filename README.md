# Clippiz

**Clippiz is a local-only game clipping app for Arch Linux x86_64 on Wayland and
X11, with a native Windows 10/11 app under [`windows/`](windows/README.md). Save
the last moments of gameplay to an MP4, then find, trim, merge, and share clips
from the gallery.**

The Linux desktop app keeps a configurable replay buffer in RAM using the
vendored `gpu-screen-recorder` 6.2.4 engine, writes the last N seconds to an MP4
when you press your shortcut or click **Save Clip**, and shows your clips in a
GTK4/libadwaita gallery with thumbnails, playback, and organization tools.

Runtime state (config, clips, logs, cache, portal token) stays inside the
app's writable install folder, and the optional installer only adds per-user
desktop shortcuts. No cloud, no accounts, no uploads, no telemetry, and no
system-wide installation.

## Quick start

Clone this repository (using an authenticated GitHub account if it is still
private). It keeps its config, clips and logs under the checkout when run from
source.

```bash
gh repo clone zllyforthewin3456/clippiz-desktop Clippiz
cd Clippiz
./clippiz doctor
./clippiz
```

Install `python-gobject`, `gtk4`, `libadwaita` and `ffmpeg` on Arch. Start
capture from the gallery after choosing the capture source in **Settings →
Capture**. **Automatic** selects the desktop portal on Wayland and the first
monitor on X11.

| Desktop | Capture setup | Global save shortcut |
| --- | --- | --- |
| niri | `xdg-desktop-portal` and `xdg-desktop-portal-gnome` | Record and apply in **Settings → Hotkey** |
| GNOME Wayland | `xdg-desktop-portal-gnome` | Settings → Keyboard → View and Customize Shortcuts → Custom Shortcuts |
| KDE Plasma Wayland | `xdg-desktop-portal-kde` | System Settings → Keyboard → Shortcuts → Add New → Command or Script |
| Hyprland | `xdg-desktop-portal-hyprland` | Add `bind = SUPER SHIFT, S, exec, /path/to/clippiz save` in Hyprland config |
| Sway | `xdg-desktop-portal-wlr` | Add `bindsym $mod+Shift+s exec /path/to/clippiz save` in Sway config |
| X11 (e.g. Xfce, Cinnamon, Plasma X11) | Pick the automatic first monitor or a named monitor; the recorder may request authorization depending on the GPU | Add a custom command in your desktop's keyboard settings |

Wayland also needs `xdg-desktop-portal` and a working PipeWire session. Select
a monitor or, where the desktop's picker supports it, a window. If the
Wayland picker is unavailable or gives poor results, choose a named monitor
and use **Direct monitor permission**. `./clippiz doctor` checks whether the
desktop exposes the ScreenCast interface, without starting a recording.

Outside niri, get the exact save command from **Settings → Hotkey → Copy**
or `./clippiz hotkey-status`. **Ctrl+S** still works in the gallery. The
in-app **Specific App / Game** selector and focused-app naming, categories
and profiles use niri IPC. If a reused config is in Specific App / Game mode,
choose **Full Screen** before recording on another desktop. The tray needs
a StatusNotifierItem host; GNOME typically needs an AppIndicator extension.

To build an installable bundle locally, run `./packaging/portable/build.sh`.
It installs to a separate `clippiz-arch-desktops` location by default so it can
coexist with older Clippiz installations. The GitHub download helpers use this
repository's releases when a release is available.

### Windows (one-step install)

On Windows 10/11 x64, install the latest release with one PowerShell command:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install-windows.ps1 | iex"
```

That bootstrap downloads the self-contained Clippiz installer and its
`SHA256SUMS-windows.txt` manifest, verifies the SHA-256 checksum, installs
missing per-user Python 3.12 and FFmpeg (fail-closed verified download),
installs Clippiz under `%LOCALAPPDATA%\Programs\Clippiz`, creates Desktop and
Start Menu shortcuts, and launches Clippiz. No OBS, winget, or admin password
is required; built-in FFmpeg capture works out of the box.

Prefer clicking instead of a command? Download and double-click
`ClippizInstaller.exe` from the latest release, or use the single-file portable
`Clippiz.exe` without installing anything. To pass installer options such as
Start with Windows:

```powershell
Invoke-WebRequest -UseBasicParsing -Uri "https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install-windows.ps1" -OutFile install-windows.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File .\install-windows.ps1 -StartWithWindows
```

Supported pass-through options include `-InstallDir`, `-InstallObs`,
`-NoFfmpeg`, `-NoDesktopShortcut`, `-NoStartMenuShortcut`, `-NoLaunch`, and
`-StartWithWindows`. From a source checkout, double-click `install-windows.cmd`
or `windows\install.cmd` to install the local source instead. If the
repository is private, set `CLIPPIZ_GITHUB_TOKEN`, `GITHUB_TOKEN`, or `GH_TOKEN`
so the bootstrap can read release assets via the GitHub API.

## Showcase

### Library: find and filter clips

![Clippiz library tour](docs/showcase/library-tour.gif)

Filter by game, search by name, reveal card actions, and pick a game from the
toolbar filter. [Open the full-quality MP4](docs/showcase/library-tour.mp4).

### Player: play and inspect clips

![Clippiz player tour](docs/showcase/player-tour.gif)

Play a clip in the built-in player and open the details drawer for resolution,
frame rate, codecs, bitrate, size, and path. [Open the full-quality MP4](docs/showcase/player-tour.mp4).

### Settings: tune capture and record a hotkey

![Clippiz settings and hotkey tour](docs/showcase/settings-tour.gif)

Move between settings tabs, adjust audio options, and record a new save
shortcut in the shortcut dialog. [Open the full-quality MP4](docs/showcase/settings-tour.mp4).

The showcase recordings use generated placeholder gameplay clips in an isolated
library; no personal clips or app data are shown. Details are in
[`docs/showcase/README.md`](docs/showcase/README.md).

> **Windows (built-in FFmpeg capture):** the native Windows app lives under
> [`windows/`](windows/README.md) and installs in one step with the PowerShell
> command above, `ClippizInstaller.exe`, the portable `Clippiz.exe`, or
> `windows\install.cmd` from a source checkout. It uses built-in FFmpeg
> `gdigrab` capture with a rolling replay buffer by default (OBS Studio is
> optional legacy only), and provides the gallery with
> search/sort/favorites/multi-select,
> category styles, trimming, merging clips, storage retention, tray save-last
> extras, hotkey, full-desktop or specific-window capture source, a rich player
> with Save frame/resume/hotkeys, tabbed settings, per-app profiles/clip name
> templates, single-instance IPC, multi-clip clipboard sharing, broader CLI
> commands (`status`, capture control, `reload`, `clips`, `doctor`,
> `save --seconds`), a refined dark-navy gallery/player/settings UI with a
> personalizable `theme/` folder (accent/colors/app name/icon/background and
> live Settings reload), hardened frozen-exe startup/IPC/worker paths, and a
> standalone bundled exe plus one-step installer.

---

## Features

- **Replay buffer** using the vendored `gpu-screen-recorder` 6.2.4 engine
  (`vendor/usr/bin/gpu-screen-recorder`) controlled over its Unix IPC socket.
- **Background daemon** (`./clippiz daemon`) that owns one capture
  process, survives closing the gallery window, sends desktop notifications on
  save, and auto-recovers the capture if it crashes. **Stop capture** in the
  gallery status bar (or `./clippiz stop-capture`) stops recording,
  clears the replay buffer, and keeps the daemon running; **Start capture**
  (`start-capture` / `restart`) resumes it. Stopping does not accidentally
  start again on crashes or settings reloads.
- **No accidental recording on launch**: opening Clippiz starts the
  background daemon/tray in the **Capture stopped** state and does not launch
  the recorder or portal picker; click **Start capture** in the gallery when
  you are ready to record. An explicit `start-daemon` or a cold `save` hotkey
  still starts capture/picker as those commands request.
- **Recording source selector**: choose **Full Screen** (existing monitor /
  Portal behavior) or **Specific App / Game** in **Settings → Capture**.
  Specific App/Game lists currently running niri application windows (app id
  and title), refreshes automatically every 2 seconds or via **Refresh**, and
  persists the selected window (`capture_mode`, `capture_window_*`). On niri
  Wayland the capture uses the portal plus niri's **Dynamic Cast Target**:
  choose **niri Dynamic Cast Target** once in the screen picker, then
  Clippiz switches the stream to the selected window and verifies it. If a
  monitor/window was picked by mistake or the selected app closes, capture
  stops with a clear error—never falling back to Full Screen. The active
  source is shown in the gallery status bar while recording.
- **System tray icon**: the background daemon registers a StatusNotifierItem
  tray icon, so it stays in the tray when the gallery is closed and even while
  recording is stopped. A green dot appears on the app symbol while recording
  is active; there is no dot when stopped, starting, or on error. Left-clicking
  the tray icon opens/focuses the gallery; right-clicking opens a menu with
  **Open Clippiz**, **Save Clip**, **Save Last → 30/60 seconds**,
  **Start/Stop Capture**, **Open clips folder**, and **Quit Clippiz**. Save
  actions work without opening the window, the tray tooltip shows the most
  recent clip name, and Quit closes the gallery, stops capture, and exits the
  daemon (removing the tray icon). Requires a StatusNotifierWatcher host such
  as Quickshell, KDE Plasma, or Waybar with a tray module.
- **Save clips** from the gallery button, the CLI, or a niri keybinding
  (default `Mod+Shift+S`). Whole buffer or the last N seconds. If the daemon
  is not running yet, `./clippiz save` (the hotkey) starts it
  automatically and waits up to 40 s for the portal picker/first capture.
- **Clip gallery**: compact 16:9 thumbnail cards (ffmpeg, cached at up to
  320px wide in `cache/thumbs/`), duration/size/date metadata, one-click Save
  Clip, search by clip/category name, sort modes, multi-select batch
  move/delete, star/favorite clips with a **★ Favorites** filter, right-click
  context menu (Play, Share, Open in folder, Copy path, Rename, Move, Delete),
  and search/sort/filter state persisted across launches. Also capture status with
  retry when the portal picker is canceled, delete with confirmation, open
  clips folder, and a **built-in player**: play/pause, skip back/forward 10 s,
  frame-by-frame stepping, clickable/draggable progress bar, time display,
  volume slider, mute, fullscreen, loop playback, playback speed
  (0.25×/0.5×/1×/1.5×/2×), per-clip resume position, remembered window
  size/fullscreen, media info (resolution, fps, codecs), a **Save frame**
  button that exports the current frame as a JPEG next to the clip, and
  optional/configurable keyboard shortcuts (defaults: `Space` play/pause,
  `←`/`→` skip 10 s, `M` mute, `F` fullscreen, `Home`/`End` jump). It uses
  FFmpeg for video frames and `ffplay` for audio; if FFmpeg is unavailable it
  falls back to an external player. New cards slide in with a short stagger,
  previews fade in when ready, and hover/focus states give lightweight
  feedback.
- **Clip categories**: create categories from the gallery (with optional color
  and icon), filter with the top **All clips / Uncategorized / ★ Favorites /
  category chips**, and browse clips grouped into category sections in the grid
  with a small white title bar showing each category name and count. Clicking a
  specific category chip shows only clips from that category. Use **Move** on
  any clip card or **drag a clip thumbnail onto a category chip or section
  header** to move it. Dragging a selected card moves all selected clips.
  Color/icon styles are stored in `config/category_meta.json`, shown on chips,
  section headers, cards and clip badges, editable via the **Style** button,
  and preserved through rename (removed with the category on delete).
  Selecting a category reveals **Style**, **Rename**, and **Delete** actions
  next to **New category**; deleting moves any clips inside to Uncategorized
  instead of deleting them. Category folders live under `clips/`; name
  collisions get a ` (2)` suffix and never overwrite a clip.
- **Per-app intelligence**: reads the focused niri window (`is_focused`) when
  saving. **Auto-categorize clips by app is on by default**: each clip is
  placed in a category automatically created for the focused game/app (e.g.
  `Valorant`, `Minecraft`, `Dota 2`); Windows `.exe` names and generic
  Steam/Wine/Proton launcher IDs use the window title so game categories get
  readable names. A filename template with `{app}`, `{title}`, `{date}`,
  `{time}` and `{profile}` placeholders renames new clips safely (collision
  suffix ` (2)`, no overwrite, unsafe characters stripped). Per-app
  **profiles** match by app
  ID wildcard (e.g. `minecraft*`) and/or window-title text, and automatically
  override FPS, replay buffer length, bitrate, encoder/codec, desktop audio,
  microphone, and audio devices while that app is focused. Profile switches
  restart capture (Portal may ask for the screen again); Clippiz's own
  settings/gallery windows are ignored so opening them does not switch
  profiles.
- **Share clips as MP4**: click the **Share** button on a clip card, use
  right-click → **Share (copy MP4 to paste)**, or select multiple cards and
  click **Share selected** in the selection bar. MP4 clips are placed on the
  clipboard as file attachments (`text/uri-list` and GNOME copied-files MIME
  data) so you can press **Ctrl+V** in a chat or email app. Other formats are
  converted in the background with ffmpeg to private cached MP4s
  (`cache/share/`, mode `0600`, reused and pruned automatically); the original
  clips are never modified. Nothing is uploaded — you choose where to paste.
- **Trim clips**: click the scissors button on a clip card or right-click →
  **Trim clip…** to pick start/end times. Clippiz writes a frame-accurate
  H.264/AAC MP4 copy (`<name>-trimmed.mp4`, with ` (2)` collision suffixes) in
  the same category folder using ffmpeg; the original clip is never modified.
- **Merge clips**: select two or more clips and click **Merge selected** in the
  batch action bar to combine them in gallery order into a new
  `<first-name>-merged.mp4` next to the first clip (with ` (2)` collision
  suffixes). Clips are normalized to the first clip's resolution/FPS
  (letterboxed as needed), clips without audio get silent audio, and the
  result is encoded as H.264/AAC MP4 with ffmpeg. Source clips are never
  modified.
- **Clip-saved sound**: a short sound plays after every successful save (gallery
  button, CLI, or hotkey). Choose **Chime**, **Pop**, **Success**, **Custom
  MP3 / audio file**, or **Off** in **Settings → Sounds**, with **Choose…**,
  **Clear**, and **Play** buttons. Custom audio files keep their original
  location and are played with `ffplay` (supports MP3, WAV, OGG, FLAC, M4A,
  AAC, OPUS).
- **Refined dark slate UI**: cool charcoal surfaces with one muted dark-blue
  accent, sharp 16:9 clip cards and thumbnail rails, borderless settings lists
  with quiet uppercase section headings, rounded inline dropdowns and spin
  controls, compact pill switches, subtle dividers, segmented settings tabs
  with one active underline, a collapsible player details drawer, and crisp
  hover/focus/selection states.
- **App theme folder (`theme/`)**: personalize the app from a single editable
  folder inside the app data root (`theme/theme.json` plus optional image
  files). Set `name`, `app_name`, `accent` (plus optional accent overrides),
  `background`, `background_alt`, `surface`, `surface_alt`, `text`, custom
  `icon` (SVG/PNG/JPG/WebP inside the folder), and `background_image`. Missing
  or invalid values fall back safely; paths outside the theme folder are
  rejected. **Settings → About → App theme folder** has **Open folder** and
  **Reload theme** buttons; color/theme changes apply live and icon/app-name
  branding refreshes in open windows.
- **Tabbed settings window**: tabs across the top for Capture, Apps, Encoding,
  Audio, Sounds, Hotkey, Player, Storage and About instead of one long scrolling list.
  Capture source (Portal picker recommended, or direct monitor), replay buffer
  length, FPS, cursor, encoder
  (GPU H.264 / HEVC / AV1, CPU H.264), quality vs CBR bitrate, desktop audio
  and microphone device selection, clip-saved sound, clips folder info, storage retention and
  low-disk warning settings, hotkey change with live validation, and
  optional/changeable built-in player shortcuts.
- **Easy hotkey setup**: click **Record…** in **Settings → Hotkey**, press your
  shortcut and click **Apply**. Clippiz manages the generated binds file in
  `integrations/niri-binds.kdl` and can safely add its include line to
  `~/.config/niri/config.kdl` automatically (validated with `niri validate`
  when available, with a one-time `.clippiz-backup`). No manual niri config
  editing is required; changing the shortcut updates it live.
- **Upgraded library UI**: live stats strip (**Replay buffer**, **Latest
  capture**, **Save shortcut**), header **Open clips folder** button,
  **NEW** badges on recent clips, polished dark cards/controls, **Ctrl+F**
  search focus, and instant refresh when the daemon reports a newly saved clip.
- **Full upgrade list**: see [`upgrades/README.md`](upgrades/README.md) for
  everything changed in the current upgrade batch.
- **Autostart in tray**: optional **Start Clippiz in tray on login** switch in
  Settings → About. It writes/removes an XDG autostart entry
  (`~/.config/autostart/clippiz-arch-desktops.desktop`) launching `clippiz gui --minimized`;
  it opens hidden in the tray with capture still stopped.
- **Notification action**: the "Clip saved" desktop notification offers a
  default **Open clip** action (when the notification server supports actions).
- **Storage management**: optional automatic retention (delete clips older than
  N days and/or keep at most N newest clips) plus a low-disk-space warning;
  retention only removes regular clip files and is applied on daemon startup,
  config reload and after saving a clip.
- **Portal token maintenance**: validates saved portal restore tokens, removes
  empty/oversized/symlink leftovers, keeps token files owner-only, and reports
  token readiness in `status` and `doctor` (portal reuse still depends on the
  desktop portal backend; niri's portal backend may not persist sessions).
- **CLI** with `doctor`, `status`, `save`, `reload`, `clips`, `encoders`, etc.
- **Tests** covering config, gsr command generation, niri binds, CLI, an
  end-to-end daemon test with a fake gsr engine, recording-source/window
  capture selection and failure handling, portal token persistence, clip
  scanning/thumbnails, clip categories/moving and rename/delete, search/sort,
  multi-select, storage retention/disk warnings, built-in and custom MP3
  clip-saved sounds, an Xvfb GUI smoke test, tray icon/StatusNotifierItem
  registration, the downloadable installer/portable archive, and the verified
  downloader.

## Requirements

Already present on your system (the app does not install host packages or
system-wide files):

- Arch Linux x86_64, running a Wayland or X11 desktop
- Python 3 + PyGObject (`gi`) with GTK 4 and libadwaita 1
- `ffmpeg`, `ffprobe`, `ffplay` (thumbnails, duration metadata, built-in
  player video decode and audio playback)
- `notify-send` (optional, desktop notifications)
- For the Wayland picker: PipeWire, `xdg-desktop-portal`, and your desktop's
  ScreenCast backend (see the table above)
- niri 26.04 or newer for niri's automatic shortcut and Dynamic Cast Target
- `gpu-screen-recorder` 6.2.4 **vendored in `vendor/`** (already extracted
  here from the Arch package; no system package needed)

On Arch the host packages are typically:
`gtk4 libadwaita python-gobject ffmpeg`, plus `libnotify` if you want notifications.
The tray icon additionally needs a StatusNotifierWatcher host (Quickshell,
KDE Plasma, or Waybar's tray module). Run `./clippiz doctor` to check
everything.

## Download and install

### GitHub release downloads

From a published GitHub Release
(<https://github.com/zllyforthewin3456/clippiz-desktop/releases>):

```bash
gh release download --repo zllyforthewin3456/clippiz-desktop \
  --pattern '*.run' --pattern '*.tar.gz' --pattern install.sh --pattern SHA256SUMS
sha256sum -c SHA256SUMS
chmod +x clippiz-*-archlinux-x86_64.run
./clippiz-*-archlinux-x86_64.run --no-kms-permission
```

The `download.sh` helper verifies files against `SHA256SUMS` and can run the
installer. Use it with a public mirror or build from source and run it
against `dist/`:

```bash
./packaging/portable/build.sh
./download.sh                 # uses ./dist automatically when no repo is set
```

Useful helper options:

```text
--repo OWNER/REPO    GitHub repository (or CLIPPIZ_REPO)
--version VERSION    Release version (default: latest GitHub release, or bundled)
--base-url URL       Static/release folder URL (or CLIPPIZ_DOWNLOAD_BASE_URL)
--dir DIR            Destination folder (default: ./clippiz-download)
--installer          Download only the .run installer
--archive            Download only the portable .tar.gz
--install            Run the verified installer (extra args after -- are passed)
```

The helper needs `bash`, `curl` or `wget`, `awk`, and `sha256sum`. It stores
the manifest and downloads in the destination folder; it does not start
recording or modify the app's runtime data.

### Prebuilt files

Ready-to-download Arch Linux x86_64 builds are in [`dist/`](dist/) after
running the build, and are attached to tagged releases by the GitHub Actions
workflow:

- **`clippiz-0.1.1-archlinux-x86_64.run`** — recommended single-file
  installer. It installs a per-user app folder, launcher symlink,
  application-menu entry, and icon; no root or system-wide files are used.
  Config, clips, logs, cache, and the portal token stay inside
  `$XDG_DATA_HOME/clippiz-arch-desktops` (usually `~/.local/share/clippiz-arch-desktops`).
- **`clippiz-0.1.1-archlinux-x86_64.tar.gz`** — relocatable folder for
  users who prefer to extract and run `./launch.sh`. It also contains the
  bundled GPU Screen Recorder corresponding source and Arch build files under
  `third_party/gpu-screen-recorder/`.
- **`gpu-screen-recorder-6.2.4-source.tar.gz`** — corresponding source for the
  bundled GPU Screen Recorder 6.2.4 binaries (upstream tag `6.2.4`, commit
  `b54d244b230499cf25c71734dc33b9890790453a`). Arch Linux build files and full
  source/build details are in
  [`third_party/gpu-screen-recorder/SOURCE.md`](third_party/gpu-screen-recorder/SOURCE.md)
  and [`third_party/gpu-screen-recorder/arch/`](third_party/gpu-screen-recorder/arch/).

```bash
(cd dist && sha256sum -c SHA256SUMS)
chmod +x dist/clippiz-0.1.1-archlinux-x86_64.run
./dist/clippiz-0.1.1-archlinux-x86_64.run
```

During installation the `.run` installer asks for system authentication **once**
(via `pkexec setcap`) to grant the bundled `gsr-kms-server` the `CAP_SYS_ADMIN`
permission needed for direct monitor capture, so later **Start capture** with a
direct monitor source won’t ask for authentication. Cancel it to continue with
Portal picker (which needs no permission) and grant it later in Settings if
wanted; use `--no-kms-permission` (or `CLIPPIZ_NO_KMS_PERMISSION=1`) to
skip the prompt entirely. Launch **Clippiz (Arch Desktops)** from your app menu, run
`~/.local/bin/clippiz-arch-desktops`, or use the full path printed by the installer. The
installer supports `--install-dir`, `--bin-dir`, `--no-desktop`, `--no-links`,
`--no-kms-permission`, `--uninstall`, and `--purge`; re-running it updates code
while preserving config and clips (and repeats the one-time capability grant
if the updated recorder binary no longer has it).
See [`packaging/portable/README.md`](packaging/portable/README.md) for all
options and the portable-extraction alternative. Arch/AUR package files are in
[`packaging/aur/`](packaging/aur/README.md) (`clippiz-arch-desktops-git` installing
code under `/usr/lib/clippiz-arch-desktops` and user data under `~/.local/share/clippiz-arch-desktops`).
`doctor` inside the installed app checks the host's GTK and multimedia
dependencies.

The bundle includes GPU Screen Recorder and its license notices. Its exact
corresponding source and the Arch Linux build files are included under
`third_party/gpu-screen-recorder/` and published beside every release as
`gpu-screen-recorder-6.2.4-source.tar.gz`. Clippiz is licensed under
GPL-3.0-only; see [`LICENSE`](LICENSE) and
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md). Rebuild the downloads from
a source checkout with `./packaging/portable/build.sh`; publishing instructions
are in [`packaging/RELEASE.md`](packaging/RELEASE.md).

## First recording

```bash
cd /path/to/clippiz-source-or-extracted-bundle

# 1. Check the environment (does not edit niri or start capture; it may create
#    app-local default config/folders and a temporary write-test file)
./clippiz doctor

# 2. Open the gallery. This starts the background daemon and tray in the
#    "Capture stopped" state; it does not start recording by itself.
./clippiz
```

Click **Start capture** in the gallery status bar when you want to record. If
the Wayland screen picker opens, choose the monitor or window to record. On
X11, Automatic starts with the first monitor. When the status bar turns green
and says **Capturing**, the replay buffer is live.

- Press **Save Clip** in the header (or `Ctrl+S`) to save the last N seconds.
  The clip is written to `clips/` as `Replay_YYYY-MM-DD_HH-MM-SS.mp4` and shows
  up in the gallery automatically.
- Closing the gallery window leaves the daemon running so the hotkey and
  system tray icon still work. Click the tray icon to reopen the gallery. Stop
  everything explicitly with `./clippiz stop-daemon`.
- The hotkey works even before the gallery was opened: `./clippiz save`
  starts the daemon itself. On a fresh start that first triggers the portal
  picker, so choose a monitor once; the clip is saved as soon as capture is
  live (it waits up to 40 s for the picker).

### Automatic niri hotkey setup

Open **Settings → Hotkey**, click **Record…**, press the shortcut you want and
click **Apply**. Clippiz writes the binding to
`integrations/niri-binds.kdl` and adds its include line to
`~/.config/niri/config.kdl` automatically if it is missing. Before replacing
your niri config it validates the candidate with `niri validate` when
available and keeps one backup (`config.kdl.clippiz-backup`). niri ≥ 26.04
reloads the file automatically; you do not need to restart niri. The default
binding is **`Mod+Shift+S`**; it spawns:

```
"<extracted bundle>/clippiz" save
```

You can still enter niri syntax manually in the shortcut field (for example
`Mod+Shift+S`, `Alt+F9`, `Print`). The **Enable automatically** buttons in the
gallery banner and Settings retry the config setup, and `./clippiz
include-line` / `./clippiz hotkey-status` remain available for manual setups.

> If another niri binding already uses your chosen key, choose a different
> hotkey. The automatic setup only appends Clippiz's own include line and never
> changes your existing binds.

If the portal picker fails or keeps reappearing, export the Wayland session
environment to systemd/D-Bus activation at niri startup (for example add
`spawn-at-startup "dbus-update-activation-environment" "--systemd" "WAYLAND_DISPLAY" "XDG_CURRENT_DESKTOP"`
to `~/.config/niri/config.kdl` or run
`dbus-update-activation-environment --systemd WAYLAND_DISPLAY XDG_CURRENT_DESKTOP`
on startup), then log out/in.

## Using the gallery

- **Header**: title + capture status bar (colored dot, state message, **Stop
  capture** while recording/starting, **Retry capture** on error, **Start
  capture** after stopping, current hotkey), **Save Clip** button, **Open clips
  folder**, **Settings**, and a refresh button. Stopping clears the replay
  buffer and disables Save Clip until you start capture again; the daemon stays
  running.
- **Stats strip**: three live cards showing the replay buffer settings, the
  latest saved clip (name, time and size), and the current save shortcut.
- **Hotkey banner**: only appears if automatic niri setup could not complete,
  with **Enable automatically**, **Copy include line** and **Open settings**.
- **Instant new clips**: when a clip is saved by hotkey, tray or CLI, the
  daemon status update immediately refreshes the grid; newly saved clips also
  get a **NEW** badge and highlight for five minutes. Thumbnails appear first,
  with duration filled in as soon as probing finishes.
- **Search, sort and multi-select**: use **Search clips by name or category**
  above the grid and the **Sort** menu (newest/oldest, name A–Z/Z–A, largest/
  smallest). Select one or more checkboxes on clip cards to reveal the batch
  action bar for moving/deleting multiple clips at once; use **Clear** to
  deselect. Search, sort and the selected category/filter persist across app
  launches. Search and sort only change the visible view.
- **Favorites and clip context menu**: click the ★/☆ button on a clip card to
  add/remove a favorite and use the **★ Favorites** filter; favorites
  are stored privately in `config/favorites.json` and survive moves/renames.
  Right-click a clip card for **Play**, **Share (copy MP4 to paste)**,
  **Open in folder**, **Copy path**, **Rename…**, **Add/Remove favorite**,
  **Move to category…**, and **Delete…**.
- **Clip cards**: click a thumbnail or **Play** to open the built-in player
  window with a control bar: play/pause, 10-second skip, previous/next frame,
  playback speed, draggable progress bar, time display, volume slider, mute,
  loop, fullscreen, and an info line with resolution/FPS/codecs. Player
  volume/mute, window size/fullscreen, and per-clip resume positions are
  remembered across opens. **Move** (folder icon) moves a clip into a category; **folder** opens
  `clips/`; trash icon deletes after confirmation. Cards show duration, file
  size, date, filename and a category badge when categorized.
- **Categories**: use the chip row above the grid (All clips / Uncategorized /
  ★ Favorites / each category) to filter; selecting a category shows only its
  clips. The grid groups clips under category sections headed by a small white
  bar with the category name and clip count. **New category** creates a folder
  under `clips/`. The move dialog lists Uncategorized and every category, plus
  **New category…** to create one and move the clip into it in a single step.
  Select a category (or click its section header) to show **Style**, **Rename**
  and **Delete** next to **New category**; deleting a category asks for
  confirmation and moves its clips to Uncategorized (clips are not deleted).
- **Clip-saved sound**: after each successful save, the daemon plays the sound
  selected in **Settings → Sounds** (Chime, Pop, Success, Custom MP3/audio
  file, or Off), so it works for the Save Clip button, CLI, and niri hotkey
  alike. Pick your own file with **Choose…**; the selected path is saved in
  `config.json` as `save_sound_file`.
- **Player keyboard shortcuts**: optional and editable in **Settings → Player
  shortcuts**. Defaults: `Space` play/pause, `Left` back 10 s, `Right`
  forward 10 s, `Home`/`End` jump to start/end, `M` mute, `F` fullscreen.
  There is a master switch plus a key/`Disabled` choice for each
  action; changes apply to an open player immediately where possible and to
  new player windows. Clicking the video also toggles play/pause.
- Keyboard shortcuts in the gallery: `Ctrl+S` save clip, `Ctrl+,` settings,
  `F5` refresh.
- If the portal dialog is canceled, the status bar shows an error and a
  **Retry capture** button opens the picker again.

### Settings window

Changes are collected locally, validated, written atomically to
`config/config.json`, the niri binds file is regenerated, and the running
daemon is asked to reload. Only capture-affecting changes restart
gpu-screen-recorder; changing the hotkey, sounds, storage/retention, gallery,
player or autostart settings does not restart capture. Switching focus to a
profile that only changes category/name does not restart capture, while
editing/saving profile definitions reloads config and may restart capture.

- **Capture**: **Recording source** (**Full Screen** or **Specific App /
  Game**); Full Screen source (Portal picker / first monitor / detected
  monitors); Specific App/Game window selector with **Refresh** and a live
  list of running niri windows (app id + title), an unavailable-window warning,
  and an explanation of the niri Dynamic Cast Target step (the list also
  auto-refreshes every 2 seconds); **Direct monitor permission** row (shows
  whether `gsr-kms-server` has `CAP_SYS_ADMIN`; **Grant…** runs `pkexec setcap`
  with a one-time admin authentication so direct monitor capture does not
  prompt on every start — enter your Linux account password, not the root
  password, and see [`bugs/known-issues.md`](bugs/known-issues.md) if PAM
  `faillock` has temporarily locked the account); replay buffer seconds
  (2–3600 in UI), FPS (15–240), record cursor.
- **Apps**: **Auto-categorize clips by app** is enabled by default (turn it
  off to keep all clips in `clips/`), set a **Clip filename
  template** (placeholders `{app}`, `{title}`, `{date}`, `{time}`, `{profile}`;
  leave empty to keep gsr's filename), enable/disable **per-app profiles**,
  and add/edit/delete profiles. Each profile matches by **App ID** (supports
  `*` wildcards, case-insensitive) and/or **Window title contains** text;
  the first matching profile wins. Optional overrides cover category, FPS,
  replay buffer length, bitrate, encoder/codec, desktop audio, microphone, and
  output/input audio device; 0 or “Use global” inherits the main tabs. A
  matching profile is applied automatically when that app is focused (capture
  restarts only when the profile changes effective capture settings; `status`
  shows the active profile plus effective capture values). Profiles that only
  set a category/name share the default capture settings and do not restart
  capture when focus switches between them.
- **Encoding**: GPU — H.264 / HEVC / AV1, CPU — H.264 (x264). If
  `gsr --info` does not report a codec it is marked unavailable. Rate control:
  **Auto (constant quality)** with quality preset, or **CBR** with bitrate in
  kbps. Default is CBR 20000 kbps. Changing the encoder restarts capture.
- **Audio**: record desktop audio and/or microphone, with optional specific
  device selection (default output/input follow the system defaults; outputs
  and microphones are listed via `gpu-screen-recorder --list-audio-devices`).
  AAC 160 kbps is used when any audio is enabled; changing audio devices
  restarts capture.
- **Sounds**: choose the sound played on every successful clip save (Chime,
  Pop, Success, Custom MP3/audio file, or Off), pick an MP3/audio file with
  **Choose…** / **Clear** for the custom option, and use **Play** to preview
  the selection. Changing the sound does not restart capture.
- **Hotkey**: click **Record…** and press a shortcut, or type niri syntax
  manually (e.g. `Mod+Shift+S`, `Alt+F9`, `Print`). Invalid values are rejected
  before saving; Apply validates with `niri validate` when available. The
  **Enable automatically** button adds Clippiz's include line to your niri
  config safely (with backup/validation), and the generated binds path is shown
  here.
- **Player shortcuts**: enable/disable all in-player keys and choose a key (or
  `Disabled`) for play/pause, skip back/forward 10 s, mute, fullscreen, jump to
  start and jump to end. Duplicate player keys are rejected on Apply. These
  settings never restart capture.
- **Clips**: shows the clips folder and opens it.
- **Storage**: set how many days to keep clips (0 = forever), the maximum
  number of clips to keep (0 = unlimited), and the low-disk warning threshold
  in GB (0 = off). Changes apply on the next daemon reload/save and never
  restart capture.
- **About**: version info and **Start Clippiz in tray on login** (XDG autostart
  entry for `gui --minimized`; no auto-recording).
- **Reset**: loads defaults into the window; click Apply to save.

Changing Portal/capture settings may show the portal picker again unless the
restore token works (see `bugs/known-issues.md`).

## Command line

Run via `./clippiz` (root Python entrypoint) or `./bin/clippiz`
(wrapper). Both work from any directory and handle spaces in the path.

| Command | Description |
|---|---|
| `./clippiz` / `./clippiz gui` | Open the clip gallery; starts the daemon stopped (does not record until **Start capture**) |
| `./clippiz gui --minimized` / `./clippiz --minimized` | Start hidden in the system tray (used by login autostart) |
| `./clippiz start-daemon [--json]` | Start the daemon in the background if needed |
| `./clippiz stop-daemon` | Stop the daemon and capture, waiting for shutdown |
| `./clippiz daemon` | Run the daemon in the foreground |
| `./clippiz status [--json]` | Show daemon/capture state |
| `./clippiz save [N] [--seconds N] [--quiet]` | Save the buffer (or last N seconds) via the daemon |
| `./clippiz reload` | Re-read config, update binds, restart capture if needed |
| `./clippiz restart` | Restart gsr capture (re-opens the portal picker) |
| `./clippiz stop-capture` | Stop recording/replay buffer but keep the daemon alive |
| `./clippiz start-capture` | Resume recording after `stop-capture` |
| `./clippiz include-line` | Print (and regenerate) the niri include line |
| `./clippiz hotkey-status [--json]` | Show whether niri includes the binds file |
| `./clippiz enable-hotkey [--json]` | Safely add Clippiz's include line to niri config automatically |
| `./clippiz disable-hotkey [--json]` | Safely remove Clippiz's include line from niri config |
| `./clippiz clips [--json] [--category NAME] [--uncategorized] [--search TEXT] [--sort MODE] [--limit N] [--favorites] [--recent DAYS] [--older-than DAYS] [--min-size B] [--max-size B] [--with-duration] [--paths]` | List/filter/sort saved clips |
| `./clippiz stats [--json]` | Show clip count, total size, recent clips and category breakdown |
| `./clippiz import FILE... [--category NAME] [--move] [--json]` | Copy or move external video clips into the library |
| `./clippiz cleanup [--json]` | Remove stale temp/share caches, orphan category styles and player positions |
| `./clippiz retention [--apply] [--json]` | Dry-run or apply configured clip retention/max-count rules |
| `./clippiz trash [list|restore ID|empty --yes|prune --days N --yes] [--json]` | Manage reversibly deleted clips |
| `./clippiz share CLIP... [--json]` | Prepare shareable MP4 path(s) (converting non-MP4 into cache) |
| `./clippiz export-catalog [FILE]` | Export a JSON catalog of clips, durations, favorites, stats and category styles |
| `./clippiz export-clips DEST CLIP... [--json]` | Copy clips to a folder with `clippiz-export.json` metadata manifest |
| `./clippiz duplicates [--json]` | Find byte-identical duplicate clips by size + SHA-256 |
| `./clippiz autostart [status|on|off] [--json]` | Inspect or toggle the XDG login autostart entry |
| `./clippiz positions [list|clear CLIP|clear --all --yes] [--json]` | Inspect or clear saved player resume positions |
| `./clippiz restore-config [--json]` | Restore settings from `config/config.json.bak` |
| `./clippiz logs [--which daemon|gui|gsr|all] [--lines N] [--json]` | Show recent log lines |
| `./clippiz config list|get KEY|set KEY VALUE|reset|export|import|diff FILE [--json]` | Inspect, update, reset, compare or back up settings |
| `./clippiz theme-status [--json]` | Show active theme name/app_name/colors/icon/background paths |
| `./clippiz favorites [list|add CLIP|remove CLIP|toggle CLIP] [--json]` | Manage starred clips from the CLI |
| `./clippiz open-folder [--category NAME] [--print-only]` | Open the clips/category folder in the file manager |
| `./clippiz play [CLIP] [--loop] [--mute] [--json]` | Play a clip (newest by default) in an external player |
| `./clippiz clip-info [CLIP] [--hash] [--json]` | Show path, size, duration, category, favorite, resume time and optional SHA-256 |
| `./clippiz rename CLIP NEW_NAME [--json]` | Safely rename a clip without overwriting an existing file |
| `./clippiz move CLIP [CATEGORY] [--json]` | Move a clip into a category (omit category for Uncategorized) |
| `./clippiz frame CLIP [POSITION] [--output-dir DIR] [--json]` | Extract a JPEG frame at POSITION seconds |
| `./clippiz thumbnail CLIP [--output FILE] [--json]` | Generate a JPEG thumbnail for a clip |
| `./clippiz trim CLIP START END [--output-dir DIR] [--json]` | Create a trimmed MP4 clip from START..END seconds |
| `./clippiz merge CLIP... [--output-dir DIR] [--output-name NAME.mp4] [--json]` | Merge clips in order into a normalized MP4 |
| `./clippiz duplicate CLIP [--name NAME] [--json]` | Copy a clip beside itself with collision-safe naming |
| `./clippiz categories [list|create|style|rename|clear-empty|delete] ...` | Manage category folders, styles and counts |
| `./clippiz encoders` | Show gsr codecs and available encoder choices |
| `./clippiz doctor` | Environment/config check with warnings and failures |
| `./clippiz --version` | Print version |

Examples:

```bash
./clippiz start-daemon
./clippiz status
./clippiz save 30          # save only the last 30 seconds
./clippiz clips
./clippiz doctor
./clippiz stop-daemon
```

## Project layout

Everything lives under the extracted bundle or source-checkout root:

```
clippiz                   executable Python entrypoint (also niri hotkey target)
bin/clippiz               thin wrapper around ./clippiz
download.sh               verified release downloader (verifies SHA256SUMS)
install-windows.ps1       one-command Windows GitHub installer bootstrap
install-windows.cmd       double-click launcher for the Windows bootstrap
LICENSE                   GPL-3.0-only project license
THIRD_PARTY_NOTICES.md    bundled GPU Screen Recorder notice
dist/                     built .run installer, .tar.gz archive, download.sh, checksums
packaging/portable/       release builder, installer template, icon, install guide
packaging/aur/            Arch package recipe, launcher, and desktop entry
packaging/RELEASE.md      how to publish a hosted release
.github/workflows/        Linux test, Windows test/build, and tag-triggered release workflows
src/clippiz/              application package
  __init__.py             version
  paths.py                all project-local paths; CLIPPIZ_ROOT isolation; private runtime dirs/files
  safe_fs.py              atomic no-replace clip moves/renames (symlink-safe)
  config.py               defaults, validation, JSON load/save
  gsr.py                  gpu-screen-recorder command builder + IPC client
  daemon.py               background capture daemon + Unix socket API
  client.py               daemon client helpers (ensure_daemon, request…)
  niri.py                 generated niri binds include file
  cli.py                  CLI commands
  gallery.py              GTK4/libadwaita clip gallery window
  player.py               built-in GTK4 clip player (speed, loop, volume, stepping, resume)
  player_state.py         private per-clip resume positions (config/player_positions.json)
  settings.py             GTK4/libadwaita settings window
  tray.py                 StatusNotifierItem system tray icon (green dot while recording)
  window_capture.py       niri window listing + focused window + Dynamic Cast Target binding
  app_intelligence.py     per-app profile matching, clip naming templates, auto-categories
  categories.py           clip category folders, safe moves, color/icon metadata
  sounds.py               built-in clip-saved sounds and async playback
  share.py                clipboard MP4 sharing + private non-MP4 conversion
  trim.py                 frame-accurate clip trimming into new MP4 files
  frame.py                extract still JPEG frames from clips
  merge.py                normalize and concatenate selected clips into one MP4
  maintenance.py          clip retention + low-disk-space warnings
  favorites.py            persistent favorite-clip markers (config/favorites.json)
  autostart.py            XDG login autostart entry (gui --minimized)
  theme.py                shared default palette + dynamic app-theme loader/CSS + logo widget
  theme_config.py         user theme folder loader, color helpers, validation
  assets/clippiz.svg      app logo used in headers
  assets/sounds/          bundled WAV samples (chime, pop, success)
vendor/usr/bin/           vendored gpu-screen-recorder 6.2.4 + helpers + man pages
third_party/gpu-screen-recorder/  corresponding source + Arch build files + SOURCE.md
config/config.json        settings (created on first run)
config/category_meta.json category color/icon styles (created when styled)
config/portal_token       portal restore token created by gsr after a picker session
clips/                    saved clips (MP4)
integrations/niri-binds.kdl  generated niri hotkey binds file
run/                      daemon/gsr Unix sockets, lock and pid files
logs/                     daemon.log, gsr.log, gui.log, ffplay.log, test logs
cache/thumbs/             generated clip thumbnails
cache/share/              private converted MP4 copies for clipboard sharing
cache/xdg/                XDG cache/config redirected for gsr
windows/                  native Windows app with built-in FFmpeg capture (see windows/README.md)
theme/                    app theme folder (theme.json, README, custom icon/background)
tests/                    unittest suite; artifacts go under tests/tmp/
docs/                     architecture and development notes
bugs/                     known issues and workarounds
```

### Environment overrides (mainly for tests)

- `CLIPPIZ_ROOT=/path` — redirect all runtime state (config, clips, run,
  logs, cache, integrations) to another folder while the code, root entrypoint
  path, and vendored gsr lookup come from that root. Used by the test suite so
  the real app data is untouched.
- `CLIPPIZ_NO_AUTOSTART=1` — gallery does not auto-start the daemon.
- `CLIPPIZ_NO_TRAY=1` — disable the daemon's StatusNotifierItem tray icon
  (tests use this to stay off the real session tray).
- `CLIPPIZ_NO_SOUND=1` — disable clip-saved sound playback (tests).
- `CLIPPIZ_NON_UNIQUE=1` / `CLIPPIZ_APP_ID=...` — allow parallel GUI
  launches on one session bus (tests).

## Tests

```bash
cd /path/to/clippiz-source-checkout
./tests/run.sh
```

- 209 tests run in ~2 minutes; all artifacts stay under `tests/tmp/` and are
  removed after each test; the packaging test rebuilds `dist/` deterministically
  and verifies checksums before testing the installer and downloader in an
  isolated HOME.
- Coverage: config defaults/normalization/corrupt recovery, hotkey validation,
  gsr command construction, private runtime permissions, niri binds/status and
  apply-time key validation with an isolated XDG config, CLI basics (empty
  `clips --json` → `[]`, status note only when niri include is missing),
  isolated end-to-end daemon flow with a fake gsr engine (start → running →
  save → reload with changed settings → save → stop, plus recovery after one
  fake capture crash, and explicit stop-capture → stays stopped/reload-safe →
  start-capture resume), hotkey-style auto-start save with no pre-running daemon,
  clip scan/duration/thumbnail generation, an offline Xvfb GUI smoke test
  (gallery, compact card sizing/reveal/thumbnail fade, Settings
  validation/apply, `NO_AUTOSTART` blocks Save from spawning a daemon, binds,
  tooltip and thumbnail checks), and an online Xvfb GUI test
  against a real isolated daemon + fake engine (status line, Save Clip creates
  a card, hotkey-only apply does not restart capture, buffer change restarts
  capture, external config reload refreshes gallery config/fps/tooltip, Stop
  capture shows the stopped state, Start capture resumes; plus a GUI test that
  opening the app starts in Capture stopped without spawning gsr and only
  starts recording after Start capture is clicked);
  `test_packaging.py` builds `dist/`, verifies SHA-256 files, installs the
  `.run` with an isolated HOME, validates the desktop entry (when the tool is
  available), checks update preservation, uninstall backup/purge, paths with
  spaces, one-time direct-monitor capability grant via stubbed
  getcap/pkexec/setcap (and its opt-out), and portable `launch.sh` relocation; `test_player_ui.py` probes
  media/scaling and checks the built-in player opening from the gallery,
  autoplay/frame rendering, pause, skip ±10 s, seek, default/remapped/disabled
  player hotkeys, volume, playback speed, frame stepping, loop, resume,
  remembered geometry/fullscreen, media info, and process cleanup under Xvfb; `test_window_capture.py` tests window listing/dynamic
  cast binding, daemon success + selected-window-closed stop, non-dynamic
  picker rejection, missing-window no-spawn, Settings source selector /
  refresh / unavailable window / persistence under Xvfb, and per-app profile
  switching + auto-category/naming end-to-end; `test_app_intelligence.py`
  covers template/config/profile validation, default game auto-category
  naming (Valorant.exe/Steam IDs/titles), focused-window parsing, safe
  naming/category organization, collision handling and symlink/path-traversal
  refusal; `test_safe_fs.py` checks atomic no-overwrite moves/renames and
  symlink refusal; `test_tray.py` checks
  plain/recording tray icons and exercises StatusNotifierItem registration,
  title/icon updates, click activation, and daemon tray state transitions
  under isolated `dbus-run-session` buses; `test_library.py` checks category
  validation, create/move/collision behavior, color/icon metadata
  persistence/rename/delete, sound files/config and sound-player spawning;
  `test_theme_config.py` covers theme palette defaults/derivation, invalid-value
  fallbacks, path-traversal/symlink rejection, and folder template creation;
  `test_theme_ui.py` launches the gallery with a custom color/name/icon theme,
  opens Settings, edits theme.json, and verifies live reload.
  `test_library_ui.py` exercises category sections/filters, styled headers/badges,
  filtering, moving clips, drag payload/drop handling,
  style/new-category/move dialogs, metadata preservation, and the share
  button/clipboard MIME payloads under Xvfb; `test_share.py` checks MP4
  pass-through, private background conversion/cache reuse, failure cleanup,
  cache pruning/symlink safety, and real ffmpeg conversion; `test_trim.py`
  checks trim range validation, safe/collision-free output naming, ffmpeg
  argument construction, temp-file cleanup, symlink/missing-source refusal,
  timeout/error handling, and real ffmpeg trimming; `test_trim_ui.py` opens
  the Trim dialog under Xvfb and verifies the async trim refreshes the gallery;
  `test_frame.py` covers frame filename/collision handling, ffmpeg argument
  construction, temp cleanup, validation/timeout errors, and real JPEG frame
  extraction, while `test_frame_ui.py` clicks the player's Save frame button
  under Xvfb and verifies the saved JPEG; `test_merge.py` checks merge
  normalization command construction, collision-safe output, failure cleanup,
  validation and real ffmpeg merging across sizes/audio, and `test_merge_ui.py`
  verifies Merge selected in the Xvfb gallery.
  Private runtime
  directory/file modes, `.desktop` control-character rejection, downloader
  symlink safety and HTTPS enforcement, and daemon log redaction are covered
  by the config/packaging/autostart tests.
- `tests/fake_engine.py` is the shared fake gpu-screen-recorder (handles
  `--info`/`--version`/`--list-monitors` probes, emits the portal-ready log
  line, serves the IPC `save-replay` request and writes a fake clip).
- Requirements: `ffmpeg` with libx264 and `xvfb-run`; GUI tests are skipped if
  absent. `notify-send` is hidden from PATH in daemon tests so no desktop
  notifications fire.

## Architecture & bugs

- `docs/architecture.md` — processes, sockets, state machine, config keys,
  threading and test strategy.
- `bugs/known-issues.md` — current limitations and workarounds (portal picker
  interactivity, direct monitor permissions, HEVC/AV1 note, built-in player
  behavior, hotkey include step, etc.).

## Privacy & scope

- The app is local only: no analytics, no uploads, no accounts, no network
  requests. `download.sh` contacts the release host only when you run it.
- Config, portal token, daemon state, logs, clips, thumbnails, share
  conversions and integrations use owner-only directories (`0700`) and
  private files (`0600`); existing clips/thumbnails are tightened on startup.
  Avoid sharing raw logs because the recorder can include portal-session
  details in its diagnostics; startup daemon logs no longer dump the config.
- Clips are plain MP4 files in `clips/`; `-exclude-metadata yes` keeps device
  metadata out of the files.
- Bundled third-party binaries are GPL-3.0-only GPU Screen Recorder 6.2.4;
  their corresponding source and build files are included in
  `third_party/gpu-screen-recorder/` and shipped with every release.
- No system-wide installation is used. The `.run` installer is per-user under
  `$XDG_DATA_HOME/clippiz` plus desktop shortcuts; remove it with
  `clippiz-0.1.1-archlinux-x86_64.run --uninstall` (add `--purge` to
  delete config and clips too). For a source/portable folder, stop the daemon
  and delete the folder.
