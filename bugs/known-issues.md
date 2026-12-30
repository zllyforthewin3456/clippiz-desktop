# Known issues & limitations

Last updated: 2026-12-30 (Clippiz 0.1.1)

The app is local-only and everything it creates stays inside its writable
bundle/source folder. Below are the current known limitations,
what causes them, and practical workarounds.

## 1. Portal screen picker needs one interactive confirmation

- **Symptom**: on the very first start (or after changing capture source /
  restarting capture) the capture status stays at `Starting…` /
  "Waiting for screen picker…" until a monitor or window is chosen in the
  `xdg-desktop-portal-gnome` picker dialog.
- **Cause**: gsr's portal backend (`-w portal`) asks the desktop portal for a
  PipeWire screen stream. On a headless/unattended check (no one to click the
  dialog) gsr waits, or times out/cancels with `Start failed`. This was observed
  during automated testing where the picker could not be confirmed.
- **Workaround / what to expect**:
  - On a normal niri desktop session, run `./clippiz`; opening the app
    starts the daemon/tray in **Capture stopped** state and does not record by
    itself. Click **Start capture** (or run `./clippiz start-daemon` /
    `restart`) and pick your monitor in the dialog that appears. The status bar
    turns green ("Capturing") once
    `gsr_capture_portal_start: pipewire negotiation finished` appears in
    `logs/gsr.log`.
  - If you cancel the dialog, the status becomes an error; click **Retry
    capture** in the gallery (or run `./clippiz restart`) to open it
    again.
  - Clippiz passes `-restore-portal-session yes` with a per-mode token file
    (`config/portal_token` or `config/portal_token_window`), cleans invalid
    leftover tokens and keeps valid ones owner-only. gsr writes a new token
    after each successful picker session. Portal restore support depends on
    the portal backend: niri's `xdg-desktop-portal-gnome` currently does not
    persist sessions across fresh recorder starts, so the picker still appears
    whenever a new portal capture session starts. For Full Screen clipping on
    niri, use **First monitor (automatic)** / a specific monitor with the
    one-time direct-monitor permission instead of Portal picker to avoid the
    repeated dialog; Specific App/Game still needs the portal. See issue 2 for
    granting direct-monitor permission once.
  - The niri hotkey (`./clippiz save`) auto-starts the daemon if it is not
    running. On a fresh start this opens the same picker; the command waits up
    to 40 s for capture to become live, then saves the clip. If the picker is
    canceled/times out it exits non-zero and notifies.
- **Typical portal requirement**: `xdg-desktop-portal` and
  `xdg-desktop-portal-gnome` installed and running in the user's Arch + niri
  session.
- **niri/systemd environment fix (recommended)**: if the portal fails or
  asks for the picker again after restarts, make sure niri exports the Wayland
  session environment to systemd/D-Bus activation at startup. Add this to your
  niri config:
  ```kdl
  spawn-at-startup "dbus-update-activation-environment" "--systemd" "WAYLAND_DISPLAY" "XDG_CURRENT_DESKTOP"
  ```
  (or run `dbus-update-activation-environment --systemd WAYLAND_DISPLAY XDG_CURRENT_DESKTOP`
  from niri startup). Then relogin/restart the session.

## 2. Direct monitor capture (`screen` / `monitor:…`) fails without privileges

- **Symptom**: choosing "First monitor (automatic)" or `Monitor HDMI-A-1`
  gives `gsr error: gsr_kms_client_init: kms server died or never started`
  (or asks for polkit authentication and then fails).
- **Cause**: direct KMS capture uses the vendored `gsr-kms-server`, which needs
  `CAP_SYS_ADMIN`. Running as a normal user it either fails immediately or
  triggers a polkit password dialog on every start.
- **Fix (once during install)**: the `.run` installer asks for system
  authentication once and runs `pkexec setcap cap_sys_admin+ep` on the bundled
  `gsr-kms-server`; after that direct monitor capture starts without
  authentication. Cancel the prompt to keep using Portal picker, or pass
  `--no-kms-permission` to skip it. If it was skipped/cancelled (or pkexec is
  unavailable), open **Settings → Capture → Direct monitor permission** and
  click **Grant…** later, or run:
  ```bash
  sudo setcap cap_sys_admin+ep "<bundle root>/vendor/usr/bin/gsr-kms-server"
  ```
  The Settings row and `./clippiz doctor` report whether the capability is
  active. App updates refresh the vendored binary, so re-running the installer
  performs the one-time grant again. The default **Portal picker** capture
  source needs none of this.

  The polkit dialog asks for **your Linux login password for the current user**
  (the normal account shown by `whoami`), **not** the root password. If authentication is
  cancelled or fails, Clippiz shows the error on the Direct monitor permission
  row and does not keep launching `gsr` (which otherwise triggered a new
  password prompt on every restart). After three failed polkit attempts, PAM
  `faillock` temporarily locks the account (default 10 minutes) and even the
  correct password will fail; Clippiz detects the lockout and shows the unlock
  time instead of opening another password prompt. Wait for the lockout to
  expire, reboot, or reset it as root with
  `sudo faillock --user "$USER" --reset`. The `polkit-1` entries in
  `faillock --user "$USER"` identify polkit prompts (for example direct-monitor
  `gsr-kms-server` or the **Grant…** `setcap` request), not a display-login
  failure.

