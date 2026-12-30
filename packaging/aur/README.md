# Arch Linux / AUR package

`packaging/aur/` contains files for an AUR-style `clippiz-arch-desktops-git` package:

- `PKGBUILD` — builds from the current `main` branch and installs code/vendor
  under `/usr/lib/clippiz-arch-desktops`
- `clippiz` — `/usr/bin/clippiz-arch-desktops` launcher; keeps per-user state in
  `~/.local/share/clippiz-arch-desktops` while using the read-only package files for code and
  the vendored `gpu-screen-recorder`
- `clippiz.desktop` — application menu entry

## Test locally

From a checkout of Clippiz with Git credentials for this private repository:

```bash
cd packaging/aur
makepkg -si
```

(or `makepkg` to build the package without installing).

This installs:

- `/usr/bin/clippiz-arch-desktops`
- `/usr/lib/clippiz-arch-desktops/` (code + vendored gpu-screen-recorder)
- `/usr/share/applications/app.clippiz.ArchDesktops.desktop`
- `/usr/share/icons/hicolor/scalable/apps/clippiz-arch-desktops.svg`
- `/usr/share/licenses/clippiz-arch-desktops-git/`

User config, clips, logs, cache and generated niri binds still live in
`~/.local/share/clippiz-arch-desktops` (override with `CLIPPIZ_ROOT`).

For a stable AUR submission, replace the git source with the next tagged
release tarball and checksum once that release includes this directory.
