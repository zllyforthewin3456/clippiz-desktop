only THE LINUX VERSIONS HAVE YET BEEN TESTED THE WINDOWS VERSION WILL INCLUDE BUGS AND UI MISTAKES

# Clippiz

**Clippiz is a local-only game clipping app: save the last moments of gameplay
to an MP4, then find, trim, merge, and share clips from the gallery.**

This repository is split into three self-contained install branches so each
platform has its own source, installer files, build workflow, and setup guide.
Pick the branch for your system:

| Platform | Branch | Covers | Install entry point |
| --- | --- | --- | --- |
| **Windows 10/11 x64** | [`windows`](https://github.com/zllyforthewin3456/clippiz-desktop/tree/windows) | Native Windows app with built-in FFmpeg capture | PowerShell one-liner, `ClippizInstaller.exe`, portable `Clippiz.exe` |
| **Arch Linux + niri** | [`arch-niri`](https://github.com/zllyforthewin3456/clippiz-desktop/tree/arch-niri) | niri on Wayland with automatic hotkey setup and Dynamic Cast Target capture | Portable `.run` installer, `.tar.gz`, or Arch package recipe |
| **Other Arch Linux desktops** | [`linux-desktops`](https://github.com/zllyforthewin3456/clippiz-desktop/tree/linux-desktops) | GNOME, KDE Plasma, Hyprland, Sway, and X11 capture/setup guides | Portable `.run` installer, `.tar.gz`, or Arch package recipe |

## Windows

Install the latest release from PowerShell:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -Command "irm https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install-windows.ps1 | iex"
```

Prefer clicking? Download and run
[`ClippizInstaller.exe`](https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/ClippizInstaller.exe)
or use the portable
[`Clippiz.exe`](https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/Clippiz.exe).
The v0.1.1 portable download needs FFmpeg available on your system; the
installer sets it up for you.

Source and full Windows setup, installer options, built-in capture settings,
and build instructions:
[`windows` branch](https://github.com/zllyforthewin3456/clippiz-desktop/tree/windows).

```powershell
git clone --branch windows --single-branch https://github.com/zllyforthewin3456/clippiz-desktop.git Clippiz-Windows
```

## Arch Linux + niri

Install the latest Arch Linux build with the verified helper:

```bash
curl -fsSL https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install.sh | bash
```

Or download the `.run` installer, `.tar.gz` portable archive, and
`SHA256SUMS` from the
[latest release](https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest).
The installer uses a separate `clippiz-arch-desktops` app location and installs
only per-user shortcuts. Review every option and the niri capture/hotkey setup
in the
[`arch-niri` branch README](https://github.com/zllyforthewin3456/clippiz-desktop/blob/arch-niri/README.md).

```bash
git clone --branch arch-niri --single-branch https://github.com/zllyforthewin3456/clippiz-desktop.git Clippiz-Arch-Niri
```

## Other Linux desktops

GNOME Wayland, KDE Plasma Wayland, Hyprland, Sway, and X11 use the same
verified Arch Linux release downloads:

```bash
curl -fsSL https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install.sh | bash
```

Desktop-specific portal packages, capture setup, and global save shortcut
instructions are in the
[`linux-desktops` branch README](https://github.com/zllyforthewin3456/clippiz-desktop/blob/linux-desktops/README.md).

```bash
git clone --branch linux-desktops --single-branch https://github.com/zllyforthewin3456/clippiz-desktop.git Clippiz-Linux-Desktops
```

## Releases, privacy, and license

- **Downloads and checksums:** [GitHub Releases](https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest)
- **Local-only by design:** no accounts, uploads, or telemetry. Platform
  privacy details and limitations are documented in each branch README.
- **License:** GPL-3.0-only. See [`LICENSE`](LICENSE) and
  [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md).

The `main` branch contains this overview and the workflow that publishes both
platforms in one release. Application source and installer files live on
their respective install branches.
