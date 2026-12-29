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

Publishing needs a Git remote you control. From this folder, create a fresh
repository and push it to a new GitHub repository (set your own Git author
identity first if needed):

```bash
git init
git add .
git commit -m "Clippiz 0.1.1"
git remote add origin git@github.com:zllyforthewin3456/clippiz-desktop.git
git push -u origin HEAD
git tag -a v0.1.1 -m "Clippiz 0.1.1"
git push origin v0.1.1
```

The tag push triggers `.github/workflows/release.yml`, which checks that the
tag matches `clippiz.__version__`, rebuilds the downloads on Ubuntu with the
repository baked into `dist/download.sh` and `dist/install.sh`, and creates a
GitHub Release with `dist/*.run`, `dist/*.tar.gz`, the GPU Screen Recorder
corresponding source tarball, their checksums, `SHA256SUMS`,
`dist/download.sh`, and `dist/install.sh` attached. Public download URL shape:

```text
https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install.sh
https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/download.sh
https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/clippiz-0.1.1-archlinux-x86_64.run
https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/clippiz-0.1.1-archlinux-x86_64.tar.gz
https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/gpu-screen-recorder-6.2.4-source.tar.gz
```

The workflow needs the repository's default `GITHUB_TOKEN` with
`contents: write` permission (already declared in the workflow). It injects
`CLIPPIZ_REPO=${{ github.repository }}` into the build so the published
`download.sh` works without extra arguments.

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

Or upload the same files to any static file host / release page. Always publish
`SHA256SUMS` (or the matching `.sha256` files) and
`gpu-screen-recorder-6.2.4-source.tar.gz` next to the downloads. Pass
`--repo zllyforthewin3456/clippiz-desktop --version 0.1.1` or `--base-url URL` to
`download.sh` if it is hosted somewhere other than GitHub Releases.
`download.sh` reports checksum mismatches and refuses to keep a corrupted
download.

## Arch / AUR package

Arch packaging files live in `packaging/aur/` (`clippiz-git` PKGBUILD, launcher
wrapper and desktop entry). See `packaging/aur/README.md`; for a stable AUR
release pin the next tagged source tarball and checksum there.
