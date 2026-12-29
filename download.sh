#!/usr/bin/env bash
# Download, verify, and optionally install a published Clippiz release.
set -euo pipefail

# Filled in by packaging/portable/build.sh for the downloadable release copy.
DEFAULT_VERSION=""
DEFAULT_REPO=""

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

usage() {
    cat <<'EOF'
Clippiz downloader

Downloads the Clippiz installer and portable archive from a release page,
verifies them against the published SHA256SUMS file, and optionally runs the
installer.

Usage:
  ./download.sh [options] [-- installer-options...]

Source options:
  --repo OWNER/REPO    GitHub repository to download from
                       (env: CLIPPIZ_REPO; default: local ./dist when built,
                       otherwise this script's repository)
  --base-url URL       Download from a release folder or static host instead
                       of GitHub (env: CLIPPIZ_DOWNLOAD_BASE_URL)
  --version VERSION    Release version (default: latest GitHub release, or
                       the version bundled with this script)

Download options:
  --dir DIR            Destination folder (default: ./clippiz-download)
  --installer          Download only the single-file .run installer
  --archive            Download only the portable .tar.gz archive
                       (default: download both)
  --install            Run the verified installer after downloading; extra
                       arguments after -- are passed to the installer
  -h, --help           Show this help

Environment:
  CLIPPIZ_VERSION, CLIPPIZ_REPO, CLIPPIZ_DOWNLOAD_BASE_URL,
  CLIPPIZ_DOWNLOAD_DIR, CLIPPIZ_ALLOW_INSECURE_HTTP (opt-in for http://)

Examples:
  ./download.sh
  ./download.sh --repo zllyforthewin3456/clippiz-arch-desktops --version 0.1.1
  ./download.sh --base-url https://example.org/clippiz/v0.1.1
  ./download.sh --install -- --no-kms-permission
EOF
}

die() {
    printf 'Error: %s\n' "$*" >&2
    exit 1
}

have() {
    command -v "$1" >/dev/null 2>&1
}

repo_from_remote() {
    local url="${1%.git}"
    url="${url%/}"
    case "$url" in
        git@github.com:*)
            url="${url#git@github.com:}"
            ;;
        ssh://git@github.com/*)
            url="${url#ssh://git@github.com/}"
            ;;
        https://github.com/*)
            url="${url#https://github.com/}"
            ;;
        http://github.com/*)
            url="${url#http://github.com/}"
            ;;
        *)
            return 1
            ;;
    esac
    case "$url" in
        ""|*/*/*|/*|*/)
            return 1
            ;;
        */*)
            printf '%s\n' "$url"
            ;;
        *)
            return 1
            ;;
    esac
}

local_version() {
    if [ -n "$DEFAULT_VERSION" ]; then
        printf '%s\n' "$DEFAULT_VERSION"
        return 0
    fi
    local init="$SCRIPT_DIR/src/clippiz/__init__.py"
    [ -f "$init" ] || return 1
    sed -n 's/^__version__ = "\([^"]*\)".*/\1/p' "$init" | head -n 1
}

latest_github_version() {
    local repo="$1" json tag
    have curl || return 1
    json="$(curl -fsSL --connect-timeout 15 --max-time 30 \
        -H 'Accept: application/vnd.github+json' \
        "https://api.github.com/repos/${repo}/releases/latest" 2>/dev/null)" || return 1
    tag="$(printf '%s\n' "$json" |
        grep -o '"tag_name"[[:space:]]*:[[:space:]]*"[^"]*"' |
        head -n 1 |
        sed -e 's/.*"\([^"]*\)"$/\1/')"
    tag="${tag#v}"
    [ -n "$tag" ] || return 1
    printf '%s\n' "$tag"
}

validate_version() {
    case "$1" in
        ""|*[!0-9A-Za-z._+-]*)
            die "Invalid release version: $1"
            ;;
    esac
}

fetch() {
    local url="$1" out="$2" tmp
    tmp="$(mktemp "${out}.part.XXXXXX")" ||
        die "Could not create a temporary file next to $out"
    if have curl; then
        if ! curl -fsSL --retry 2 --connect-timeout 20 -o "$tmp" "$url"; then
            rm -f -- "$tmp"
            die "Download failed: $url"
        fi
    elif have wget; then
        if ! wget -q -O "$tmp" "$url"; then
            rm -f -- "$tmp"
            die "Download failed: $url"
        fi
    else
        rm -f -- "$tmp"
        die "curl or wget is required to download Clippiz"
    fi
    mv -f -- "$tmp" "$out"
}

