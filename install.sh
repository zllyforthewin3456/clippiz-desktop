#!/usr/bin/env bash
# One-command GitHub/general installer bootstrap for Clippiz.
set -euo pipefail

# Filled in by packaging/portable/build.sh for release copies.
DEFAULT_VERSION=""
DEFAULT_REPO="zllyforthewin3456/clippiz-desktop"

SCRIPT_SOURCE="${BASH_SOURCE[0]:-}"
if [ -n "$SCRIPT_SOURCE" ] && [ -f "$SCRIPT_SOURCE" ]; then
    SCRIPT_DIR="$(cd -- "$(dirname -- "$SCRIPT_SOURCE")" && pwd)"
else
    SCRIPT_DIR="$PWD"
fi

usage() {
    cat <<'EOF'
Clippiz installer bootstrap

Downloads the latest Clippiz Arch Linux x86_64 installer from GitHub,
verifies it against SHA256SUMS, runs it, and removes the temporary download.

Usage:
  ./install.sh
  ./install.sh [options] [-- installer-options...]

Options:
  --version VERSION     Release version to install (default: latest GitHub release)
  --repo OWNER/REPO     GitHub repository (env: CLIPPIZ_REPO)
  --base-url URL        Download from a release folder or mirror instead of GitHub
                        (env: CLIPPIZ_INSTALL_BASE_URL)
  --kms-permission      Let the installer request direct-monitor permission (pkexec)
  --no-kms-permission   Skip the permission prompt (default)
  -h, --help            Show this help

By default the installer runs with --no-kms-permission, so no admin password is
needed. Wayland uses your desktop's screen picker by default. Direct-monitor
permission can be granted later in Settings → Capture. Put additional options after
--, for example: ./install.sh -- --no-desktop --install-dir /path/to/clippiz

Environment:
  CLIPPIZ_VERSION, CLIPPIZ_REPO, CLIPPIZ_INSTALL_BASE_URL,
  CLIPPIZ_GITHUB_TOKEN (optional, for private GitHub releases; requires curl and Python),
  CLIPPIZ_ALLOW_INSECURE_HTTP (opt-in for http:// mirrors)
EOF
}

die() {
    printf 'Error: %s\n' "$*" >&2
    exit 1
}

have() {
    command -v "$1" >/dev/null 2>&1
}

validate_version() {
    case "$1" in
        ""|*[!0-9A-Za-z._+-]*)
            die "Invalid release version: $1"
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

github_api() {
    local endpoint="$1" accept="$2"
    shift 2
    if [ -n "$AUTH_TOKEN" ]; then
        # Read the header on stdin, not from argv. Do not load a curl config:
        # curl's default is to strip Authorization on cross-origin redirects.
        printf 'Authorization: Bearer %s\n' "$AUTH_TOKEN" |
            curl -q -fsSL --proto '=https' --proto-redir '=https' \
                --connect-timeout 15 -H @- -H "Accept: $accept" \
                "$@" "https://api.github.com/repos/${REPO}/releases/${endpoint}"
        return
    fi
    if have curl; then
        curl -q -fsSL --proto '=https' --proto-redir '=https' \
            --connect-timeout 15 -H "Accept: $accept" \
            "$@" "https://api.github.com/repos/${REPO}/releases/${endpoint}"
        return
    fi
    have wget || return 1
    wget --no-config -q -O - --timeout=30 --header="Accept: $accept" \
        "https://api.github.com/repos/${REPO}/releases/${endpoint}"
}

latest_github_version() {
    local json tag
    json="$(github_api latest application/vnd.github+json --max-time 30)" || return 1
    tag="$(printf '%s\n' "$json" |
        grep -o '"tag_name"[[:space:]]*:[[:space:]]*"[^"]*"' |
        head -n 1 |
        sed -e 's/.*"\([^"]*\)"$/\1/')"
    tag="${tag#v}"
    [ -n "$tag" ] || return 1
    printf '%s\n' "$tag"
}

fetch() {
    local url="$1" out="$2" tmp
    tmp="$(mktemp "${out}.part.XXXXXX")" ||
        die "Could not create a temporary file next to $out"
    if have curl; then
        if ! curl -q -fsSL --retry 2 --connect-timeout 20 \
            -o "$tmp" "$url"; then
            rm -f -- "$tmp"
            die "Download failed: $url"
        fi
    elif have wget; then
        if ! wget --no-config -q -O "$tmp" "$url"; then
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
BASE_URL="${CLIPPIZ_INSTALL_BASE_URL:-${CLIPPIZ_DOWNLOAD_BASE_URL:-}}"
KMS_PERMISSION=0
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
            shift 2
            ;;
        --repo=*)
            REPO="${1#*=}"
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
        --kms-permission)
            KMS_PERMISSION=1
            shift
            ;;
        --no-kms-permission)
            KMS_PERMISSION=0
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
            die "Unknown option: $1 (installer options belong after --; try --help)"
            ;;
        *)
            die "Unexpected argument: $1 (installer options belong after --; try --help)"
            ;;
    esac
done

if [ -z "$REPO" ] && [ -n "$DEFAULT_REPO" ]; then
    REPO="$DEFAULT_REPO"
