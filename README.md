# Clippiz for Windows

**Clippiz is a local-only game clipping app for Windows 10/11 x64.**
Save the last moments of gameplay to an MP4, then find, trim, merge, and share
clips from the built-in gallery.

This branch contains the complete Windows app, installer, tests, build
scripts, and the shared modules it uses. Linux install paths live on their own
branches; see [Other install branches](#other-install-branches).

## One-step install

Install the latest published release from PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install-windows.ps1 | iex"
```

The bootstrap downloads the self-contained installer and
`SHA256SUMS-windows.txt`, verifies the SHA-256 checksum, installs missing
per-user Python 3.12 and FFmpeg, installs Clippiz under
`%LOCALAPPDATA%\Programs\Clippiz`, creates Desktop and Start Menu shortcuts,
and launches Clippiz. It needs internet access but no OBS, winget, or admin
password.

Prefer clicking? Download and run **`ClippizInstaller.exe`** from the
[latest release](https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest),
or use the portable **`Clippiz.exe`**. The v0.1.1 portable download needs
FFmpeg available on your system; the installer sets it up for you.

Pass installer options through the bootstrap, for example:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\install-windows.ps1 -StartWithWindows
```

Supported options include `-InstallDir`, `-InstallObs`, `-NoFfmpeg`,
`-NoDesktopShortcut`, `-NoStartMenuShortcut`, `-NoLaunch`, and
`-StartWithWindows`.

## Install from this branch

```powershell
git clone --branch windows --single-branch https://github.com/zllyforthewin3456/clippiz-desktop.git Clippiz-Windows
cd Clippiz-Windows
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1
```

Or run `windows\install.cmd` from Explorer. This installs the local source
without downloading a release.

## Build

The release build produces the standalone `Clippiz.exe` and the embedded
`ClippizInstaller.exe`:

```powershell
powershell -ExecutionPolicy Bypass -File .\windows\build_windows.ps1
powershell -ExecutionPolicy Bypass -File .\windows\build_installer.ps1
```

Requirements for building or running from source are Python 3.10+ and FFmpeg;
see [`windows/README.md`](windows/README.md) for full usage, capture settings,
command-line options, theme personalization, and test instructions.

## Other install branches

| Platform | Branch | Install entry point |
| --- | --- | --- |
| Windows 10/11 x64 | `windows` (this branch) | `install-windows.ps1` / `ClippizInstaller.exe` |
| Arch Linux + niri | [`arch-niri`](https://github.com/zllyforthewin3456/clippiz-desktop/tree/arch-niri) | Arch portable installer / AUR package |
| GNOME, KDE, Hyprland, Sway, X11 | [`linux-desktops`](https://github.com/zllyforthewin3456/clippiz-desktop/tree/linux-desktops) | Arch portable installer / AUR package |
| Repository overview | [`main`](https://github.com/zllyforthewin3456/clippiz-desktop) | Links to every branch and release download |

## Privacy and license

Clippiz is local-only: no accounts, no uploads, and no telemetry. Clippiz is
licensed under GPL-3.0-only; see [`LICENSE`](LICENSE) and
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).
