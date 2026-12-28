# Architecture

Clippiz is a small, dependency-light desktop app: a GTK4/libadwaita GUI
and CLI talk over a Unix socket to a background capture daemon, which in turn
owns one vendored `gpu-screen-recorder` (gsr) process configured as a replay
buffer.  Everything lives inside the project folder.

```
┌──────────────────────────┐        Unix socket         ┌────────────────────────────┐
│ gallery.py / settings.py │  JSON lines run/daemon.sock │ daemon.py (CaptureDaemon)  │
│ cli.py (save/status/...) │ ──────────────────────────▶ │ single instance (flock)    │
└──────────────────────────┘                             └─────────────┬──────────────┘
                                                                       │ spawn + log
                                                                       ▼
                                                         gpu-screen-recorder 6.2.4
                                                         -w portal | monitor -r N
                                                         -ipc run/gsr.sock -o clips/
                                                                       │
                                                        Unix socket run/gsr.sock
                                                        {"name":"save-replay",...}
```

## Modules

| File | Responsibility |
|---|---|
| `src/clippiz/paths.py` | Resolves all paths from `ROOT`. `ROOT` defaults to the project folder but honors `CLIPPIZ_ROOT`; `ENTRYPOINT` stays the real `clippiz` launcher (overridable with `CLIPPIZ_ENTRYPOINT` for system packages) so niri binds and daemon spawning work under test isolation. `CLIPPIZ_VENDOR_PACKAGE=1` reads vendored gsr from the read-only package root for AUR/system installs. `child_env()` redirects `XDG_CONFIG_HOME`/`XDG_CACHE_HOME` into `config/xdg` and `cache/xdg` for gsr. All private runtime directories (config/logs/run/clips/cache/thumbs/integrations) are restricted to mode `0700`; config/token/daemon/gsr logs and existing regular clip/thumbnail/share files are tightened to `0600` on startup without following symlinks (`tighten_file`, `tighten_runtime_data`). `prepare_portal_tokens()` removes empty/oversized/symlinked portal token leftovers; `portal_token_ready(mode)` reports whether a valid token is saved. |
| `src/clippiz/safe_fs.py` | Atomic no-overwrite filesystem helpers used for clip moves/renames/organizing: `move_no_replace()` uses hard-link + unlink (or `O_EXCL` copy fallback) with `name (2).ext` collision suffixes, and `rename_no_replace()` fails on existing destinations. Source/destination directories are opened with `O_NOFOLLOW` to reject symlinked category folders, and moved copies use mode `0600`. |
| `src/clippiz/config.py` | `DEFAULTS`, `normalize_config`, `validate_hotkey`, `validate_clip_name_template` (`{app}`, `{title}`, `{date}`, `{time}`, `{profile}`; rejects unknown/unbalanced placeholders and `/`/`\\`/control chars), `normalize_app_profile`/`normalize_app_profiles` (validated matcher patterns and typed overrides; max 40), `load_config` (creates defaults, backs up corrupt JSON as `config.broken-*.json`), `save_config` (atomic temp file + rename), `ENCODER_CHOICES`, quality labels, `RESTART_KEYS`. |
| `src/clippiz/gsr.py` | `build_command(cfg)` (pure function -> argv), probes (`--info`, `--list-monitors`, `--version`), `requires_kms_server()` / `kms_server_has_capability()` (parse `getcap` for effective `cap_sys_admin`), `grant_kms_server_capability()` (`pkexec setcap cap_sys_admin+ep <gsr-kms-server>` for one-time direct-monitor permission with password/lockout guidance), `save_replay()` speaking gsr's IPC protocol, log append reader and error-line extractor. |
| `src/clippiz/niri.py` | Renders/writes `integrations/niri-binds.kdl` (inside project) and reports whether the user's niri config (read-only, via `XDG_CONFIG_HOME` or `~/.config`) includes it. Never writes to the niri config. |
| `src/clippiz/daemon.py` | `CaptureDaemon`: single-instance lock, Unix socket server, gsr process supervision, state machine, save/reload/restart/shutdown commands, notifications. |
| `src/clippiz/client.py` | Synchronous client helpers: `request(cmd, payload, timeout)`, `daemon_status`, `daemon_online`, `ensure_daemon` (detached spawn of `clippiz daemon`), `wait_until_capturing`, exceptions `DaemonError`/`DaemonUnavailable`. |
| `src/clippiz/cli.py` | `argparse` CLI: `gui` (default), `daemon`, `start-daemon`, `stop-daemon`, `save`, `status`, `reload`, `restart`, `include-line`, `hotkey-status`, `clips`, `encoders`, `doctor`. |
| `src/clippiz/gallery.py` | `GalleryWindow` (with a private duration cache in `cache/clip_meta.json`, cached thumbnail textures, debounced search/filter refresh without disk rescans when the clips directory is unchanged, and animation caps for large libraries): header/status bar/hotkey banner, category filter chips + grouped category sections with white title bars/counts + New category/Style dialogs + drag/drop moves onto chips/section headers, clip FlowBox cards (category badge, Move dialog, Share button), ffmpeg thumbnails, opens `player.PlayerWindow` for playback (external ffplay/mpv/xdg-open fallback), delete confirmation, save button, settings launcher, status polling. Share copies one or multiple MP4 file URIs (`text/uri-list` + `x-special/gnome-copied-files`) via `Gdk.Clipboard`; the selection bar can share selected clips, non-MP4 clips convert on worker threads and post back with `GLib.idle_add`. |
| `src/clippiz/theme_config.py` | Folder-based app theme personalization: loads/validates `theme/theme.json` (`name`, `app_name`, `accent`, `background`, `background_alt`, `surface`, `surface_alt`, `text`, optional `icon`/`background_image` confined to the theme folder), derives hover/contrast/muted/border/accent palette colors with safe fallbacks, and creates default `theme.json` + `README.md` templates without overwriting user files. |
| `src/clippiz/theme.py` | Shared refined dark theme installed at application CSS priority: forces libadwaita dark color scheme and overrides named colors (`window_bg_color` near-black `#070a0f`, card/dialog/popover shades, dark-blue accent `#1f4b80`) plus ambient gradient window background, layered header/status/card/panel surfaces, gradient primary buttons, rounded inputs, glass popovers/tooltips, styled scrollbars, pill settings tabs and hover/focus states; `make_app_logo(size)` renders `src/clippiz/assets/clippiz.svg` scaled to a rounded clipped frame for the top-left header corner. Gallery/player CSS layers refined cards, compact clip action toolbars, thumbnail overlays, empty state and player controls/progress bar on top. A dynamic high-priority palette provider built from `theme_config` applies user accents/backgrounds/surfaces/text/optional background image across the gallery, player, dialogs and Settings; `make_app_logo()` uses a custom theme icon when present; `reload_theme()` re-applies palette CSS live. |
| `src/clippiz/window_capture.py` | niri Specific App/Game helpers: `list_windows(timeout)` parses `niri msg --json windows` including `is_focused`; `focused_window(timeout)` returns the focused window (or `None` if unavailable); `resolve_window()` matches saved id then unique app_id/title; `find_window()` checks availability; `list_casts()`/`dynamic_casts()` inspect `niri msg --json casts`; `bind_dynamic_cast_window(window_id)` requires a dynamic cast (rejects monitor/static window picker selections), runs `niri msg action set-dynamic-cast-window --id <id>`, and verifies the cast target; raises `WindowCaptureError` with UI explanation when niri is unavailable. |
| `src/clippiz/app_intelligence.py` | Pure per-app logic: `suggested_category_name()` derives readable auto-category names from native app IDs or, for `.exe`/generic Steam/Wine/Proton launchers, the window title; `find_profile()` matches the first profile by case-insensitive app-id `fnmatch` wildcard and/or title substring; `effective_config()` overlays profile overrides (FPS, buffer, bitrate, encoder/codec, audio toggles/devices) onto the normalized base config; `render_clip_name()` renders validated templates with sanitized single-component values and preserves the clip suffix; `organize_saved_clip()` moves a freshly saved clip into an app/profile category and/or renames it with collision-safe ` (2)` suffixes, refusing symlinks, paths outside `clips/`, and overwrites. `is_self_window()` ignores Clippiz's own windows (`app.clippiz.Clippiz` / `clippiz`). |
| `src/clippiz/favorites.py` | Persists starred clips as clips-relative keys in `config/favorites.json` (atomic, mode `0600`); prunes missing/invalid keys and remaps keys on clip moves/renames. |
| `src/clippiz/autostart.py` | Optional XDG autostart entry (`$XDG_CONFIG_HOME/autostart/clippiz.desktop`) running `<ENTRYPOINT> gui --minimized`; enabled/disabled by Settings → About. `_desktop_quote()` rejects newline/control characters in the executable path so crafted paths cannot inject extra desktop-entry lines. |
| `src/clippiz/maintenance.py` | Storage retention and disk-space warnings: scans regular clip files in `clips/` and one-level category folders, enforces `retention_days` / `max_clips` limits, and reports low-disk warnings for the gallery/daemon; never removes category folders, symlinks, or non-video files. |
| `src/clippiz/categories.py` | One-level categories as folders inside `clips/`: validate names (no separators/dots/control chars, max 48), list/create/rename categories (`rename_category` refuses existing names), `delete_category` (moves all files to Uncategorized with collision-safe names, refuses non-file entries, then rmdir), and `move_clip()` with no-overwrite ` (2)` collision naming. Clip `category` is the parent folder name or `""` for uncategorized root clips. Also stores optional curated color/icon metadata in `config/category_meta.json` (mode 0600, atomic, validated against fixed palettes, max 200 entries) with `load/save/set/delete/rename_category_meta` and `category_style()`. |
| `src/clippiz/sounds.py` | Built-in clip-saved WAV samples under `src/clippiz/assets/sounds/`, custom audio-file validation (`validate_custom_sound_file`, absolute path + supported audio extension), and `play_save_sound(name, custom_path)`: built-ins choose `pw-play`/`paplay`/`ffplay`/`canberra-gtk-play`; custom files prefer `ffplay -nodisp` for MP3 support. Spawns asynchronously with a reaper thread, never raises; `CLIPPIZ_NO_SOUND=1` disables it. |
| `src/clippiz/merge.py` | Clip merging helpers: `probe_clip()` uses ffprobe for video size/fps/duration/audio presence, `build_merge_command()` normalizes each input to the first clip's even dimensions/FPS with letterbox padding, supplies silent audio for silent clips, concatenates via ffmpeg filter_complex and encodes H.264/AAC MP4 (`+faststart`), and `merge_clips()`/`probe_clip()` accept optional ffmpeg/ffprobe finder and runner injection (used by the Windows bundled-tool wrapper), validate 2–32 regular non-symlink sources, write a hidden mode-0600 temp file and publish collision-safely via `safe_fs.move_no_replace()`; source clips remain untouched. |
| `src/clippiz/frame.py` | Still-frame export helpers: `frame_output_name()` builds a bounded `<stem>-frame-<minutes>m<seconds>s.jpg` name and `extract_frame()` runs ffmpeg with `-ss <position> -frames:v 1 -q:v 2 -an` into a hidden mode-0600 temp file before publishing through `safe_fs.move_no_replace()`; symlink/non-regular sources and invalid positions are refused, errors/timeouts clean up, and the original clip is untouched. |
| `src/clippiz/trim.py` | Clip trimming helpers: `validate_trim_range()` (finite/non-negative/ordered, minimum 0.1 s, duration bounds and no-op rejection), `output_name()` (`<stem>-trimmed.mp4`, bounded UTF-8 length), and `trim_clip()` which re-encodes the selected range with ffmpeg (`libx264`/AAC, `+faststart`, timeout) into a hidden mode-0600 temp file in the clip's folder and publishes it through `safe_fs.move_no_replace()` for collision-safe naming; symlink/non-regular sources are refused and the original clip is never modified. |
| `src/clippiz/share.py` | Clipboard sharing helpers: `clipboard_mime_data()`/`clipboard_mime_data_many()` build single/multi-file `text/uri-list` and `x-special/gnome-copied-files` payloads; `prepare_mp4_for_paste()` returns MP4 clips as-is, otherwise converts via ffmpeg (`libx264`/AAC, `+faststart`, argv list, timeout) into a mode-0700 `cache/share/` directory with mode-0600 atomically replaced output, reusable cache names keyed by source path/mtime/size, cleanup of temp files on failure, and `prune_share_cache()` (max 12 files / 7 days, never follows symlinks). Originals are left untouched. |
| `src/clippiz/tray.py` | `TrayService`: StatusNotifierItem over the session D-Bus (run by the daemon). Renders plain/recording-with-green-dot ARGB32 icon pixmaps via Cairo, registers with `org.kde.StatusNotifierWatcher` (re-registering if the watcher appears later), exposes SNI properties/signals, and calls the daemon's gallery-open callback on `Activate`. Also exports `/MenuBar` (`com.canonical.dbusmenu`) with **Open Clippiz** and **Quit Clippiz** items for right-click; `Event("clicked")` dispatches to activate/quit callbacks. Disabled by `CLIPPIZ_NO_TRAY=1`. |
| `src/clippiz/player.py` | `PlayerWindow`: built-in GTK4 clip player. `probe_media()` uses `ffprobe` for duration/audio/geometry/fps/codecs; `ffmpeg -readrate <speed>` decodes raw RGBA frames (max 960x540) wrapped in `Gdk.MemoryTexture`; audio-only `ffplay -nodisp -volume <n> -af atempo=…` runs in step. Controls cover play/pause, ±10 s skip, frame stepping, playback speed (0.25×–2×), loop, draggable progress bar, time, volume slider, mute, fullscreen, media info and optional/configurable keyboard shortcuts (`player_hotkeys_enabled`, `player_hotkey_*`). Player volume/mute, window size/fullscreen are persisted via `player_volume`, `player_muted`, `player_width`, `player_height`, `player_fullscreen`; per-clip resume positions live in `player_state.py`. |
| `src/clippiz/player_state.py` | Private per-clip resume position store (`config/player_positions.json`, mode 0600, atomic writes, max 500 entries); near-start/near-end positions are ignored; cleared at natural end. |
| `src/clippiz/settings.py` | `SettingsWindow`: tabbed Adw preferences groups for capture (including a **Direct monitor permission** row that shows `gsr-kms-server` capability status and a **Grant…** button running `pkexec setcap` in a worker thread), per-app intelligence (auto-categorize switch, filename template, profile list with Add/Edit/Delete modal editor), encoding, audio, sounds (clip-saved sound combo including Custom MP3, custom-file Choose…/Clear rows using `Gtk.FileDialog`, Play preview), hotkey, player shortcuts, clips/storage, about/reset; validates and applies changes via `config.save_config` + `niri.write_binds` + daemon `reload` (or offline fallback). |

