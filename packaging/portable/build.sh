#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

if [[ "$(uname -m)" != "x86_64" ]]; then
    echo "This vendored gpu-screen-recorder build targets x86_64." >&2
    exit 1
fi
for tool in tar gzip sha256sum awk sed python3; do
    if ! command -v "$tool" >/dev/null 2>&1; then
        echo "Missing build tool: $tool" >&2
        exit 1
    fi
done

VERSION="$(PYTHONDONTWRITEBYTECODE=1 PYTHONPATH="$ROOT/src${PYTHONPATH:+:$PYTHONPATH}" python3 -c 'from clippiz import __version__; print(__version__)')"
BUNDLE="clippiz-${VERSION}-archlinux-x86_64"
GSR_SOURCE_NAME="gpu-screen-recorder-6.2.4-source.tar.gz"
GSR_SOURCE_SRC="$ROOT/third_party/gpu-screen-recorder/gpu-screen-recorder-6.2.4.tar.gz"
if [ ! -f "$GSR_SOURCE_SRC" ]; then
    echo "Missing bundled GPU Screen Recorder source archive: $GSR_SOURCE_SRC" >&2
    exit 1
fi
mkdir -p "$ROOT/dist"
ARCHIVE="$ROOT/dist/${BUNDLE}.tar.gz"
INSTALLER="$ROOT/dist/${BUNDLE}.run"
DOWNLOAD_SCRIPT="$ROOT/dist/download.sh"
INSTALL_SCRIPT="$ROOT/dist/install.sh"
GSR_SOURCE_OUT="$ROOT/dist/${GSR_SOURCE_NAME}"
RELEASE_REPO="${CLIPPIZ_REPO:-${GITHUB_REPOSITORY:-zllyforthewin3456/clippiz-arch-desktops}}"

# Explicitly include runtime files and bundled third-party source only. User
# config, clips, logs, caches, test roots, scratch artifacts, and Git metadata
# never enter the download. Use the runtime artwork for the top-level icon too.
tar \
    --sort=name \
    --mtime='@0' \
    --owner=0 \
    --group=0 \
    --numeric-owner \
    --exclude='*/__pycache__' \
    --exclude='*.pyc' \
    --transform='s,^packaging/portable/launch.sh$,launch.sh,' \
    --transform='s,^packaging/portable/README.md$,PORTABLE-INSTALL.md,' \
    --transform="s,^,${BUNDLE}/," \
    --use-compress-program='gzip -n' \
    -cf "$ARCHIVE" \
    clippiz \
    bin/clippiz \
    src/clippiz \
    vendor/usr/bin \
    vendor/usr/share/licenses/gpu-screen-recorder \
    README.md \
    LICENSE \
    THIRD_PARTY_NOTICES.md \
    docs/architecture.md \
    docs/showcase \
    bugs/known-issues.md \
    upgrades \
    packaging/portable/README.md \
    packaging/portable/launch.sh \
    third_party/gpu-screen-recorder \
    -C src/clippiz/assets clippiz.svg

# Single-file download: a shell installer header followed by the tar.gz bytes.
{
    sed -e "s/@VERSION@/${VERSION}/g" -e "s/@BUNDLE@/${BUNDLE}/g" \
        packaging/portable/installer.sh.in
    cat "$ARCHIVE"
} > "$INSTALLER"
chmod 0755 "$INSTALLER"

# Bundle the downloader and one-command installer with version/repository set.
python3 - "$ROOT/download.sh" "$DOWNLOAD_SCRIPT" "$ROOT/install.sh" "$INSTALL_SCRIPT" "$VERSION" "$RELEASE_REPO" <<'PY'
import re
import sys

src_download, dst_download, src_install, dst_install, version, repo = sys.argv[1:7]


def shell_dq(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("$", "\\$")
        .replace("`", "\\`")
    )


for src, dst in ((src_download, dst_download), (src_install, dst_install)):
    text = open(src, encoding="utf-8").read()
    text, n1 = re.subn(
        r"^DEFAULT_VERSION=.*$",
        'DEFAULT_VERSION="' + shell_dq(version) + '"',
        text,
        count=1,
        flags=re.M,
    )
    text, n2 = re.subn(
        r"^DEFAULT_REPO=.*$",
        'DEFAULT_REPO="' + shell_dq(repo) + '"',
        text,
        count=1,
        flags=re.M,
    )
    if n1 != 1 or n2 != 1:
        raise SystemExit(f"{src} is missing DEFAULT_VERSION/DEFAULT_REPO")
    with open(dst, "w", encoding="utf-8") as fh:
        fh.write(text)
PY
chmod 0755 "$DOWNLOAD_SCRIPT" "$INSTALL_SCRIPT"
cp -f -- "$GSR_SOURCE_SRC" "$GSR_SOURCE_OUT"

(
    cd "$ROOT/dist"
    sha256sum "${BUNDLE}.tar.gz" > "${BUNDLE}.tar.gz.sha256"
    sha256sum "${BUNDLE}.run" > "${BUNDLE}.run.sha256"
    sha256sum "${GSR_SOURCE_NAME}" > "${GSR_SOURCE_NAME}.sha256"
    sha256sum "${BUNDLE}.tar.gz" "${BUNDLE}.run" \
        "${GSR_SOURCE_NAME}" install.sh > "SHA256SUMS"
)
printf 'Built portable archive:\n  %s\n' "$ARCHIVE"
printf 'Built downloadable installer:\n  %s\n' "$INSTALLER"
printf 'Built download helper:\n  %s\n' "$DOWNLOAD_SCRIPT"
printf 'Built GitHub installer bootstrap:\n  %s\n' "$INSTALL_SCRIPT"
printf 'Bundled third-party corresponding source:\n  %s\n' "$GSR_SOURCE_OUT"
printf 'Checksums:\n  %s\n  %s\n  %s\n  %s\n' \
    "$ARCHIVE.sha256" "$INSTALLER.sha256" "$GSR_SOURCE_OUT.sha256" "$ROOT/dist/SHA256SUMS"
