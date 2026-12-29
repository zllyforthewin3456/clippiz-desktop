# Install Clippiz

## One-command install from GitHub

```bash
curl -fsSL https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install.sh | bash
```

This downloads the installer and `SHA256SUMS`, verifies the checksum, runs the
per-user installer with `--no-kms-permission` (no admin prompt; Portal picker
works immediately), and removes the temporary download. Use
`bash -s -- --kms-permission` to request direct-monitor permission during
installation, or forward installer flags after `--` (for example
`bash -s -- -- --no-desktop`). The files below remain available for manual
setup and portable use.

Clippiz is a local-only game clipper for **Arch Linux x86_64 + niri**.
Choose one of these downloads:

- **`install.sh`** — one-command bootstrap that verifies and installs the
  release (recommended).
- **`download.sh`** — download helper that fetches the release files, verifies
  their SHA-256 checksums, and can run the installer.
- **`clippiz-0.1.1-archlinux-x86_64.run`** — recommended single-file
  installer. It installs a per-user copy, a launcher symlink, an application
  menu entry, and an icon; no root or system-wide files are used.
- **`clippiz-0.1.1-archlinux-x86_64.tar.gz`** — relocatable folder. Extract
  it anywhere writable and run `./launch.sh`.

## Download helper (recommended)

From the project's GitHub Releases page
(<https://github.com/zllyforthewin3456/clippiz-desktop/releases>):

```bash
curl -fsSLO https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/download.sh
chmod +x download.sh
./download.sh
./download.sh --install   # optional: run the verified installer
```

`download.sh` saves both builds and `SHA256SUMS` into `./clippiz-download`,
checks every checksum, and prints the next commands. Use `--installer` or
`--archive` to fetch only one build, `--dir DIR` for another destination, or
`--base-url URL` for a static mirror. Extra arguments after `--` are passed to
the installer when `--install` is used (for example
`./download.sh --install -- --no-kms-permission`).

To verify a manual download before running it (from the folder containing the
files):

```bash
sha256sum -c clippiz-0.1.1-archlinux-x86_64.run.sha256
```

## Installer

```bash
chmod +x clippiz-0.1.1-archlinux-x86_64.run
./clippiz-0.1.1-archlinux-x86_64.run
```

During installation the installer asks for system authentication once to grant
the bundled `gsr-kms-server` the `CAP_SYS_ADMIN` capability needed for direct
monitor capture, so starting direct monitor capture later will not prompt.
Cancel it to continue with Portal picker (no permission needed); use
`--no-kms-permission` to skip it, or grant it later in **Settings → Capture →
Direct monitor permission → Grant…**. Re-running the installer repeats the
one-time grant if the updated binary no longer has the capability.

Defaults:

- app folder: `$XDG_DATA_HOME/clippiz` (usually
  `~/.local/share/clippiz`)
- launcher symlink: `~/.local/bin/clippiz`
- menu entry: `~/.local/share/applications/clippiz.desktop`
- icon: `~/.local/share/icons/hicolor/scalable/apps/clippiz.svg`

The app is not installed system-wide and does not call `sudo`. If
`~/.local/bin` is not in your `PATH`, use the full path or launch
**Clippiz** from your app menu.

Useful installer options:

```text
--install-dir DIR   Install the app folder at DIR
--bin-dir DIR       Put the launcher symlink in DIR
--no-links          Do not create the launcher symlink
--no-desktop        Do not install the menu entry or icon
--no-kms-permission Skip the one-time direct-monitor permission prompt
--uninstall         Stop capture and remove the app + shortcuts
--purge             With --uninstall, also delete config, clips and logs
```

Re-running the installer updates the app code and keeps your config, clips,
logs, cache, portal token, and niri binds inside the install folder.
`--uninstall` keeps a timestamped backup of `config/` and `clips/`; use
`--uninstall --purge` to delete everything.

## Host requirements

The download contains Clippiz and the `gpu-screen-recorder` executables
plus their license notices. It uses the host's GTK and multimedia libraries.
On Arch, these host packages need to already be available:

`gtk4`, `libadwaita`, `python-gobject`, `ffmpeg`,
`xdg-desktop-portal`, `xdg-desktop-portal-gnome`, and optionally `libnotify`.

The vendored recorder is the x86_64 Arch build of gpu-screen-recorder 6.2.4
and links against system FFmpeg, PipeWire, Wayland, VA-API, and related
libraries. The app's `doctor` command checks the installed runtime
dependencies. The GNOME portal backend is recommended for niri; direct KMS
capture works after granting the one-time `gsr-kms-server` capability
described above.

## First run

1. Launch **Clippiz** from your app menu or run
   `~/.local/share/clippiz/clippiz` (or `./launch.sh` in the
   extracted portable folder).
2. Opening Clippiz starts the background daemon in **Capture stopped**
   state; it does not start recording by itself. Click **Start capture** in
   the gallery status bar, then choose a monitor or window in the first portal
   screen-picker dialog. A **Clippiz** icon appears in your system tray
   while the background daemon is running (it stays there when the gallery is
   closed and when recording is stopped); while recording, the icon has a
   green dot. Click the tray icon to open the gallery; right-click it for
   **Open Clippiz** or **Quit Clippiz** (quits the gallery, capture
   and daemon).
3. Use **Save Clip** in the gallery. Click a clip to open the built-in player
   (play/pause, 10-second skip back/forward, clickable progress bar, mute,
   fullscreen, and optional/changeable player shortcuts in
   **Settings → Player shortcuts**). In **Settings → Capture** choose
   **Recording source**: **Full Screen** keeps the existing monitor/Portal
   behavior, while **Specific App / Game** lists running niri windows and
   captures only the selected window via niri's Dynamic Cast Target (choose
   “niri Dynamic Cast Target” in the screen picker when prompted; capture stops
   if the window closes). Use **New category** and **Move** in the gallery to
   organize clips, and choose the sound played on each save (including your own
   MP3/audio file via **Choose…**) in **Settings → Sounds**. Change replay
   duration, encoder, audio, or the save hotkey in **Settings**.
