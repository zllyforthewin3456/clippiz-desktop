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

## Overnight upgrade batch (branch `overnight-upgrades`, 20 commits)

1. Persisted player playback speed and loop mode.
2. Preserved/remapped player resume positions on rename, move, category rename/delete, and deletion.
3. Hardened `clippiz clips` against symlinks and vanished files using stat snapshots.
4. Pruned stale category styles and duration cache entries.
5. Added configurable player Save Frame shortcut (default `C`).
6. Added duration-based gallery sorting (longest/shortest) with auto reorder.
7. Added Recent 7d gallery filter chip.
8. Added batch favorite/unfavorite for selected clips.
9. Added batch Copy Paths for selected clips.
10. Added Ctrl+A select-all-visible and Ctrl+Shift+A clear-selection shortcuts.
11. Added orphaned thumbnail cache garbage collection.
12. Pruned stale player resume positions during gallery scans.
13. Cleaned abandoned trim/merge/frame temp files in daemon housekeeping.
14. Pruned stale share-cache MP4 conversions in daemon housekeeping.
15. Added Duplicate action for per-app profiles.
16. Updated favorite toggles in place without rebuilding the whole grid.
17. Added niri hotkey conflict detection across included config files.
18. Added safe in-app clip import (MP4/MKV/MOV/WebM) with no overwrite/symlink following.
19. Preserved gallery scroll position on refresh and added Escape navigation.
20. Expanded `clippiz clips` with category, uncategorized, search, sort and limit filters.

## Second overnight batch (20 more commits)

21. Thread-safe atomic `config.update_config()` merging for player preferences.
22. Configurable player speed-cycle (`S`) and loop-toggle (`L`) hotkeys.
23. Configurable player volume up/down (`Up`/`Down`) hotkeys.
24. Clickable Latest Capture stat card opens the newest clip.
25. External file drag-and-drop import onto category chips/sections.
26. `clippiz stats` library summary command with JSON mode.
27. Private previous-config backup (`config.json.bak`) on every save.
28. Automatic theme file-monitor reload across open windows.
29. `clippiz doctor --json` structured diagnostics.
30. `clippiz import` CLI for safe library imports.
31. `clippiz cleanup` CLI for safe housekeeping.
32. Clip-card widget reuse across gallery refreshes.
33. Settings Library usage row (count, size, free space).
34. Reveal exact clip file through desktop FileManager1.
35. Doctor hotkey-conflict diagnostics across niri includes.
36. Live hotkey-conflict warning in Settings.
37. External-player context action with shared command helper.
38. Player header reveal-file and copy-path buttons.
39. `clippiz play` CLI for newest/specific clips.
40. Settings upgrades/changelog viewer dialog.

## Third overnight batch (upgrades 41–100)

41. Shared `clip_names.py` filename validation. 42. Safe `clips rename` CLI. 43. Safe `clips move` CLI. 44. Frame extraction CLI. 45. Trim CLI. 46. Merge CLI. 47. Duplicate CLI. 48. Validated config restore CLI. 49. Favorites filter CLI. 50. Recent-days filter CLI. 51. Categories CRUD CLI. 52. Config get/set CLI. 53. Shared `clip_meta.py` duration cache. 54. Duration-aware clips listing/sorting. 55. Richer library stats. 56. Favorite flags in clips JSON. 57. Favorites CLI management. 58. Cleanup prunes favorites/durations. 59. Open-folder CLI. 60. Empty-category pruning. 61. Config list CLI. 62. Config reset CLI. 63. Config export/import CLI. 64. Doctor checks backup and library usage. 65. Reversible `.trash` store module. 66. Trash management CLI. 67. Gallery deletions use Trash. 68. Share preparation CLI. 69. Autostart CLI controls. 70. Player positions CLI. 71. JSON catalog export CLI. 72. Trash expiry pruning. 73. Retention preview/apply CLI. 74. 60-second player skip hotkeys. 75. Escaped niri include paths. 76. Mouse-wheel player volume control. 77. Duplicate clip gallery action/path formatter fix. 78. Clip-info CLI with checksum. 79. Age/size clip filters. 80. Shared thumbnail cache helpers. 81. Orphan thumbnail cleanup CLI. 82. Library totals stat card. 83. Trash prune CLI. 84. Clear-empty categories CLI. 85. Centralized safe-cleanup aggregator. 86. Settings storage cleanup action. 87. Trash/cache usage in stats. 88. Configurable cleanup trash expiry. 89. Category CLI syncs favorites/positions. 90. Frame output directory option. 91. Trim output directory option. 92. Merge custom output filename. 93. Atomic clear-all player positions. 94. Settings clear-positions action. 95. Shared media probe/thumbnail module. 96. Thumbnail CLI command. 97. Automatic hotkey-enable CLI. 98. Theme-status CLI. 99. Config diff CLI. 100. Settings Trash controls and restored external-drop URI parser.

## Fourth overnight batch (upgrades 101–129)

101. Logs inspection CLI. 102. Export-clips folder with manifest. 103. Category size/style in categories list. 104. Folder import CLI. 105. Duplicate clip detection. 106. Logs folder access in Settings. 107. Favorites-first clip sort. 108. Player speed-reset hotkey. 109. Per-category sizes in stats. 110. Category create color/icon options. 111. Category style update CLI. 112. Config folder access in Settings. 113. Theme status in doctor. 114. Safe disable-hotkey/include removal. 115. Favorites toggle helper/CLI. 116. Trash restore-all helper. 117. External player loop option. 118. Gallery favorite-selected shortcut. 119. Gallery copy-paths/open-folder shortcuts. 120. Clips `--paths` output. 121. Live clips directory file monitor. 122. Import move mode. 123. Player frame-step hotkeys. 124. Copy diagnostics from Settings. 125. Muted external playback CLI. 126. Disk capacity in stats. 127. Trash status in doctor. 128. Total removed count from cleanup. 129. Batch sharing in CLI. 130. Installer update clears stale `src/__pycache__` and removed modules. 131. Flat, dense, native desktop UI refactor with hairline borders, compact spacing, monospace data fields, and no gradients, shadows, pills, or UI animations. 132. UI polish pass with three-tier surface hierarchy, 6–8px card/modal geometry, 4–6px controls, 120ms hover states, focus rings, 16:9 thumbnail frames, text-only scrims, aligned resolution/fps pills and dates, and useful empty/loading states.