## 3. Changing capture settings can re-open the portal picker

- **Symptom**: clicking **Apply** in Settings after changing buffer length,
  FPS, encoder/quality, audio or cursor restarts gpu-screen-recorder; with
  Portal capture the picker may appear again unless the portal restore token
  works.
- **Cause**: gsr's replay mode requires restarting the process for those flags;
  only hotkey-only changes reload without restarting capture.
- **Workaround**: pick the screen if prompted; if the dialog is canceled, use
  **Retry capture**. Consider finalizing capture/encoder settings while the
  desktop is attended. Hotkey-only changes never interrupt capture. Direct
  monitor capture (with the one-time permission from issue 2) does not use the
  portal picker.

## 4. HEVC / AV1 on AMD may show black bars in some players

- **Symptom**: clips encoded with GPU HEVC or AV1 can play with wrong
  dimensions/black bars or fail in some players/editors.
- **Cause**: known gpu-screen-recorder note for AMD hardware encoding
  (padded alignment). H.264 is the most compatible choice.
- **Workaround**: keep GPU **H.264** (the default) unless you need HEVC/AV1.
  Clips still play locally in the built-in player (or an external player) in
  most cases; test one clip before relying on HEVC/AV1.

## 5. Built-in player uses FFmpeg decoding and `ffplay` audio

- **Symptom**: playback opens a Clippiz player window with its own
  controls instead of a GStreamer media widget.
- **Cause**: GStreamer playback plugins (`gst-plugins-good/bad/libav` and
  `gtk4paintablesink`) are often not installed by default, so GTK's media
  widget cannot be relied on. The built-in player instead decodes video frames with
  `ffmpeg` (scaled to at most 960x540) and plays the audio stream through a
  separate audio-only `ffplay -nodisp` process, pressing both in step.
- **Features**: play/pause, skip back/forward 10 s, clickable/draggable
  progress bar, current/total time, mute, fullscreen, and optional keyboard
  shortcuts with defaults `Space` play/pause, `Left`/`Right` skip 10 s, `M`
  mute, `F` fullscreen, `Home`/`End` jump to start/end. **Settings → Player
  shortcuts** has a master enable switch and a per-action key selector
  (including `Disabled`); duplicate keys are rejected and changes never restart
  capture. Clicking a clip opens the player inside Clippiz; closing the
  gallery closes its player window.
- **Limitations**: audio is best-effort: if no audio output device is
  available the video still plays silently (audio errors go to
  `logs/ffplay.log`). If `ffmpeg`/`ffprobe` are missing, playback falls back to
  an external `ffplay`/`mpv`/`xdg-open` window. Frames are decoded in software
  at up to 960x540 (CPU use scales with resolution/FPS).

## 6. niri hotkey requires adding one include line manually

