# Publishing a Clippiz release

The downloadable artifacts are built locally by `./packaging/portable/build.sh`
and written to `dist/`:

- `clippiz-0.1.1-archlinux-x86_64.run` — per-user installer
- `clippiz-0.1.1-archlinux-x86_64.tar.gz` — portable archive
- `gpu-screen-recorder-6.2.4-source.tar.gz` — corresponding source for the
  bundled GPU Screen Recorder binaries (also under
  `third_party/gpu-screen-recorder/` in the repo and portable archive)
- `download.sh` — verified download helper for the release
- `install.sh` — one-command GitHub release installer bootstrap
- matching `.sha256` files and `SHA256SUMS`

## Before publishing

1. Run the test suite and build the downloads:

   ```bash
   ./tests/run.sh
   ./packaging/portable/build.sh
   (cd dist && sha256sum -c SHA256SUMS)
   bash -n dist/download.sh
   bash -n dist/install.sh
   ```

2. The project is licensed GPL-3.0-only (`LICENSE`); bundled GPU Screen Recorder
   notices are in `THIRD_PARTY_NOTICES.md` and
   `vendor/usr/share/licenses/gpu-screen-recorder/`. The bundled Arch package
   `gpu-screen-recorder 6.2.4-1` has its exact corresponding source and build
   files in `third_party/gpu-screen-recorder/`; make sure
   `gpu-screen-recorder-6.2.4-source.tar.gz` is published with every binary
   release.
3. Check the version in `src/clippiz/__init__.py` and tag the release with a
   matching `v<version>` tag.
4. Make sure no local runtime data is committed (`config/`, `clips/`, `logs/`,
   `run/`, `cache/`, `integrations/`, `tests/tmp/` are git-ignored).

## GitHub Release (automated)

The [release workflow on `main`](https://github.com/zllyforthewin3456/clippiz-desktop/blob/main/.github/workflows/release.yml)
builds the shared Arch downloads from `linux-desktops` and the Windows
downloads from `windows`. Both installers are attached to the same release
so the latest-download links work on both platforms.

After updating the version and testing the platform branches, update
`LINUX_SOURCE_SHA` and `WINDOWS_SOURCE_SHA` in the `main` release workflow
to the full commit IDs of the tested sources. Tag that `main` commit with
the new version:

```bash
git switch main
git tag -a vX.Y.Z -m "Clippiz X.Y.Z"
git push origin refs/tags/vX.Y.Z
```

For a local build, you can set the default repository yourself:

```bash
CLIPPIZ_REPO=zllyforthewin3456/clippiz-desktop ./packaging/portable/build.sh
```

## Static mirrors

For separate Linux downloads, use a static mirror. Always publish
`SHA256SUMS` (or the matching `.sha256` files) and
`gpu-screen-recorder-6.2.4-source.tar.gz` next to the downloads. Pass
`--base-url URL` to `download.sh` if hosting the files outside GitHub Releases.
`download.sh` reports checksum mismatches and refuses to keep a corrupted
download.

## Arch / AUR package

Arch packaging files live in `packaging/aur/` (`clippiz-arch-desktops-git` PKGBUILD, launcher
wrapper and desktop entry). See `packaging/aur/README.md`; for a stable AUR
release pin the next tagged source tarball and checksum there.