VERSION="${CLIPPIZ_VERSION:-}"
VERSION_EXPLICIT=0
[ -n "$VERSION" ] && VERSION_EXPLICIT=1
REPO="${CLIPPIZ_REPO:-}"
REPO_EXPLICIT=0
[ -n "$REPO" ] && REPO_EXPLICIT=1
BASE_URL="${CLIPPIZ_DOWNLOAD_BASE_URL:-}"
DEST="${CLIPPIZ_DOWNLOAD_DIR:-}"
WANT_INSTALLER=0
WANT_ARCHIVE=0
SELECTED=0
DO_INSTALL=0
INSTALLER_ARGS=()

while [ $# -gt 0 ]; do
    case "$1" in
        --version)
            [ $# -ge 2 ] || die "Missing value for $1"
            VERSION="$2"
            VERSION_EXPLICIT=1
            shift 2
            ;;
        --version=*)
            VERSION="${1#*=}"
            VERSION_EXPLICIT=1
            shift
            ;;
        --repo)
            [ $# -ge 2 ] || die "Missing value for $1"
            REPO="$2"
            REPO_EXPLICIT=1
            shift 2
            ;;
        --repo=*)
            REPO="${1#*=}"
            REPO_EXPLICIT=1
            shift
            ;;
        --base-url)
            [ $# -ge 2 ] || die "Missing value for $1"
            BASE_URL="$2"
            shift 2
            ;;
        --base-url=*)
            BASE_URL="${1#*=}"
            shift
            ;;
        --dir)
            [ $# -ge 2 ] || die "Missing value for $1"
            DEST="$2"
            shift 2
            ;;
        --dir=*)
            DEST="${1#*=}"
            shift
            ;;
        --installer)
            WANT_INSTALLER=1
            SELECTED=1
            shift
            ;;
        --archive)
            WANT_ARCHIVE=1
            SELECTED=1
            shift
            ;;
        --install)
            DO_INSTALL=1
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        --)
            shift
            INSTALLER_ARGS=("$@")
            break
            ;;
        -*)
            die "Unknown option: $1 (try --help)"
            ;;
        *)
            die "Unexpected argument: $1 (try --help)"
            ;;
    esac
done

if [ "$SELECTED" = 0 ]; then
    WANT_INSTALLER=1
    WANT_ARCHIVE=1
fi
if [ "$DO_INSTALL" = 1 ] && [ "$WANT_INSTALLER" = 0 ]; then
    die "--install requires the installer (do not combine with archive-only)"
fi
if [ "${#INSTALLER_ARGS[@]}" -gt 0 ] && [ "$DO_INSTALL" = 0 ]; then
    die "Arguments after -- require --install"
fi

if [ "$(uname -s 2>/dev/null || true)" != "Linux" ] ||
    [ "$(uname -m 2>/dev/null || true)" != "x86_64" ]; then
    printf 'Note: published Clippiz builds target Arch Linux x86_64; this system is %s %s.\n' \
        "$(uname -s 2>/dev/null || echo unknown)" \
        "$(uname -m 2>/dev/null || echo unknown)" >&2
fi

if [ -z "$REPO" ] && [ -n "$DEFAULT_REPO" ]; then
    REPO="$DEFAULT_REPO"
    REPO_EXPLICIT=1
fi

LOCAL_DIST=0
if [ -z "$BASE_URL" ] && [ "$REPO_EXPLICIT" = 0 ]; then
    candidate_version="${VERSION:-$(local_version 2>/dev/null || true)}"
    candidate_version="${candidate_version#v}"
    case "$candidate_version" in
        ""|*[!0-9A-Za-z._+-]*) ;;
        *)
            candidate_bundle="clippiz-${candidate_version}-archlinux-x86_64"
            if [ -f "$SCRIPT_DIR/dist/${candidate_bundle}.run" ] &&
                [ -f "$SCRIPT_DIR/dist/${candidate_bundle}.tar.gz" ]; then
                VERSION="$candidate_version"
                LOCAL_DIST=1
                BASE_URL="file://${SCRIPT_DIR}/dist"
            fi
            ;;
    esac
fi

if [ -z "$REPO" ] && [ "$LOCAL_DIST" = 0 ]; then
    remote="$(git -C "$SCRIPT_DIR" remote get-url origin 2>/dev/null || true)"
    if [ -n "$remote" ]; then
        REPO="$(repo_from_remote "$remote" 2>/dev/null || true)"
    fi
