# Overnight Upgrades Log

1. Player playback speed and loop mode now persist across sessions, alongside volume/window preferences.
2. Player resume positions now follow clips across rename/move/category rename/delete and are cleared when clips are deleted.
3. `clippiz clips` now ignores symlinked clips/categories and uses one lstat snapshot, avoiding crashes when files disappear during listing.
