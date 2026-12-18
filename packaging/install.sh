#!/bin/sh
set -eu
umask 077

release='@VERSION@'
signer='@SIGNER@'
checksums='@CHECKSUMS@'
version=$release
source_dir=
CHARMER_NO_MODIFY_PATH=
export CHARMER_NO_MODIFY_PATH

die() {
    printf 'charmer: %s\n' "$*" >&2
    exit 1
}

if [ "$(id -u)" = 0 ] && [ -n "${SUDO_USER:-}" ]; then
    die 'Run the installer as your own user, without sudo.'
fi
while [ "$#" -gt 0 ]; do
    case $1 in
        --version) version=${2:?--version needs a release number}; shift ;;
        --from-dir) source_dir=${2:?--from-dir needs a folder}; shift ;;
        --no-modify-path) CHARMER_NO_MODIFY_PATH=1 ;;
        *) die 'Usage: sh install.sh [--version X.Y.Z] [--from-dir DIR] [--no-modify-path]' ;;
    esac
    shift
done
case $version in ''|*[!0-9.]*) die 'Use the installer published with the release.' ;; esac
printf '%s\n' "$version" | grep -Eq '^[0-9]+\.[0-9]+\.[0-9]+$' || die 'Use a version like 3.0.0.'

case $(uname -s) in
    Linux)
        case $(uname -m) in
            x86_64|amd64) target=linux-x86_64 ;;
            aarch64|arm64) target=linux-aarch64 ;;
            *) die 'Use Linux on x86_64 or aarch64.' ;;
        esac
        libc=$(getconf GNU_LIBC_VERSION 2>/dev/null || :)
        printf '%s\n' "$libc" | awk -F '[ .]' '$1=="glibc" && ($2>2 || ($2==2 && $3>=17)) {ok=1} END {exit !ok}' ||
            die 'Use Linux with glibc 2.17 or newer, not musl.'
        case $(uname -r) in
            *Microsoft*) die 'Use WSL 2, not WSL 1.' ;;
            *microsoft*)
                home=$(CDPATH='' cd "$HOME" && pwd -P)
                fs=$(awk -v p="$home/" '
                    index(p, $2 "/") == 1 && length($2) >= best {best = length($2); fs = $3}
                    END {print fs}' /proc/mounts)
                case $fs:$home/ in
                    drvfs:*|9p:*|v9fs:*|*:/mnt/[A-Za-z]/*)
                        die 'Use a Linux home folder inside WSL 2, not a Windows drive.' ;;
                esac ;;
        esac ;;
    Darwin)
        mac=$(SYSTEM_VERSION_COMPAT=0 sw_vers -productVersion)
        [ "${mac%%.*}" -ge 13 ] || die 'Upgrade to macOS 13 or newer.'
        case $(uname -m) in
            arm64) target=darwin-arm64 ;;
            x86_64)
                target=darwin-x86_64
                if [ "$(sysctl -n sysctl.proc_translated 2>/dev/null || :)" = 1 ]; then target=darwin-arm64; fi ;;
            *) die 'Use macOS on arm64 or x86_64.' ;;
        esac ;;
    *) die 'Use Linux or macOS. On Windows, run this installer inside WSL 2.' ;;
esac

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
trap 'exit 1' HUP INT TERM
base=https://github.com/nkoturovic/charmer/releases/download/v$version
fetch() {
    if [ -n "$source_dir" ]; then
        cp "$source_dir/$1" "$work/$1"
    elif command -v curl >/dev/null 2>&1; then
        curl --proto '=https' --tlsv1.2 -fsSL --retry 3 -o "$work/$1" "$base/$1"
    else
        wget --https-only -q -O "$work/$1" "$base/$1"
    fi
}

fetch MANIFEST.json
fetch SHA256SUMS
fetch SHA256SUMS.sshsig
top=charmer-$version-$target
asset=$top.tar.gz
verify=no
if command -v ssh-keygen >/dev/null 2>&1; then
    # Probe support separately: a failed signature must never select the fallback.
    case $(LC_ALL=C ssh-keygen -Y verify </dev/null 2>&1 || :) in
        *'option -- Y'*|*"option -- 'Y'"*) ;;
        *) verify=yes ;;
    esac
fi
if [ "$verify" = yes ]; then
    printf '%s\n' "$signer" >"$work/allowed_signers"
    ssh-keygen -Y verify -f "$work/allowed_signers" -I release@charmer -n charmer-release \
        -s "$work/SHA256SUMS.sshsig" <"$work/SHA256SUMS" || die 'Invalid release signature. Nothing was installed.'
else
    [ "$version" = "$release" ] || die 'Install OpenSSH 8.1 or newer, or use the installer for this version.'
    echo 'ssh-keygen verification is unavailable. Using the checksums built into this installer.' >&2
    printf '%s\n' "$checksums" >"$work/SHA256SUMS"
fi
expected=$(awk -v n="$asset" '$2==n {print $1}' "$work/SHA256SUMS")
[ "${#expected}" = 64 ] || die 'No unique checksum for this bundle. Get a fresh release.'
fetch "$asset"
if command -v sha256sum >/dev/null 2>&1; then
    actual=$(sha256sum <"$work/$asset")
else
    actual=$(shasum -a 256 <"$work/$asset")
fi
[ "${actual%% *}" = "$expected" ] || die 'Bundle checksum mismatch. Nothing was installed.'
mkdir "$work/unpack"
tar -xzf "$work/$asset" -C "$work/unpack"
[ "$(ls -A "$work/unpack")" = "$top" ] || die 'Invalid bundle. Get a fresh release.'
bundle=$work/unpack/$top
[ -d "$bundle" ] && [ ! -L "$bundle" ] || die 'The bundle is not a folder. Get a fresh release.'
"$bundle/bin/charmer" self-install "$bundle"