## Processes

1. **GUI process** (`clippiz` / `clippiz gui`) — GTK4 main loop.
   All windows (`GalleryWindow`, `SettingsWindow`, `PlayerWindow`) add the
   `app-window` class, use an `app-header` headerbar with the rounded SVG logo
   in the top-left, and call `theme.install_theme()` so the dark near-black
   palette and dark-blue highlights apply consistently.
   Single-instance via the fixed `Gtk.Application` id (`app.clippiz.Clippiz`);
   a second launch forwards activation to the existing window.  Tests can set
   `CLIPPIZ_NON_UNIQUE=1` to avoid cross-test activation on one session bus.
   Closing the window ends the GUI process but **not** the detached daemon.
2. **Daemon process** (`clippiz daemon`) — started detached with
   `start_new_session=True` and `stdout/stderr` appended to `logs/daemon.log`.
   Holds an exclusive `flock` on `run/daemon.lock`; duplicate launches exit 0.
   Writes `run/daemon.pid`. The daemon generates/refreshes the niri binds file
   on startup and on reload, then runs the capture watcher and IPC server.
3. **gsr process** (`vendor/usr/bin/gpu-screen-recorder`) — spawned by the
   daemon in a new session, stdout+stderr appended to `logs/gsr.log`. It
   creates `run/gsr.sock` for IPC (save-replay) and writes clips into `clips/`.
   On clean exit the daemon removes the socket if needed.