fi
# Never export credentials to a downloader or to the downloaded installer.
set +x
unset AUTH_TOKEN
AUTH_TOKEN=""
if [ -z "$BASE_URL" ]; then
    AUTH_TOKEN="${CLIPPIZ_GITHUB_TOKEN:-}"
    [[ "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]] ||
        die "Expected a GitHub repository in OWNER/REPO form."
fi
unset CLIPPIZ_GITHUB_TOKEN GITHUB_TOKEN GH_TOKEN
if [ -n "$AUTH_TOKEN" ]; then
    have curl && have python3 || die "Private GitHub downloads require curl and Python."
    [[ "$AUTH_TOKEN" =~ ^[A-Za-z0-9_]+$ ]] || die "Invalid GitHub token format."
fi

if [ "$(uname -s 2>/dev/null || true)" != "Linux" ] ||
    [ "$(uname -m 2>/dev/null || true)" != "x86_64" ]; then
    printf 'Note: Clippiz installers target Arch Linux x86_64; this system is %s %s.\n' \
        "$(uname -s 2>/dev/null || echo unknown)" \
        "$(uname -m 2>/dev/null || echo unknown)" >&2
fi

if [ -z "$VERSION" ]; then
    if [ "$VERSION_EXPLICIT" = 0 ] && [ -z "$BASE_URL" ] && [ -n "$REPO" ]; then
        VERSION="$(latest_github_version 2>/dev/null || true)"
    fi
    if [ -z "$VERSION" ]; then
        VERSION="$(local_version 2>/dev/null || true)"
    fi
fi
[ -n "$VERSION" ] || die "Could not determine a release version; pass --version VERSION."
VERSION="${VERSION#v}"
validate_version "$VERSION"
BUNDLE="clippiz-${VERSION}-archlinux-x86_64"
RUN_NAME="${BUNDLE}.run"

if [ -z "$BASE_URL" ]; then
    if [ -n "$REPO" ]; then
        BASE_URL="https://github.com/${REPO}/releases/download/v${VERSION}"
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
BASE_URL="${BASE_URL%/}"

# curl requires percent-encoded paths in file:// URLs.
if [ "${BASE_URL#file://}" != "$BASE_URL" ] && have python3; then
    base_path="${BASE_URL#file://}"
    encoded="$(python3 -c 'import sys, urllib.parse; print(urllib.parse.quote(sys.argv[1], safe="/"))' "$base_path")"
    BASE_URL="file://${encoded}"
fi

if ! have sha256sum; then
    die "sha256sum is required to verify the download."
fi

TMP="$(mktemp -d "${TMPDIR:-/tmp}/clippiz-install.XXXXXX")" ||
    die "Could not create a temporary download folder"
cleanup() {
    if [ -n "${TMP:-}" ] && [ -d "$TMP" ]; then
        rm -r -- "$TMP" 2>/dev/null || true
    fi
}
trap cleanup EXIT

umask 077
printf 'Downloading Clippiz %s\n' "$VERSION"
printf 'Source: %s\n' "$BASE_URL"
if [ -n "$AUTH_TOKEN" ]; then
    release="$(github_api "tags/v${VERSION}" application/vnd.github+json --max-time 30)" ||
        die "Could not retrieve GitHub release metadata."
    ids="$(python3 -c '
import json, sys
assets = json.load(sys.stdin)["assets"]
for name in sys.argv[1:]:
    ids = [a["id"] for a in assets if a["name"] == name]
    if len(ids) != 1 or type(ids[0]) is not int or ids[0] <= 0:
        sys.exit("Missing or invalid release asset: " + name)
    print(ids[0], end=" ")
' SHA256SUMS "$RUN_NAME" <<< "$release")" || die "Could not select release assets."
    read -r checksum_id installer_id <<< "$ids"
    github_api "assets/${checksum_id}" application/octet-stream -o "$TMP/SHA256SUMS" ||
        die "Could not download the checksum manifest."
    github_api "assets/${installer_id}" application/octet-stream -o "$TMP/${RUN_NAME}" ||
        die "Could not download the installer."
else
    fetch "${BASE_URL}/SHA256SUMS" "$TMP/SHA256SUMS"
    fetch "${BASE_URL}/${RUN_NAME}" "$TMP/${RUN_NAME}"
fi
unset AUTH_TOKEN

expected="$(awk -v f="$RUN_NAME" '$2 == f { print $1; exit }' "$TMP/SHA256SUMS")"
[ -n "$expected" ] || die "SHA256SUMS has no entry for ${RUN_NAME}"
actual="$(sha256sum -- "$TMP/${RUN_NAME}" | awk '{ print $1 }')"
if [ "$actual" != "$expected" ]; then
    die "Checksum mismatch for ${RUN_NAME} (expected ${expected}, got ${actual})"
fi
printf 'Verified %s\n' "$RUN_NAME"

INSTALLER="$TMP/${RUN_NAME}"
chmod +x -- "$INSTALLER"
if [ "$KMS_PERMISSION" = 0 ]; then
    INSTALLER_ARGS=(--no-kms-permission "${INSTALLER_ARGS[@]}")
fi
printf '\nInstalling Clippiz %s...\n' "$VERSION"
"$INSTALLER" "${INSTALLER_ARGS[@]}"
