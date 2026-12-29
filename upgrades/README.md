# Clippiz Upgrades

This folder lists every improvement included in the current Linux upgrade
batch (2026-12-29).

## UI refresh — Medal-inspired, original Clippiz look

- Added a compact stats strip at the top of the library with three live cards:
  - **Replay buffer** — buffer length, FPS, encoder and codec.
  - **Latest capture** — newest clip name, time saved and file size.
  - **Save shortcut** — current hotkey and how much it saves.
- Added a header **Open clips folder** shortcut button.
- Added a **NEW** badge and subtle green highlight on clips saved in the last
  five minutes, making fresh captures easy to spot.
- Polished the dark surfaces, cards, badges and hover states with rounded
  corners, accent glows and clearer hierarchy while keeping Clippiz's own navy
  palette and category styling.
- Added **Ctrl+F** to jump straight to clip search.
- Updated the hotkey banner to offer **Enable automatically** instead of
  requiring manual niri config work.

## Faster clip appearance (no more ~4 second wait)

- The daemon now queries the focused niri window **in parallel** with
  `gpu-screen-recorder` writing the clip, hiding up to a second of niri IPC
  latency behind the save.
- The gallery now listens for the daemon's `last_clip` update and refreshes the
  grid immediately when a clip is saved by hotkey, tray or CLI — instead of
  waiting for a slow directory polling tick.
- Reduced status polling from 1.0 s to 0.4 s and the directory fallback tick
  from 1.5 s to 0.7 s.
- Thumbnail generation now shows the thumbnail as soon as ffmpeg produces it;
  duration probing runs separately and updates the card when ready.
- Existing in-memory thumbnail/texture and persisted duration caches are still
  used, so already-seen clips render instantly.

## Easier hotkey setup without hand-editing niri config

- Added a **Record…** button in **Settings → Hotkey**. Click it and press the
  shortcut you want; Clippiz converts it to niri syntax automatically.
- Supports Super (`Mod`), Ctrl, Alt, Shift, letters, digits, function keys,
  Print and common special keys, with clear validation messages.
- Clippiz can now **automatically add its include line** to
  `~/.config/niri/config.kdl`:
  - validates the proposed config with `niri validate` when available;
  - keeps a one-time `config.kdl.clippiz-backup` backup;
  - writes atomically and never duplicates the include line;
  - runs automatically when applying settings, opening the gallery, or
    clicking **Enable automatically** in Settings/banner.
- Turning a new shortcut on is now: click **Record…**, press keys, click
  **Apply**. No copying include lines or editing niri config by hand.

## Earlier permission fixes included in this build

- Direct-monitor capture no longer launches `gpu-screen-recorder` when
  `gsr-kms-server` lacks `CAP_SYS_ADMIN`, preventing recurring `pkexec` prompt
  loops.
- PAM `faillock` lockouts are detected before opening another polkit prompt;
  the UI shows the unlock time, failed-attempt count and reset command.
- Authentication failures explain that polkit wants the normal Linux account
  password (not the root password) and include the manual `sudo setcap`
  fallback.

## Reliability / test coverage

- Added unit and GUI coverage for key-event shortcut formatting, automatic
  niri include installation (backup, validation failure safety, idempotence),
  stats cards, folder button and shortcut recorder dialog.
- Full Linux test suite passes after the changes.