4. To enable the niri hotkey, open **Settings → Hotkey**, click **Record…**,
   press your shortcut and click **Apply**. Clippiz writes its include line to
   `~/.config/niri/config.kdl` automatically (validated, with a one-time
   backup). `clippiz include-line` remains available for manual setups.
5. Stop capture with `clippiz stop-daemon` before moving or removing the
   install folder.

## Portable archive alternative

```bash
tar -xzf clippiz-0.1.1-archlinux-x86_64.tar.gz
cd clippiz-0.1.1-archlinux-x86_64
./launch.sh
```

Extract into a directory you own and can write to. Paths with spaces are
supported. Configuration, clips, logs, cache, and the portal token stay inside
that folder. Call the full path from that folder or use Settings → Hotkey to
enable the niri shortcut automatically.

## License and corresponding source

Clippiz is licensed under GPL-3.0-only; see `LICENSE` and
`THIRD_PARTY_NOTICES.md`. GPU Screen Recorder's license notices are under
`vendor/usr/share/licenses/gpu-screen-recorder/`.

GPU Screen Recorder 6.2.4 is bundled from the Arch Linux `extra` package
`gpu-screen-recorder 6.2.4-1`. Its exact upstream corresponding source (tag
`6.2.4`, commit `b54d244b230499cf25c71734dc33b9890790453a`) is included in the
portable archive under `third_party/gpu-screen-recorder/` and published beside
the downloads as `gpu-screen-recorder-6.2.4-source.tar.gz`. The unmodified
Arch Linux build files (`PKGBUILD`, `.SRCINFO`, install script) and full
source/build instructions are in `third_party/gpu-screen-recorder/SOURCE.md`
and `third_party/gpu-screen-recorder/arch/`. The Arch package applies no
patches.
