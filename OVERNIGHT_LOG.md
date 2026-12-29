# Overnight Upgrades Log

1. Player playback speed and loop mode now persist across sessions, alongside volume/window preferences.
2. Player resume positions now follow clips across rename/move/category rename/delete and are cleared when clips are deleted.
3. `clippiz clips` now ignores symlinked clips/categories and uses one lstat snapshot, avoiding crashes when files disappear during listing.
4. Stale category styles are pruned when folders disappear from disk, and duration caches are cleaned when categories are renamed/deleted.
5. Added a configurable player shortcut (default `C`) to save the current frame as JPEG, with tooltip and Settings support.
6. Added Longest-first and Shortest-first gallery sorting backed by cached clip durations, re-sorting automatically as durations finish loading.
7. Added a Recent 7d gallery chip/filter that shows clips saved in the last week and persists like other filters.
8. Selection bar can now batch-favorite or unfavorite all selected clips in one click with a single favorites save.
9. Added a “Copy paths” batch action that copies newline-separated absolute clip paths for all selected clips.
10. Added Ctrl+A select-all-visible and Ctrl+Shift+A clear-selection shortcuts, while preserving normal Ctrl+A text selection in the search box.
11. Gallery now garbage-collects orphaned thumbnail cache files for deleted/renamed/modified clips while skipping symlinks and in-progress temp files.
12. Stale player resume positions for deleted/moved-away clips are pruned periodically during gallery scans, preventing unbounded state growth.
13. Daemon housekeeping now removes old abandoned `.trim-*`/`.merge-*`/`.frame-*` temp files from clips and category folders after crashes.
14. Daemon housekeeping now prunes old/extra converted MP4 files from the share clipboard cache to keep cache storage bounded.
15. App profile rows now have a Duplicate action that inserts a uniquely named editable copy next to the original.
16. Single and batch favorite toggles now update star buttons and counts in place instead of rebuilding every clip card, avoiding grid flicker and large-library lag.
17. Hotkey validation now detects active bindings already used elsewhere in the user's niri config (including included files) and rejects conflicts with the offending file path.
18. Added a library Import action (and safe copy helper) to copy external MP4/MKV/MOV/WebM clips into the current category without overwriting or following symlinks.
19. Gallery refreshes now preserve the scroll position when clips/favorites change, and Esc clears search, then selection, then category filter in order.
20. Expanded `clippiz clips` with `--category`, `--uncategorized`, `--search`, `--sort` (newest/oldest/name/size) and `--limit` for scriptable clip browsing.
21. Added locked atomic `config.update_config()` merging and switched player preference writes to it, preventing concurrent volume/speed/loop saves from overwriting each other.
22. Added configurable player shortcuts for cycling playback speed (`S`) and toggling loop (`L`), with tooltips and Settings rows.
23. Added configurable player volume Up/Down shortcuts that adjust volume in 5% steps with tooltip hints and persisted volume.
24. The Latest Capture stat card is now clickable and opens the newest clip in the built-in player.
25. External video files can now be dragged from a file manager onto a category chip/section and are safely imported into that category.
26. Added `clippiz stats [--json]` for total clip count/size, recent-7-day count, newest/oldest timestamps and category breakdown.
27. Every config save now preserves the previous valid `config.json.bak` (mode 0600) for manual recovery if a later edit/settings bug causes trouble.
28. Theme edits now reload CSS and branding automatically via a debounced `Gio.FileMonitor`, updating open gallery/settings windows without clicking Reload.
29. Added `clippiz doctor --json` structured diagnostics output with per-check levels/details, session metadata and failure/warning summary.
30. Added `clippiz import FILE... [--category NAME] [--json]` to safely copy external clips into the library from scripts/terminals.
31. Added `clippiz cleanup [--json]` to run safe housekeeping for stale temp files, share cache, orphan category styles and dead player positions.
32. Gallery refreshes now reuse existing clip-card widgets (detaching/reinserting them) instead of recreating every card, eliminating thumbnail/card churn on adds, moves and filter refreshes.
33. Settings → Clips now includes a Library usage row (clip count, total size, free disk space) with a Refresh button, backed by a shared maintenance helper.
34. “Open in folder” now asks org.freedesktop.FileManager1 to select the exact clip file first, falling back to opening the containing folder when unavailable.
35. `clippiz doctor` now checks the configured save hotkey for conflicts across active niri config/include files and reports them as a warning.
36. Settings → Hotkey now shows a live conflict warning with the existing niri file path while editing a shortcut, before Apply is clicked.
37. Extracted external-player command selection and added a clip context-menu “Play in external player” action with ffplay/mpv/xdg-open fallback.
38. The player header now has “Show clip in file manager” (FileManager1 with folder fallback) and “Copy clip path” buttons.
39. Added `clippiz play [CLIP] [--json]` to launch a specific or newest clip through ffplay/mpv/xdg-open with filename lookup in categories.
40. Settings → About now has an “Upgrades & changelog” viewer that displays the bundled upgrades/README.md in a scrollable, selectable dialog.
41. Extracted clip filename validation into shared `clip_names.py` so gallery and CLI commands use identical extension/control-character rules.
42. Added `clippiz rename CLIP NEW_NAME [--json]` using shared filename validation and collision-safe no-overwrite rename.
43. Added `clippiz move CLIP [CATEGORY] [--json]` for safe category moves from scripts and terminals.
44. Added `clippiz frame CLIP [POSITION] [--json]` to export a JPEG still through the existing safe frame extractor.
45. Added `clippiz trim CLIP START END [--json]` for non-destructive frame-accurate trimming from the CLI.
46. Added `clippiz merge CLIP... [--output-dir DIR] [--json]` using the existing normalized multi-clip merge pipeline.
47. Added `clippiz duplicate CLIP [--name NAME] [--json]` for collision-safe clip copies beside the original.
48. Added validated `clippiz restore-config [--json]` to restore `config.json.bak` safely (keeping the previous live config as the new backup).
49. Added `clippiz clips --favorites` to filter the listing to starred clips using the same favorites store as the gallery.
50. Added `clippiz clips --recent DAYS` to filter clips by modification age, complementing the gallery Recent filter.
51. Added `clippiz categories` subcommands (list/create/rename/delete) with clip counts, safe collision handling, JSON output and explicit `--yes` for deletion.
52. Added `clippiz config get KEY` and `config set KEY VALUE` with JSON-string/boolean parsing, key whitelist validation and normalized persistence.
53. Extracted the persistent duration cache into shared `clip_meta.py` (with a path/mtime/size lookup helper) so gallery and CLI reuse one safe implementation.
54. `clippiz clips` now exposes cached durations in JSON, adds `--with-duration` formatting and supports duration-based `--sort longest|shortest`.
55. `clippiz stats` now reports favorite count, largest clip name/size and total known duration from the shared duration cache.
56. `clippiz clips --json` now includes each clip’s `favorite` flag alongside its cached duration.
57. Added `clippiz favorites` subcommands (`list`, `add CLIP`, `remove CLIP`) using the same favorite markers and pruning as the gallery.
58. `clippiz cleanup` now also prunes stale favorite markers and duration-cache entries for deleted/renamed clips.
59. Added `clippiz open-folder [--category NAME] [--print-only] [--json]` to open the clips root or a category folder safely.
60. `clippiz cleanup` now removes empty category folders (never symlinks/hidden folders) and strips their stale style metadata.
61. Added `clippiz config list [--json]` to inspect all normalized settings in text or JSON form.
62. Added `clippiz config reset --yes [--json]` to atomically restore validated default settings while keeping the old file as config.json.bak.
63. Added `clippiz config export [FILE]` and `config import FILE [--json]` for sharing or restoring validated JSON settings.
64. `clippiz doctor` now checks config backup integrity and reports library clip count/size/free space plus low-disk warnings.
65. Added a safe hidden `.trash` store module with atomic manifest, collision-safe move, listing, restore-to-original-path and empty operations.
66. Added `clippiz trash` subcommands (`list`, `restore ID`, `empty --yes`) with JSON output for the reversible trash store.
67. Gallery single/batch delete now moves clips into the hidden reversible Trash store instead of permanently unlinking files.
68. Added `clippiz share CLIP [--json]` to prepare MP4 clips for clipboard/chat sharing and convert non-MP4 clips via the share cache.
69. Added `clippiz autostart status|on|off [--json]` to inspect and toggle the XDG login autostart entry without opening Settings.
70. Added `clippiz positions list|clear` commands with JSON output and explicit `--all --yes` confirmation for bulk resume-position cleanup.
71. Added `clippiz export-catalog [FILE]` to dump a versioned JSON snapshot of clips, metadata, durations, favorites, stats and category styles.
72. Added 30-day trash expiry pruning (`trash.prune_trash`) and wired it into `clippiz cleanup`.
73. Added non-destructive `maintenance.preview_retention` and `clippiz retention [--apply] [--json]` to preview/apply retention and max-clip rules.
74. Added configurable 60-second skip hotkeys (`Page_Up` / `Page_Down` by default) alongside the existing 10-second skips.
75. Escaped quotes/backslashes in `niri.include_line()` to prevent malformed KDL or injection when the install path contains unusual characters.
76. Scrolling the mouse wheel over the player stage adjusts volume in 5% steps with the same persisted/debounced path as the slider.
77. Restored the clip-path formatter after the shared filename refactor and added a “Duplicate clip” context-menu action using collision-safe copy.
78. Added `clippiz clip-info [CLIP] [--hash] [--json]` showing size, mtime, category, cached duration, favorite state, resume position and optional SHA-256.
79. Expanded `clippiz clips` filters with `--older-than DAYS`, `--min-size BYTES` and `--max-size BYTES` for retention/audit scripts.
80. Moved thumbnail cache filename hashing into `clip_meta.thumbnail_cache_name` with a reusable safe orphan-thumbnail pruning helper.
81. `clippiz cleanup` now removes orphan thumbnail JPEGs using the shared deterministic cache naming, keeping cache storage bounded.
82. Added a fourth Library stats card showing total clip count, favorite count and recent-7-day count.
83. Added `clippiz trash prune --days N --yes [--json]` for age-based trash expiry with explicit confirmation.
84. Added `clippiz categories clear-empty [--json]` to remove empty category folders and their stale styles.
85. Centralized all safe housekeeping steps in `maintenance.safe_cleanup()` and simplified `clippiz cleanup` to use the shared aggregator.
86. Added a “Clean up storage now” action in Settings → Storage that runs safe housekeeping in a worker thread and reports the removed item count.
87. `clippiz stats` now reports trash count/size plus thumbnail and share-cache file counts and storage usage.
88. Added `clippiz cleanup --trash-days DAYS` to control how aggressively expired trash entries are pruned.
89. CLI category rename/delete now remaps favorite markers and saved player resume positions along with moved clips.
90. `clippiz frame` now accepts `--output-dir DIR` (with symlink validation) for extracting stills outside the clip folder.
91. Added `--output-dir DIR` to `clippiz trim` (and `trim_clip`) with symlink-safe destination validation.
92. Added `merge_clips(..., output_filename=...)` and `clippiz merge --output-name NAME.mp4` with extension validation and collision-safe naming.
93. Added atomic `player_state.clear_all_positions()` and switched `clippiz positions clear --all` to use it.
94. Settings → Storage now has a “Clear player resume positions” button backed by atomic player-state clearing.
95. Extracted ffprobe duration and ffmpeg thumbnail generation into shared `media.py`, re-exported by the gallery for existing tests/UI.
96. Added `clippiz thumbnail CLIP [--output FILE] [--json]` using the shared ffmpeg thumbnail generator with output-path validation.
97. Added `clippiz enable-hotkey [--json]` to write binds and auto-add the validated Clippiz include line to niri config.
98. Added `clippiz theme-status [--json]` to inspect active theme folder fields, derived colors and asset paths.
99. Added `clippiz config diff FILE [--json]` to show normalized setting differences between an exported config and the current config.
100. Settings → Storage now has a Trash section showing clip count/size with Open folder and Restore all actions; restored the external-drop URI parser after the shared filename refactor.
101. Added `clippiz logs [--which daemon|gui|gsr|all] [--lines N] [--json]` to inspect recent app logs without opening files manually.
102. Added `clippiz export-clips DEST CLIP... [--json]` to copy selected clips to a destination folder with a JSON metadata manifest.
103. `clippiz categories list` now includes per-category total size plus persisted color/icon style in text and JSON output.
104. `clippiz import` now accepts folders and imports their direct video files in sorted order (still rejecting symlinks).
105. Added `clippiz duplicates [--json]` to detect byte-identical clips using size grouping and SHA-256 hashing.
106. Settings → About now has a Logs folder row with an Open button for quick access to daemon/gui/gsr logs.
107. Added `favorite` sort mode to `clippiz clips --sort` that lists starred clips first, then newest first.
108. Added configurable player “Reset playback speed to 1×” hotkey (default `1`) alongside speed cycling.
109. `clippiz stats` now includes per-category total byte sizes via `category_sizes`.
110. `clippiz categories create` now accepts validated `--color` and `--icon` style options and reports them in JSON output.
111. Added `clippiz categories style NAME [--color C] [--icon I]` to update existing category colors/icons from the CLI.
112. Settings → About now has a Config folder row with an Open button for direct access to config.json and backups.
113. `clippiz doctor` now reports active theme folder name/app name, whether theme.json loaded, and custom background image status.
114. Added `niri.remove_include()` and `clippiz disable-hotkey [--json]` to safely remove Clippiz's include line with validation and backup.
115. Added `favorites.toggle_favorite()` and `clippiz favorites toggle CLIP [--json]` for one-command star toggling.
116. Added `trash.restore_all()` and routed the Settings Trash restore-all action through it for consistent oldest-first collision-safe restores.
117. Added `--loop` to `clippiz play` and loop flags to the shared external player command builder for ffplay/mpv.
118. Added Ctrl+Shift+F gallery shortcut/action to favorite or unfavorite all selected clips.
119. Added Ctrl+Shift+C to copy selected clip paths and Ctrl+O to open the clips folder from the gallery.
120. Added `clippiz clips --paths` for clean newline-separated full paths suitable for shells and scripting.
121. Gallery now watches the clips directory with a debounced Gio.FileMonitor for near-instant refresh of external file changes, falling back to polling if monitoring fails.
122. `clippiz import` and `categories.import_clip` now support `--move` to relocate source files into the library without overwrite.
123. Added configurable previous/next frame player hotkeys (`Comma`/`Period` by default) with button tooltip hints and validation aliases.
124. Settings → About now has Diagnostics → Copy, copying version, recorder version, paths, theme name, hotkey and live capture state for support/debugging.
125. Added `--mute` to `clippiz play` and audio-disable flags to the shared external player command builder for ffplay/mpv.
126. `clippiz stats` now reports filesystem free/total bytes alongside library size for capacity monitoring.
127. `clippiz doctor` now reports trash status with restorable clip count/size and warns when Trash is non-empty.
128. `maintenance.safe_cleanup()` and `clippiz cleanup` now report a combined `total_removed` count across all housekeeping categories.
129. `clippiz share` now accepts multiple clips, preserving single-clip JSON output while adding batch `items`/`errors` and partial-failure reporting.
130. Installer updates now replace the app `src/` tree completely so stale `__pycache__` bytecode and removed modules cannot mask newly installed versions.
131. Refactored the full UI to a dense native desktop aesthetic: flat charcoal/slate surfaces, hairline borders, 2–3px radii, compact layout, monospace data fields, neutral clip overlays, and no gradients, shadows, pill shapes, or UI animations.
132. Refined the flat UI into a finished desktop look: three-tier slate surfaces with hairline dividers, 6–8px card/modal radii, 4–6px controls, 120ms color/opacity transitions, focus rings, 16:9 thumbnail frames with text-only gradient scrims, aligned video-tech pills and dates, and useful empty/loading states.