4. **Tray D-Bus thread** (`src/clippiz/tray.py`) — inside the daemon process;
   owns the `org.kde.StatusNotifierItem-<pid>-1` bus name, exports
   `/StatusNotifierItem`, and registers with `org.kde.StatusNotifierWatcher`.
   A GLib main loop runs on this thread; capture state changes schedule
   `PropertiesChanged`/`NewIcon`/`NewTitle`/`NewToolTip` updates via
   `GLib.idle_add`. The icon is the plain Clippiz symbol or, when
   `state == running`, the same symbol with a green dot (plain/recording
   `IconPixmap` arrays are generated once with Cairo). `Activate` /
   `SecondaryActivate` spawn `<root>/clippiz gui` with
   `CLIPPIZ_ROOT` preserved. The SNI `Menu` property points to
   `/MenuBar` (`com.canonical.dbusmenu`): `GetLayout` returns root id 0 with
   children Open Clippiz (id 1), separator (2), Quit Clippiz (3);
   `Event` with `clicked` on 1 opens the gallery and on 3 calls the daemon's
   `_quit_from_tray()`. Quit runs in a worker thread: it scans `/proc` for
   gallery processes whose executable resolves to this root's `clippiz`
   entrypoint (with no/gui subcommand and matching `CLIPPIZ_ROOT`) and
   sends SIGTERM; the gallery's `GLib.unix_signal_add(SIGTERM)` handler closes
   its window/player and quits, then the daemon requests shutdown, stopping
   gsr, releasing the tray name and exiting. Tray startup failures (no session
   bus, no watcher, `CLIPPIZ_NO_TRAY=1`) are non-fatal.

Only one daemon and one gsr instance exist per `CLIPPIZ_ROOT`.

## Daemon state machine

States reported in `status`: `starting`, `running`, `stopped`, `error`, plus
`unknown` before first start. `stopped` is an intentional state: gsr is absent,
the daemon and control socket stay alive, and `stop_capture()` bumps the
capture generation before taking `_capture_lock` so watcher auto-recovery or a
concurrent start cannot revive the stopped process. `restart` starts capture
again; `reload` updates config while stopped without restarting capture; `save`
fails cleanly while stopped.