fi

if [ -z "$VERSION" ]; then
    if [ "$VERSION_EXPLICIT" = 0 ] && [ -z "$BASE_URL" ] && [ -n "$REPO" ]; then
        VERSION="$(latest_github_version "$REPO" 2>/dev/null || true)"
    fi
    if [ -z "$VERSION" ]; then
        VERSION="$(local_version 2>/dev/null || true)"
    fi
fi
[ -n "$VERSION" ] || die "Could not determine a release version; pass --version VERSION."
VERSION="${VERSION#v}"
validate_version "$VERSION"
BUNDLE="clippiz-${VERSION}-archlinux-x86_64"

if [ -z "$BASE_URL" ]; then
    if [ -n "$REPO" ]; then
        BASE_URL="https://github.com/${REPO}/releases/download/v${VERSION}"
    elif [ -f "$SCRIPT_DIR/dist/${BUNDLE}.run" ] && [ -f "$SCRIPT_DIR/dist/${BUNDLE}.tar.gz" ]; then
        BASE_URL="file://${SCRIPT_DIR}/dist"
    else
        die "No download source configured. Pass --repo OWNER/REPO, set CLIPPIZ_REPO, or pass --base-url URL."
    fi
fi

case "$BASE_URL" in
    https://*|file://*) ;;
    http://*)
        if [ "${CLIPPIZ_ALLOW_INSECURE_HTTP:-0}" != "1" ]; then
            die "Refusing insecure http:// download source; use https://, file://, or set CLIPPIZ_ALLOW_INSECURE_HTTP=1"
        fi
        ;;
    *)
        die "Unsupported download source URL (use https:// or file://): $BASE_URL"
        ;;
esac

# curl requires percent-encoded paths in file:// URLs.
if [ "${BASE_URL#file://}" != "$BASE_URL" ] && have python3; then
    base_path="${BASE_URL#file://}"
    encoded="$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe="/"))' "$base_path")"
    BASE_URL="file://${encoded}"
fi

DEST="${DEST:-clippiz-download}"
case "$DEST" in
    "~")
        DEST="$HOME"
        ;;
    "~/"*)
        DEST="$HOME/${DEST#\~/}"
        ;;
esac
mkdir -p -- "$DEST"
DEST="$(cd -- "$DEST" && pwd)"

printf 'Downloading Clippiz %s\n' "$VERSION"
printf 'Source: %s\n' "$BASE_URL"
fetch "${BASE_URL}/SHA256SUMS" "$DEST/SHA256SUMS"

download_and_verify() {
    local name="$1" target="$DEST/$1" expected actual
    fetch "${BASE_URL}/${name}" "$target"
    expected="$(awk -v f="$name" '$2 == f { print $1; exit }' "$DEST/SHA256SUMS")"
    [ -n "$expected" ] || {
        rm -f -- "$target"
        die "SHA256SUMS has no entry for $name"
    }
    actual="$(sha256sum -- "$target" | awk '{ print $1 }')"
    if [ "$actual" != "$expected" ]; then
        rm -f -- "$target"
        die "Checksum mismatch for $name (expected $expected, got $actual)"
    fi
    printf 'Verified %s\n' "$name"
}

[ "$WANT_INSTALLER" = 1 ] && download_and_verify "${BUNDLE}.run"
[ "$WANT_ARCHIVE" = 1 ] && download_and_verify "${BUNDLE}.tar.gz"

if [ "$DO_INSTALL" = 1 ]; then
    installer="$DEST/${BUNDLE}.run"
    chmod +x -- "$installer"
    printf '\nRunning verified installer %s\n' "$installer"
    exec "$installer" "${INSTALLER_ARGS[@]}"
fi

printf '\nDownloaded and verified Clippiz %s in %s\n' "$VERSION" "$DEST"
if [ "$WANT_INSTALLER" = 1 ]; then
    printf 'Install:\n  "%s"\n' "$DEST/${BUNDLE}.run"
fi
if [ "$WANT_ARCHIVE" = 1 ]; then
    printf 'Run the portable build:\n  tar -xzf "%s" -C "%s"\n  "%s/%s/launch.sh"\n' \
        "$DEST/${BUNDLE}.tar.gz" "$DEST" "$DEST" "$BUNDLE"
fi
