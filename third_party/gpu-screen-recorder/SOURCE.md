# GPU Screen Recorder 6.2.4 — corresponding source

Clippiz bundles the Arch Linux `extra` package
`gpu-screen-recorder 6.2.4-1` (`x86_64`) in `vendor/usr/`. This directory
contains the exact corresponding source and the Arch Linux build files used
for that package.

## Bundled binaries

- Package: `gpu-screen-recorder 6.2.4-1` (`x86_64`)
- Source package: Arch Linux `extra` (`pkgbase = gpu-screen-recorder`)
- Arch packaging commit: `6949bdcb143b52f4d3b60a6b66937098bb3d156c`
  (`upgpkg: 6.2.4-1`, 2026-12-22)
- Packager metadata and the package's original files are preserved under
  `vendor/` (`vendor/.PKGINFO`, `vendor/usr/...`).

## Upstream source

- Upstream project: <https://git.dec05eba.com/gpu-screen-recorder>
- Git remote: `https://repo.dec05eba.com/gpu-screen-recorder`
- Tag: `6.2.4`
- Exact commit: `b54d244b230499cf25c71734dc33b9890790453a`
- License: GPL-3.0-only (`LICENSE` is included in the source archive)

The corresponding source archive is included both in this directory and next
to the release downloads as
`gpu-screen-recorder-6.2.4-source.tar.gz`:

```text
third_party/gpu-screen-recorder/gpu-screen-recorder-6.2.4.tar.gz
sha256: 25f6e6d795a66fed650178f44bfbd859dada01aa89ca6beb9932d8dcaf9ab634
```

It was produced with `git archive` from commit
`b54d244b230499cf25c71734dc33b9890790453a` and contains no `.git` directory.

To retrieve the same source from upstream instead:

```bash
git clone https://repo.dec05eba.com/gpu-screen-recorder.git
cd gpu-screen-recorder
git checkout b54d244b230499cf25c71734dc33b9890790453a
```

## Arch Linux build files

The unmodified Arch Linux packaging files for `6.2.4-1` are in `arch/`:

- `PKGBUILD`
- `.SRCINFO`
- `gpu-screen-recorder.install`
- `LICENSE`, `LICENSES/`, `REUSE.toml`, `.nvchecker.toml`

Source: Arch Linux packaging repository commit
`6949bdcb143b52f4d3b60a6b66937098bb3d156c`
(<https://gitlab.archlinux.org/archlinux/packaging/packages/gpu-screen-recorder/-/commit/6949bdcb143b52f4d3b60a6b66937098bb3d156c>).

The Arch package applies **no patches**: `PKGBUILD` builds upstream tag `6.2.4`
directly with Meson:

```bash
arch-meson build -Dsystemd=true -Dffmpeg_static=false --buildtype=release -Dstrip=true
meson compile -C build
```

The Arch source checksum recorded in `PKGBUILD`/`.SRCINFO` is:

```text
sha512: e26ecb111e3ee375cbbbc2ffce21c70bf5051ee8f6b1a7c22a7a06906c3ebe82ca8811c0e0076736567496e9dc834e3f474f53d2a43af5c950107a0867124649
```

The vendored upstream `LICENSE` and component notices are also available under
`vendor/usr/share/licenses/gpu-screen-recorder/`.