- On `start_capture()`: stop old process gracefully (`SIGINT` -> `TERM` ->
  `KILL`), remove stale `run/gsr.sock`, spawn
  `gsr.build_command(cfg)`, record log offset, state `starting`.
- Watcher thread polls every ~0.25 s:
  - new bytes from `logs/gsr.log` are appended to an in-memory buffer;
  - portal capture becomes `running` when the log contains
    `pipewire negotiation finished`;
  - direct monitor capture becomes `running` when the gsr IPC socket accepts
    connections (after startup, if no error markers);
  - startup error markers (`desktop portal capture failed`, `gsr_capture_start
    failed`, `kms server died`, `failed to setup pipewire`, …) move state to
    `error` and stop gsr;
  - when `auto_categorize`, a filename template, or enabled app profiles are
    configured, the watcher tracks the focused niri window (or the stable target
    in Specific App/Game mode) and caches the last non-Clippiz context so
    opening Settings/gallery does not change profiles. Transient niri lookup
    failures leave the current profile/capture untouched, and profile restarts
    are deferred while a save is in progress and revalidated against the exact
    capture process/generation. A changed matching profile must stay stable for
    ~1 s before the watcher restarts capture with the profile's effective
    config; `start_capture()` resolves the profile synchronously for the
    initial launch, and `status` reports `active_profile` plus effective
    `fps`/`buffer_seconds`/`encoder`/`codec`;
  - on save the daemon snapshots the current app context before calling gsr,
    then `organize_saved_clip()` renames/categorizes the returned file (errors
    are logged and the original clip path is kept);
  - unexpected exit after ≥3 s uptime restarts automatically up to 3 times in
    120 s, otherwise state becomes `error` with the extracted error line.
    Recovery uses a capture generation so a delayed watcher restart cannot
    override a newer manual restart or config reload.
- Portal cancel/failure is reported as `state=error`, `last_error=...`; the
  gallery exposes **Retry capture** (`restart` command).
- `shutdown` sets the stop event asynchronously; `serve()` finally closes the
  socket server, stops gsr with a 4 s grace period, removes sockets/pid and
  releases the lock.

## IPC protocols

### CLI/GUI ↔ daemon (`run/daemon.sock`)

One JSON object per line; reply is `{"ok": true, "data": {...}}` or
`{"ok": false, "error": "..."}`.

| Command | `data` | Result `data` |
|---|---|---|
| `status` | – | state, message, last_error, last_clip, gsr_pid, uptime, save_in_progress, hotkey, capture_source, capture_mode, capture_window_id, capture_window_app_id, capture_window_title, buffer_seconds, fps, encoder, codec, active_profile, portal_token_saved, failures_recent, shutting_down (buffer/fps/encoder/codec reflect the active profile) |
| `save` | optional `{"seconds": N, "restart_replay": bool}` | `{"path", "filename", "size", "saved_at", "app_id", "profile"}`; rejected while `shutting_down` |
| `reload` | – | `{"changed": [...], "hotkey_changed": bool, "restarted": bool}` |
| `restart` | – | `{"restarting": true}` (also resumes from `stopped`) |
| `stop-capture` | – | `{"stopped": true}`; rejects while a save is in progress |
| `shutdown` | – | `{"stopping": true}` |
| `ping` | – | `{"pong": true}` |

