# Arch Linux / AUR package

`packaging/aur/` contains files for an AUR-style `clippiz-git` package:

- `PKGBUILD` — builds from the current `main` branch and installs code/vendor
  under `/usr/lib/clippiz`
- `clippiz` — `/usr/bin/clippiz` launcher; keeps per-user state in
  `~/.local/share/clippiz` while using the read-only package files for code and
  the vendored `gpu-screen-recorder`
- `clippiz.desktop` — application menu entry

## Test locally

From a checkout of Clippiz:

```bash
cd packaging/aur
makepkg -si
```

(or `makepkg` to build the package without installing).

This installs:

- `/usr/bin/clippiz`
- `/usr/lib/clippiz/` (code + vendored gpu-screen-recorder)
- `/usr/share/applications/clippiz.desktop`
- `/usr/share/icons/hicolor/scalable/apps/clippiz.svg`
- `/usr/share/licenses/clippiz/`

User config, clips, logs, cache and generated niri binds still live in
`~/.local/share/clippiz` (override with `CLIPPIZ_ROOT`).

For a stable AUR submission, replace the git source with the next tagged
release tarball and checksum once that release includes this directory.