- **Symptom**: pressing the hotkey does nothing until niri is told to load the
  generated binds file. The gallery shows a banner ("Hotkey not active in
  niri yet").
- **Cause**: by design the app never edits `~/.config/niri/config.kdl`; it
  only generates `<project>/integrations/niri-binds.kdl` and reads the niri
  config to report status.
- **Workaround**: add this line once to `~/.config/niri/config.kdl` (copy it
  from the gallery banner or Settings → Hotkey, or run
  `./clippiz include-line`):
  ```kdl
  include optional=true "<bundle root>/integrations/niri-binds.kdl"
  ```
  niri ≥ 26.04 reloads the included file automatically when the hotkey is
  changed in Settings. If another binding already uses the same key, niri
  reports a duplicate binding error; pick a different hotkey in Settings
  (e.g. `Alt+F9`, `Mod+Shift+F9`). Changing the hotkey works without a niri
  restart only when the include line is already present.

## 7. `doctor` warns about optional / missing pieces

- `./clippiz doctor` never installs anything, edits niri config or starts
  capture. It may create the app's directories/default config and briefly
  writes then removes a project-local permissions probe; if the config JSON is
  corrupt it backs it up and restores defaults. Typical warnings that are safe
  to ignore depending on setup:
  - `gsr-kms-server` lacks `CAP_SYS_ADMIN` → only matters for direct monitor
    capture (portal default works); grant it once from Settings → Capture →
    Direct monitor permission.
  - Portal includes not found → only matters for portal capture.
  - `notify-send` / `xdg-open` / `ffplay` missing → desktop notifications or
    opening clips may be limited.
  - niri include line not present → hotkey not active yet (see issue 6).
  - No `config/portal_token` → normal until the first successful portal
    picker selection.

## 8. Replay buffer lives in RAM

- **Symptom**: up to `buffer_seconds` of encoded video is kept in memory
  (`-replay-storage ram`).
- **Cause**: this is the low-overhead, instant-save design; RAM use grows with
  buffer length, FPS, resolution, quality/bitrate.
- **Workaround**: keep the buffer at 30–60 s for 1080p60/1440p; reduce FPS,
  buffer length or bitrate if memory use is a concern. Clips are only written
  to `clips/` when saved.

## 9. `rate_mode` in an existing config stays `auto`

- **Symptom**: if `config/config.json` was created by an older build before
  27 Dec 2026, it may still contain `"rate_mode": "auto"` even though new
  defaults use CBR 20000 kbps.
- **Cause**: existing user config is preserved and not overwritten on upgrade.
- **Workaround**: choose **CBR** in Settings → Encoding, or use **Reset
  settings** and Apply. Delete `config/config.json` to regenerate defaults
  (your clips are unaffected).

## 10. Window close leaves the capture daemon running (intentional)

- **Symptom**: closing the gallery window does not stop the hotkey/replay
  buffer; `./clippiz status` still reports the daemon running.
- **Cause**: the daemon is independent so clipping works without the gallery
  open.
- **Workaround**: click **Stop capture** in the gallery status bar (or run
  `./clippiz stop-capture`) to stop recording and clear the replay buffer
  while keeping the daemon available; resume with **Start capture** /
  `./clippiz start-capture`. To stop everything, run
  `./clippiz stop-daemon` (it waits for the process to exit). Removing
  the app folder requires stopping the daemon first.

## 11. First launch behavior

- Opening the gallery (`./clippiz`) starts the background daemon/tray in the
  **Capture stopped** state unless `CLIPPIZ_NO_AUTOSTART=1` is set; it does
  not start gsr or open the portal picker until **Start capture** or an
  explicit `start-daemon` / cold `save` hotkey requests capture. Use
  `CLIPPIZ_ROOT=<temp>` for tests and `./clippiz stop-daemon` to stop
  everything. Running a second gallery process forwards to the existing one
  (single-instance `Gtk.Application` id `app.clippiz.ArchDesktops`).

## 12. Recorder diagnostics can contain portal-session details

- gpu-screen-recorder 6.2.4 writes the portal restore token in a diagnostic
  message. Clippiz restricts `config/`, `logs/`, and `run/` to owner-only
  access (directories `0700`, sensitive config/token/log files `0600`), tightens
  permissions when the app starts and after a portal session becomes ready,
  removes empty/oversized/symlinked token leftovers, and reports whether a
  usable token is saved in `status` and `doctor`.
- **Workaround**: avoid sharing `logs/gsr.log` or the portal token file
  unredacted. Portal restore token reuse depends on the portal backend (see
  issue 1).

## 13. System tray icon needs a StatusNotifierWatcher host

- The background daemon registers a StatusNotifierItem (`tray.py`) so the icon
  stays visible after closing the gallery and while capture is stopped; a
  green dot on the icon means recording is active. Left-clicking the icon
  opens the gallery. Right-clicking opens a DBusMenu with **Open Clippiz**,
  **Save Clip**, **Start/Stop Capture**, and **Quit Clippiz**; Save Clip works
  without opening the window, Start/Stop Capture toggles the replay buffer,
  and Quit closes any gallery windows, stops capture/recording, shuts down the
  daemon, and removes the tray icon (a full app quit, not just Stop capture).
- A tray host implementing `org.kde.StatusNotifierWatcher` must be running
  (such as Quickshell, KDE Plasma, or Waybar with a tray module).
  Without one, capture still works and the icon simply has nowhere to appear;
  the daemon retries registration and will show the item when a watcher
  appears.
- `CLIPPIZ_NO_TRAY=1` disables the tray icon (used by automated tests).
  If the daemon is stopped with `stop-daemon`, the icon disappears; if the app
  is running in the background with capture stopped, the tray icon remains
  without the green dot.

## 14. Clip-saved sounds and category folders

- **Clip-saved sound**: the daemon plays the sound selected in
  **Settings → Sounds** (`chime`, `pop`, `success`, `custom`, or `off`) after
  every successful save. Built-in samples are WAV files bundled in
  `src/clippiz/assets/sounds/`; a custom sound is any existing MP3/audio file
  (MP3, WAV, OGG, FLAC, M4A, AAC, OPUS) chosen with **Choose…** and stored by
  absolute path in `save_sound_file` (the file is not copied; if it is moved or
  deleted, Sound Apply rejects it or saves fall back silently). Built-ins use
  the first available of `pw-play`, `paplay`, `ffplay`, or
  `canberra-gtk-play`; custom files prefer `ffplay` for MP3 support. On a
  system without any audio player or with no working audio output, saves still
  succeed silently. `CLIPPIZ_NO_SOUND=1` disables sounds (tests). Changing
  the sound does not restart capture.
- **Categories** are ordinary subfolders of `clips/` (one level deep);
  uncategorized clips stay directly in `clips/`. Names cannot contain `/`, `\\`,
  start with `.`, be `.`/`..`, contain control characters, or exceed 48
  characters. Moving a clip into a folder that already has a clip with the
  same filename adds ` (2)`, ` (3)`, … instead of overwriting. Select a
  category to reveal **Rename** and **Delete**; renaming keeps the clips in
  the renamed folder, and deleting a category moves its clips safely to
  Uncategorized before removing the folder (non-file items inside a category
  are refused so nothing is recursively deleted).

## 15. Specific App/Game capture uses niri Dynamic Cast Target

- **Platform**: Clippiz targets Arch Linux + niri Wayland. gsr 6.2.4 can
  capture a window by id only on pure X11; on Wayland it supports single-window
  capture only through the xdg-desktop-portal picker. There is no portal API
  for an app to preselect a specific window id.
- **How Specific App/Game works on niri**: Settings lists running windows via
  `niri msg --json windows` (refreshes every 2 seconds / **Refresh**). When
  starting capture, choose **niri Dynamic Cast Target** in the portal screen
  picker. Clippiz then runs
  `niri msg action set-dynamic-cast-window --id <selected-id>` and verifies the
  cast target is that window. If the picker selection is a monitor or static
  window instead, or the selected window disappears, Clippiz stops
  capture with an explicit error—never silently falling back to Full Screen.
  If the target window closes while recording, niri clears the stream and the
  daemon stops capture with “Window capture stopped”.
- **Limitations**: this mode requires niri (Wayland) and a portal backend that
  offers window capture plus Dynamic Cast Target; other Linux desktops or
  non-niri sessions show an explanation in Settings and keep Full Screen
  working. The portal picker appears when no reusable window-mode restore token
  exists (`config/portal_token_window`). All niri dynamic casts share one
  target, so switching target affects other dynamic-cast consumers. Capture
  uses the existing video/audio encoder settings unchanged.

## 16. Storage retention and low-disk warnings

- **Retention** is configured in **Settings → Storage**: delete clips older
  than N days (`retention_days`, 0 = keep forever) and/or keep at most N clips
  (`max_clips`, 0 = unlimited). Oldest clips beyond the limits are removed by
  the daemon on startup, on config reload, and after saving a clip.
- Only regular clip files (`mp4`, `mkv`, `mov`, `webm`) directly in `clips/` or
  in one-level category folders are considered. Category folders, non-video
  files, symlinks and other paths are never removed.
- **Low disk space warning** (`min_free_space_gb`, default 1; 0 = off) shows a
  warning in the gallery and logs a warning when the clips filesystem has less
  free space than the configured threshold. It does not automatically delete
  clips unless retention/max-clips rules are configured.

## 17. Trimmed clips are re-encoded to H.264/AAC MP4

- **Symptom**: trimming a clip takes a few seconds and creates a new
  `*-trimmed.mp4` file instead of editing the original in place.
- **Cause**: trimming uses `ffmpeg` to re-encode the selected range
  (`libx264` video + AAC audio) for frame-accurate cuts and broad player
  compatibility; the original clip is always kept and collisions get ` (2)`
  suffixes. No GPU encoder is assumed for trimming.
- **Workaround / what to expect**: keep trims short and wait for the toast
  confirming the new filename. `ffmpeg` with libx264 is required; if it is
  missing, the trim fails with a clear message.

## 18. Merging clips re-encodes to H.264/AAC MP4

- **Symptom**: **Merge selected** takes longer than trimming and creates a new
  `<first-name>-merged.mp4` rather than joining files losslessly.
- **Cause**: selected clips may have different resolutions, frame rates or
  missing audio, so they are normalized to the first clip's dimensions/FPS and
  encoded with `ffmpeg` (`libx264` veryfast CRF 20 + AAC 160 kbps) before
  concatenation. Source clips are kept; collisions get ` (2)` suffixes.
- **Workaround / what to expect**: select clips in the desired order (gallery
  order is used), keep merges to a manageable number/length, and wait for the
  confirmation toast. `ffmpeg` and `ffprobe` with libx264 are required.