`save` is guarded by a non-blocking lock (concurrent saves fail with "A clip
is already being saved") and requires `state == running`. `reload` re-reads
`config/config.json`, rewrites niri binds, and restarts gsr only if any key in
`RESTART_KEYS` changed (capture source/window, encoding, audio and profile
definitions; hotkey, sounds, retention/storage, gallery state, player
preferences/shortcuts, autostart, auto-categorize and clip naming template are
excluded). On shutdown the
daemon sets `shutting_down=true` immediately, rejects `save`/`reload`/`restart`,
closes the control socket and removes `daemon.sock`/`daemon.pid` right away,
but keeps the single-instance flock until gsr has exited; `client.ensure_daemon`
ignores a shutting-down daemon and spawns a successor with
`CLIPPIZ_DAEMON_WAIT_LOCK` so it waits for the old lock. `client.request`
normalizes socket errors during send/recv to `DaemonUnavailable`/`DaemonError`.

### Daemon ↔ gsr (`run/gsr.sock`)

gsr's protocol is JSON lines too:

```json
{"id": 1, "name": "save-replay", "data": {"seconds": 30}}
```

Reply: `{"id": 1, "result": "ok", "data": "/abs/path/Replay_....mp4"}`.  On
error `result != "ok"` and `data` holds an error message.  `gsr.save_replay()`
uses a timeout (`180` s default from daemon) and returns the absolute clip
path.  The daemon defers the desktop notification until the file path is
returned.

## gsr command construction

`gsr.build_command(cfg)` returns argv without a shell (paths contain spaces):

- Input: `-w portal -restore-portal-session yes` (default), `-w screen`, or
  `-w <monitor-name>` for `capture_source="monitor:<name>"`.
  `-portal-session-token-filepath <root>/config/portal_token`.
  When `capture_mode == "window"`, gsr always receives `-w portal
  -restore-portal-session yes` with the separate token file
  `<root>/config/portal_token_window`; the daemon then binds niri's Dynamic
  Cast Target to `capture_window_id` via `niri msg` and verifies it before
  entering `running`.
- Output/replay: `-c mp4 -o <root>/clips -r <buffer_seconds> -replay-storage ram
  -restart-replay-on-save no -f <fps> -cursor yes|no`.
- Encoder: `-encoder gpu -k h264|hevc|av1` or `-encoder cpu -k h264`
  (config normalization forces h264 for CPU).
- Rate control: `-bm cbr -q <bitrate_kbps>` or `-bm auto -q <quality>`.
- Audio: `-a <audio_output_device>` (default `default_output`) and/or
  `-a <audio_input_device>` (default `default_input`); specific PulseAudio/
  PipeWire device IDs are chosen from `gsr --list-audio-devices` (monitor
  sources for output, non-monitor sources for input). When any audio is on,
  `-ac aac -ab 160` (AAC in MP4 for broad compatibility).
- Control/privacy: `-ipc <root>/run/gsr.sock -exclude-metadata yes -v no`.

## Configuration (`config/config.json`)

Defaults written on first load:

| Key | Default | Meaning |
|---|---|---|
| `hotkey` | `"Mod+Shift+S"` | niri keybinding syntax |
| `buffer_seconds` | `60` | replay buffer length, clamped 2–86400 |
| `capture_source` | `"portal"` | `portal`, `screen`, or `monitor:<name>` (Full Screen) |
| `capture_mode` | `"fullscreen"` | `fullscreen` or `window` (Specific App/Game) |
| `capture_window_id` | `0` | selected niri window id for `window` mode |
| `capture_window_app_id` / `capture_window_title` | `""` | persisted target hint for resolving a reopened window |
| `save_sound` / `save_sound_file` | `"chime"` / `""` | built-in or custom clip-saved sound |
| `player_hotkeys_enabled` / `player_hotkey_*` | `true` / defaults | optional player shortcuts |
| `player_volume` / `player_muted` | `100` / `false` | remembered player volume (0–100) and mute |
| `player_width` / `player_height` / `player_fullscreen` | `1000` / `680` / `false` | remembered player geometry/fullscreen |
| `fps` | `60` | 15–240 |
| `cursor` | `true` | draw cursor |
| `encoder` | `"gpu"` | `gpu` or `cpu` |
| `codec` | `"h264"` | `h264`, `hevc`, `av1`; cpu forces `h264` |
| `quality` | `"very_high"` | `medium`, `high`, `very_high`, `ultra` (auto mode) |
| `rate_mode` | `"cbr"` | `cbr` or `auto` |
| `bitrate_kbps` | `20000` | 500–200000, CBR mode |
| `audio_output` | `true` | record desktop audio |
| `audio_output_device` | `"default_output"` | output/monitor source name, or `default_output` |
| `audio_mic` | `false` | record microphone |
| `audio_input_device` | `"default_input"` | input source name, or `default_input` |
| `gallery_search` / `gallery_sort` / `gallery_filter` | `""` / `"newest"` / `"__all__"` | persisted gallery search text, sort mode and active category/favorites filter (never restart capture) |
| `autostart_tray` | `false` | XDG autostart entry for hidden tray startup (never restarts capture) |
| `auto_categorize` | `true` | automatically create/use a category for the focused game/app (profile `category` overrides the derived name); never restarts capture |
| `clip_name_template` | `""` | optional safe filename template with `{app}`, `{title}`, `{date}`, `{time}`, `{profile}`; empty keeps gsr's filename; never restarts capture |
| `app_profiles_enabled` | `true` | enable automatic per-app profile switching (restarts capture on change) |
| `app_profiles` | `[]` | ordered list of profiles (`name`, `match_app_id` wildcard, `match_title` substring, optional `category`, and overrides `fps`, `buffer_seconds`, `bitrate_kbps`, `encoder`, `codec`, `audio_output`, `audio_mic`, `audio_output_device`, `audio_input_device`); first match wins; normalized/validated and capped at 40; changes restart capture |

Invalid values are normalized silently; invalid hotkeys fall back to the
default.  Writes use a temp file in `config/` + `fsync` + atomic rename.

## GUI threading model

Only the main thread touches GTK widgets.

- **Status poller thread** (`_poll_loop`): on first iteration auto-starts the
  daemon via `client.ensure_daemon(wait=12.0, start_capture=False)` unless
  disabled, so opening the app brings up the background daemon/tray in the
  `stopped` state without spawning gsr or the portal picker; then polls
  `client.daemon_status(timeout=0.5)` every ~1 s (or when woken by
  `_poll_wake`) and posts results to the UI with `GLib.idle_add`. The gallery
  shows **Start capture**; `_on_retry` calls daemon `restart` to begin
  recording. `ensure_daemon` passes `CLIPPIZ_START_CAPTURE=1` by default
  (used by explicit `start-daemon` and cold `save` hotkey auto-start), or `0`
  when the gallery wants no automatic capture. `daemon.serve()` starts capture
  only when that env flag is truthy; otherwise it sets state `stopped` before
  starting the tray service.
- **Metadata/thumbnail workers**: capped at 2 concurrently via a semaphore.
  For a new `(path, mtime_ns, size)` cache key, a worker runs `ffprobe` for
  duration and `ffmpeg` to extract a JPEG thumbnail (up to 320 px wide)
  atomically into `cache/thumbs/<sha1>.jpg`; results are cached in memory and
  applied on the UI thread. Thumbnails are cached on disk across launches,
  fade in when loaded, and new cards use a short staggered slide reveal.
  Hover/focus states animate with GTK CSS transitions; entrance animations
  respect `gtk-enable-animations`.
- **Clip scanning**: a 1.5 s GLib timeout stats `clips/` root files and
  one-level category subdirectories (mp4/mkv/mov/webm, size > 0), tagging each
  `Clip.category`, and rebuilds the grouped category sections/chips only when the signature
  (active filter, category list, path/mtime/size/category) changes; metadata
  jobs are not duplicated thanks to the cache/pending set. Category section headers show
  counts for All clips, Uncategorized, and every category; **Move** on a card
  opens a move dialog (or **New category…** creates and moves in one step) and
  calls `categories.move_clip`; moved files get fresh metadata/thumbnail cache
  entries (collision-safe names; old cache entries removed). Selecting a
  category shows **Rename**/**Delete** buttons: rename calls
  `categories.rename_category` (updates active filter, category style metadata
  and prunes old metadata cache keys), delete opens a `Gtk.AlertDialog`
  confirmation and calls `categories.delete_category` (clips move to
  Uncategorized, then the folder and its style are removed; active filter
  resets to All). Category chips and section headers render icons/colors/title bars and accept clip drops;
  clip thumbnails are `Gtk.DragSource`s (selected cards drag all selected
  clips) whose validated internal JSON payload is handled by the chip's
  `Gtk.DropTarget`. New category and Style dialogs edit the validated palette
  color/icon metadata; badges use the same color classes.
- **Save**: button click spawns a worker calling `client.request("save",
  timeout=240)` (starting the daemon if offline first unless
  `CLIPPIZ_NO_AUTOSTART=1`), disables the button, shows a spinner/label,
  and on completion shows a toast and force-refreshes clips. The CLI `save`
  command (hotkey target) auto-starts the daemon on `DaemonUnavailable`, waits
  up to 40 s for the portal picker/capture to reach `running`, then retries
  the save once. On every successful daemon save, after the desktop
  notification, `sounds.play_save_sound(cfg["save_sound"], cfg["save_sound_file"])`
  plays the selected built-in or custom sound (config values
  `chime`/`pop`/`success`/`custom`/`off`); playback failures are ignored.
  `save_sound` and `save_sound_file` are excluded from `RESTART_KEYS`, so
  changing them in Settings does not restart capture. Settings validates the
  custom path with `validate_custom_sound_file` on Apply when
  `save_sound == "custom"`.
- **Playback**: clicking a clip opens `PlayerWindow` (`src/clippiz/player.py`)
  when `ffmpeg` and `ffprobe` exist (the normal path). `probe_media()` reports
  duration, audio presence, source dimensions, FPS, codecs, and an even-pixel
  output size scaled to fit 960x540. Video is decoded by an
  `ffmpeg -readrate <speed> -ss ... -f rawvideo -pix_fmt rgba` child; a reader
  thread coalesces the newest frame and posts it to the UI thread via
  `GLib.idle_add`, where it is wrapped in `Gdk.MemoryTexture` and shown in a
  `Gtk.Picture`. A separate audio-only
  `ffplay -nodisp -autoexit -vn -volume <n> -af atempo=...` process plays audio
  from the same position and is SIGSTOP/SIGCONT/restarted in step with video
  for pause/seek/mute/speed. Seek restarts both from the new position; pausing
  while seeking shows a one-shot `ffmpeg -frames:v 1` preview frame.
  `_ProgressBar` is a custom `Gtk.DrawingArea` (click/drag scrub). Controls
  cover play/pause, ±10 s skip, frame stepping, playback speed (0.25×–2×),
  loop, time label, volume slider, mute, fullscreen and a media-info line;
  per-clip resume positions live in `player_state.py` and player
  volume/mute/window size/fullscreen persist in config. Keyboard shortcuts are
  optional: `config.player_hotkeys_enabled` is a master switch and
  `config.player_hotkey_<action>` values (play_pause, skip_back, skip_forward,
  mute, fullscreen, jump_start, jump_end) hold canonical key names or `None`.
  Defaults are Space, Left, Right, M, F, Home and End. `Settings → Player
  shortcuts` edits them with combo boxes, validates duplicates and
  `normalize_config` falls back to defaults for unsupported keys; these config
  keys are excluded from `RESTART_KEYS`, so they never restart capture.
  `PlayerWindow.reload_hotkeys()` updates an open window when Settings Apply
  succeeds. Key events map `Gdk.keyval_name()` to canonical config names
  (letters case-insensitively; Ctrl/Alt combinations are ignored). Closing the
  player or gallery terminates child processes; generation counters drop late
  frames/EOF callbacks. If `ffmpeg`/`ffprobe` are missing, the gallery falls
  back to detached `ffplay`, then `mpv`, then `xdg-open` (logged to
  `logs/ffplay.log`).
- **Specific App/Game window capture**: `start_capture()` resolves the saved
  `capture_window_*` target and refuses to spawn gsr (state `error`, message
  “Selected window unavailable” or “Window capture unavailable”) when niri is
  missing or the window is gone. gsr starts portal capture with the separate
  `portal_token_window`. When the portal-ready marker appears while
  `capture_mode == "window"`, the watcher does **not** mark the session
  running: it starts `_start_window_binding()` which calls
  `window_capture.bind_dynamic_cast_window()` in a worker thread. Success
  (`is_dynamic_target` cast exists and its target equals the chosen window id)
  moves the state to `running`, records the resolved `WindowInfo`, and updates
  tray/gallery (`Capturing — Window: app — title` / status fields). Any
  failure—picker selection was not niri Dynamic Cast Target, selection
  couldn't switch, or window vanished—calls `_monitor_failed(..., title="Window
  capture stopped")`, which stops gsr and enters `error` (no full-screen
  fallback). While `starting`/`running` in window mode, the watcher probes
  `window_capture.find_window()` about once per second; if the selected window
  disappears (or niri can't verify it), capture is stopped safely with the same
  explicit error. `stop_capture()`/failure clears the resolved window target.
- **Stop / Start capture**: the gallery status bar shows **Stop capture** while
  `starting`/`running` and **Start capture** while `stopped` (also on offline /
  error the existing Retry/Start button is shown). `_on_stop_capture()` calls
  daemon `stop-capture` in a worker; while stopping, Save Clip and the stop
  button are disabled and a spinner is shown. The stopped state styles the
  status bar with the `stopped` CSS class and disables Save Clip until capture
  is resumed. `_on_retry()` uses daemon `restart` for both retry and resume.
- **Settings Apply**: runs in a worker thread: validate the hotkey with
  `niri validate` when available (otherwise use lightweight syntax validation)
  -> `config.save_config` -> `niri.write_binds` ->
  `client.request("reload", timeout=25)` if the daemon is online (otherwise
  reports that capture is not running but settings are saved) -> UI callback
  updates gallery config/banner, closes Settings on success, or shows an error
  banner and keeps the window open.
- **Delete**: `Gtk.AlertDialog` confirmation; file removed and cached metadata
  invalidated; gallery refreshed.

## Hotkey flow

```
Settings Apply (hotkey) / daemon start / reload
        │
        ├─ config.save_config -> config/config.json
        └─ niri.write_binds(hotkey)
               -> <root>/integrations/niri-binds.kdl:
                  binds {
                      Mod+Shift+S { spawn "<real>/clippiz" "save"; }
                  }
```

The user adds
`include optional=true "<root>/integrations/niri-binds.kdl"` to niri's
`config.kdl` once (Copy button in the banner/Settings).  niri reloads the
include file when it changes; pressing the key runs `clippiz save`, which
talks to the daemon over `run/daemon.sock` and shows a notification on failure.
`niri.status()` scans the user's niri config (read-only) to report connection
state.

## Test architecture

Everything test-related stays under `tests/` (temp artifacts in `tests/tmp`,
deleted after each test):

- `test_config_gsr_niri.py`: reloads the `paths` module with
  `CLIPPIZ_ROOT` pointing at a temp folder and `XDG_CONFIG_HOME` pointed
  at a temp niri config; tests config normalization/backup, hotkey validation,
  exact gsr argv flags, private runtime modes, niri parser validation errors,
  timeout/fallback behavior, binds rendering and include detection.
- `fake_engine.py`: shared fake executable `gpu-screen-recorder` installed
  inside a temp root (`<root>/vendor/usr/bin/`). It answers
  `--info`/`--version`/`--list-monitors` probes, binds the `-ipc` socket,
  prints the portal readiness marker, records request JSON and creates files
  on `save-replay`.
- `test_daemon_cli.py`: runs the real `./clippiz` entrypoint with
  `CLIPPIZ_ROOT`, `XDG_CONFIG_HOME`, `FAKE_GSR_*_LOG`, and a PATH with
  only a Python stub + no-op `notify-send`. Covers CLI basics without a
  daemon (empty `clips --json`, status note), start-daemon -> running -> save
  -> edit config -> reload (new pid, new args, new binds) -> save -> stop, and
  hotkey-style `save` auto-starting the daemon from cold plus capture recovery
  after a fake engine crashes once; `test_stop_and_start_capture` covers
  `stop-capture` (state stopped, gsr gone, no crash auto-recovery, save fails
  cleanly, reload while stopped updates config without starting capture) and
  `start-capture` resuming with the new config.
- `test_gallery_ui.py`: unit checks for clip scanning/ffprobe/ffmpeg thumbnail;
  an offline GUI smoke test under `xvfb-run -a` (isolated root,
  `NO_AUTOSTART=1`, `NON_UNIQUE=1`, `GSETTINGS_BACKEND=memory`; also verifies
  Save Clip does not spawn a daemon under `NO_AUTOSTART`) that builds the
  gallery with a synthesized 960x540 testsrc clip and checks compact card
  allocation/reveal and thumbnail fade completion, opens Settings, verifies
  invalid hotkey rejection, applies encoder/rate/buffer/fps/audio-mic/hotkey edits,
  and checks the saved config, regenerated niri binds, settings close, tooltip
  refresh and thumbnail generation; and online GUI tests against a real
  isolated daemon + fake engine (Save Clip via button, hotkey-only apply
  without capture restart, buffer change restart, external config reload
  refreshing fps/tooltip, plus a gallery boot with auto-start enabled that
  stays in Capture stopped with no gsr process until Start capture is clicked).
- `test_packaging.py`: rebuilds `dist/`, verifies `SHA256SUMS`, installs the
  `.run` into an isolated HOME, checks desktop-entry validation, update data
  preservation, uninstall backup/purge, paths with spaces, extraction of the
  portable archive, the downloader (`download.sh`) against a local release
  folder including checksum rejection, pre-existing `.part` symlink safety,
  plain-HTTP rejection and `--install` argument forwarding,
  and (with fake getcap/pkexec/setcap stubs) the one-time direct-monitor
  capability grant on install, idempotent second install, and
  `--no-kms-permission` opt-out.
- `test_window_capture.py`: unit checks for niri window parsing/resolution,
  dynamic-cast binding, rejection of non-dynamic (monitor/static window)
  picker selections, and vanished windows; daemon integration tests for
  successful Dynamic Cast Target binding + capture (separate window token),
  selected-window-closed safe stop with no fallback, non-dynamic picker
  rejection, and missing-window refusal without spawning gsr; an Xvfb Settings
  test switching Full Screen ↔ Specific App/Game, listing/refreshing windows,
  clearing a vanished selection with a clear warning, rejecting Apply, and
  persisting/restoring the chosen window; daemon per-app profile switching and
  auto-categorized/named saves with a fake niri/fake gsr pair.
- `test_app_intelligence.py`: unit checks for clip-name template/profile config
  validation, profile matching and override merging, focused-window parsing,
  safe clip naming/category organization, collision suffixes, and refusal to
  move symlinks or paths outside the clips folder.
- `test_merge.py`: normalizing concat command checks, collision-safe output, failure cleanup, validation/timeout/probe errors, and real ffmpeg merging mixed sizes/audio; `test_merge_ui.py` selects two clips under Xvfb, runs Merge selected asynchronously, and verifies the new merged clip refreshes the gallery.
- `test_frame.py`: frame naming/collision safety, mocked ffmpeg arguments, failure/temp cleanup, invalid-position/symlink/missing-source/timeout handling, and real JPEG extraction; `test_frame_ui.py` opens the player under Xvfb, clicks Save frame, and verifies the saved image.
- `test_trim.py`: trim range validation, bounded/collision-free output naming, mocked ffmpeg command construction, failure/temp cleanup, symlink/missing-source/timeout/error handling, and real ffmpeg trimming; `test_trim_ui.py` opens the Trim dialog under Xvfb, rejects invalid ranges, runs an async trim, and verifies the gallery refreshes with the new clip.
- `test_library.py`: category name validation, category creation/listing,
  moves between categories/root, collision suffixing, same-folder no-op,
  rename/delete (clips moved safely to Uncategorized, collision, missing and
  non-file rejection cases), color/icon metadata validation/persistence and
  rename/delete propagation; `test_safe_fs.py` covers atomic no-replace
  moves/renames, collision suffixes, invalid names and symlink refusal; sound
  config normalization/`RESTART_KEYS`, WAV
  sample validity, custom MP3/audio file validation, player selection,
  stub-player spawning, and `gsr-kms-server` capability detection plus the
  stubbed pkexec/setcap grant flow.
  `test_library_ui.py` opens the gallery under Xvfb and checks category
  sections/filters and icons/colors, creating and styling categories, drag/drop
  payload and chip drop targets, moving a clip with category badge,
  filters/empty states, style/move/new-category/rename dialogs, button
  visibility, rename then delete category behavior including metadata, and the
  Share button/clipboard MIME formats. `test_share.py` checks clipboard
  payloads, MP4 pass-through without ffmpeg, non-MP4 conversion/cache reuse,
  failure cleanup, missing-ffmpeg/timeout handling, cache pruning and symlink
  safety, and a real ffmpeg conversion.
- `test_tray.py`: checks plain vs recording icon pixmaps (transparent corner,
  white play glyph, green recording badge in network-byte-order ARGB32); an
  isolated `dbus-run-session` test with a fake StatusNotifierWatcher verifies
  registration, `Title`/`Status`/`IconPixmap` updates between stopped and
  running, `Activate`, and the `/MenuBar` DBusMenu layout plus Open/Quit click
  callbacks; a second isolated test starts the real daemon with the fake gsr
  engine and verifies tray title/state follows `start-daemon` →
  `stop-capture` → `start-capture` and that clicking Quit stops the daemon; a
  third starts a real gallery under Xvfb and verifies tray Quit terminates the
  gallery process and stops the daemon.
- `test_player_ui.py`: unit checks for `probe_media()` (640x360 clip, audio
  detection, 1920x1080 scaled to 960x540), `format_clock()`, player-hotkey
  config normalization/validation, and `RESTART_KEYS` exclusion; an Xvfb GUI
  test that opens a clip from the gallery, verifies autoplay/frame rendering,
  pauses, skips ±10 s, seeks, exercises default and remapped/disabled key
  handling, checks tooltip hints, resumes, and checks video/audio process
  cleanup on close.
- `tests/run.sh` runs `python3 -m unittest discover -s tests -p 'test_*.py' -v`.

## Packaging and release

- `packaging/portable/build.sh` builds deterministic downloads in `dist/`:
  a relocatable `clippiz-<version>-archlinux-x86_64.tar.gz` (runtime code,
  vendored gsr, license notices, corresponding third-party source/build files,
  README, docs) and a single-file
  `clippiz-<version>-archlinux-x86_64.run` self-extracting installer.
  The `.run` file is a shell header from `installer.sh.in` plus the tar.gz
  payload; it verifies nothing itself (users verify the published `.sha256`
  files or use the downloader) and needs only bash, tar, gzip, awk, sed,
  coreutils. It also copies the bundled GPU Screen Recorder source to
  `dist/gpu-screen-recorder-6.2.4-source.tar.gz` and includes it in
  `SHA256SUMS`. The exact upstream source (tag/commit) and Arch build files
  live under `third_party/gpu-screen-recorder/` with provenance in
  `SOURCE.md`; the Arch package applies no patches.
- `download.sh` is the verified end-user downloader. `build.sh` renders it
  into `dist/download.sh` with the current version and release repository
  filled in (`CLIPPIZ_REPO`, else `GITHUB_REPOSITORY`, else
  `zllyforthewin3456/clippiz`). It resolves GitHub Releases, a `--base-url`
  static host, or a local `dist/` folder, downloads with `mktemp` private temp
  files, requires `https://`/`file://` (plain `http://` needs
  `CLIPPIZ_ALLOW_INSECURE_HTTP=1`), verifies every SHA-256 digest from
  `SHA256SUMS`, and can run the installer (`--install`, passing trailing
  arguments after `--`). Workflows pin `actions/checkout` to a commit SHA.
- `packaging/aur/` provides AUR-style `clippiz-git` build files: the package
  installs code/vendor under `/usr/lib/clippiz` and a small wrapper
  `/usr/bin/clippiz` that sets `CLIPPIZ_ROOT` to `~/.local/share/clippiz`,
  `CLIPPIZ_ENTRYPOINT` to the wrapper and `CLIPPIZ_VENDOR_PACKAGE=1`.
- `.github/workflows/linux.yml` runs the full test suite on Ubuntu 24.04 with
  GTK4/libadwaita/PyGObject/FFmpeg/Xvfb.
- After installing files, the installer's `grant_kms_permission()` checks
  `getcap` on `vendor/usr/bin/gsr-kms-server` and, when `CAP_SYS_ADMIN` is not
  already effective, runs `pkexec setcap cap_sys_admin+ep <path>` once so
  direct monitor capture does not prompt at every Start capture. The prompt can
  be skipped with `--no-kms-permission` / `CLIPPIZ_NO_KMS_PERMISSION=1`
  (tests), and failures/cancellation print a warning without failing install;
  Settings → Capture → Direct monitor permission remains the fallback.
- The installer extracts into a staging directory beside the target, then
  installs to `$XDG_DATA_HOME/clippiz` by default, writes a symlink in
  `~/.local/bin` (or `$XDG_BIN_HOME`), installs a `.desktop` entry in
  `$XDG_DATA_HOME/applications`, and installs the SVG icon in the user's
  hicolor theme. It never uses sudo or writes system-wide. Code updates merge
  into an existing folder while keeping runtime folders (`config/`, `clips/`,
  `logs/`, `cache/`, `run/`, `integrations/`) in place. `--uninstall` backs up
  `config/` and `clips/` to a timestamped sibling directory before removing the
  app; `--uninstall --purge` removes everything. The installed app still uses
  `paths.ROOT = package folder`, so all state stays inside that install folder.
- `.github/workflows/release.yml` runs on `v*` tags: it checks the tag against
  `clippiz.__version__`, rebuilds the artifacts with the repository baked into
  `dist/download.sh`, verifies `SHA256SUMS`, and creates a GitHub Release with
  the `.run`, `.tar.gz`, GPU Screen Recorder source tarball, checksum files,
  `SHA256SUMS`, and `download.sh`. `packaging/RELEASE.md` documents manual
  upload/publishing. Publishing a hosted URL needs a Git remote you control.
- Project license: GPL-3.0-only (`LICENSE`); third-party notices in
  `THIRD_PARTY_NOTICES.md` and `vendor/usr/share/licenses/`. Corresponding
  third-party source and Arch build files are in `third_party/gpu-screen-recorder/`
  and are published alongside every binary release.
