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
  curl -fsSL https://github.com/zllyforthewin3456/clippiz-desktop/releases/latest/download/install.sh | bash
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
needed; Portal picker capture works immediately and direct-monitor permission can
be granted later in Settings → Capture. Put additional installer options after
--, for example: ./install.sh -- --no-desktop --install-dir /path/to/clippiz

Environment:
  CLIPPIZ_VERSION, CLIPPIZ_REPO, CLIPPIZ_INSTALL_BASE_URL,
  CLIPPIZ_GITHUB_TOKEN / GITHUB_TOKEN / GH_TOKEN (for private repositories),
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

github_headers() {
    local url="$1"
    if [ -n "${AUTH_TOKEN:-}" ]; then
        case "$url" in
            https://github.com/*|https://api.github.com/*|https://raw.githubusercontent.com/*)
                printf '%s\n' "Authorization: Bearer ${AUTH_TOKEN}"
                ;;
        esac
    fi
}

latest_github_version() {
    local repo="$1" json tag header_args=()
    local token_header
    token_header="$(github_headers "https://api.github.com/repos/${repo}/releases/latest")"
    if have curl; then
        if [ -n "$token_header" ]; then
            header_args=(-H "$token_header")
        fi
        json="$(curl -fsSL --connect-timeout 15 --max-time 30 \
            -H 'Accept: application/vnd.github+json' "${header_args[@]}" \
            "https://api.github.com/repos/${repo}/releases/latest" 2>/dev/null)" || return 1
    elif have wget; then
        if [ -n "$token_header" ]; then
            header_args=(--header="$token_header")
        fi
        json="$(wget -q -O - --header='Accept: application/vnd.github+json' \
            "${header_args[@]}" \
            "https://api.github.com/repos/${repo}/releases/latest" 2>/dev/null)" || return 1
    else
        return 1
    fi
    tag="$(printf '%s\n' "$json" |
        grep -o '"tag_name"[[:space:]]*:[[:space:]]*"[^"]*"' |
        head -n 1 |
        sed -e 's/.*"\([^"]*\)"$/\1/')"
    tag="${tag#v}"
    [ -n "$tag" ] || return 1
    printf '%s\n' "$tag"
}

fetch() {
    local url="$1" out="$2" tmp token_header header_args=()
    tmp="$(mktemp "${out}.part.XXXXXX")" ||
        die "Could not create a temporary file next to $out"
    token_header="$(github_headers "$url")"
    if have curl; then
        if [ -n "$token_header" ]; then
            header_args=(-H "$token_header")
        fi
        if ! curl -fsSL --retry 2 --connect-timeout 20 "${header_args[@]}" \
            -o "$tmp" "$url"; then
            rm -f -- "$tmp"
            die "Download failed: $url"
        fi
    elif have wget; then
        if [ -n "$token_header" ]; then
            header_args=(--header="$token_header")
        fi
        if ! wget -q -O "$tmp" "${header_args[@]}" "$url"; then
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
AUTH_TOKEN="${CLIPPIZ_GITHUB_TOKEN:-${GITHUB_TOKEN:-${GH_TOKEN:-}}}"

if [ "$(uname -s 2>/dev/null || true)" != "Linux" ] ||
    [ "$(uname -m 2>/dev/null || true)" != "x86_64" ]; then
    printf 'Note: Clippiz installers target Arch Linux x86_64; this system is %s %s.\n' \
        "$(uname -s 2>/dev/null || echo unknown)" \
        "$(uname -m 2>/dev/null || echo unknown)" >&2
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
fetch "${BASE_URL}/SHA256SUMS" "$TMP/SHA256SUMS"
fetch "${BASE_URL}/${RUN_NAME}" "$TMP/${RUN_NAME}"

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
