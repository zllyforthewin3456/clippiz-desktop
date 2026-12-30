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

From a checkout of `zllyforthewin3456/clippiz-desktop`, push the version tag:

```bash
git tag -a v0.1.1 -m "Clippiz 0.1.1"
git push origin v0.1.1
```

The tag push triggers `.github/workflows/release.yml`, which checks that the
tag matches `clippiz.__version__`, rebuilds the Linux downloads on Ubuntu with
the repository baked into `dist/download.sh` and `dist/install.sh`, builds the
Windows exe and installer on Windows, and creates a GitHub Release with the
Linux builds, GPU Screen Recorder corresponding source tarball, their
checksums, `SHA256SUMS`, `dist/download.sh`, `dist/install.sh`, and the Windows
release files and `SHA256SUMS-windows.txt` attached. Use authenticated GitHub
access if the repository is private.

The workflow uses the repository's default `GITHUB_TOKEN` with
`contents: write` permission (already declared in the workflow).

For a local build, you can set the default repository yourself:

```bash
CLIPPIZ_REPO=zllyforthewin3456/clippiz-desktop ./packaging/portable/build.sh
```

## Manual upload / GitHub CLI

If GitHub Actions is not used, publish the built files manually:

```bash
gh release create v0.1.1 \
  dist/clippiz-0.1.1-archlinux-x86_64.run \
  dist/clippiz-0.1.1-archlinux-x86_64.run.sha256 \
  dist/clippiz-0.1.1-archlinux-x86_64.tar.gz \
  dist/clippiz-0.1.1-archlinux-x86_64.tar.gz.sha256 \
  dist/gpu-screen-recorder-6.2.4-source.tar.gz \
  dist/gpu-screen-recorder-6.2.4-source.tar.gz.sha256 \
  dist/SHA256SUMS \
  dist/download.sh \
  dist/install.sh \
  --title "Clippiz 0.1.1" \
  --generate-notes
```

Or upload the same files to any static file host / release page. Windows
assets can be added from `dist/windows-release/` after building them with
`windows\build_windows.ps1` and `windows\build_installer.ps1`. Always publish
`SHA256SUMS` (or the matching `.sha256` files) and
`gpu-screen-recorder-6.2.4-source.tar.gz` next to the downloads. Pass
`--base-url URL` to `download.sh` if hosting the files outside GitHub Releases.
`download.sh` reports checksum mismatches and refuses to keep a corrupted
download.

## Arch / AUR package

Arch packaging files live in `packaging/aur/` (`clippiz-arch-desktops-git` PKGBUILD, launcher
wrapper and desktop entry). See `packaging/aur/README.md`; for a stable AUR
release pin the next tagged source tarball and checksum there.
