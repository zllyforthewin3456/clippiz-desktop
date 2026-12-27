# Third-party notices

Clippiz bundles the following third-party component:

- **GPU Screen Recorder 6.2.4** (`vendor/usr/bin/gpu-screen-recorder` and
  helper binaries) — licensed under **GPL-3.0-only**. The full license and
  component-specific license notices are included under
  `vendor/usr/share/licenses/gpu-screen-recorder/`.
  Upstream project: <https://git.dec05eba.com/gpu-screen-recorder>
  - Bundled binaries: Arch Linux `extra` package
    `gpu-screen-recorder 6.2.4-1` (`x86_64`), built from Arch packaging commit
    `6949bdcb143b52f4d3b60a6b66937098bb3d156c`.
  - Corresponding source: upstream tag `6.2.4`, exact commit
    `b54d244b230499cf25c71734dc33b9890790453a`. The exact source archive is
    published next to the downloads as
    `gpu-screen-recorder-6.2.4-source.tar.gz` and is also included inside the
    portable archive under `third_party/gpu-screen-recorder/`.
  - The unmodified Arch build files (`PKGBUILD`, `.SRCINFO`, install script)
    and full source/build instructions are in
    `third_party/gpu-screen-recorder/SOURCE.md` and
    `third_party/gpu-screen-recorder/arch/`. No patches are applied by the
    Arch package.

Clippiz itself is licensed under GPL-3.0-only; see `LICENSE`.
