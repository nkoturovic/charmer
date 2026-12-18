#!/bin/bash
# Release gate: --dist DIR --claude FILE --previous DIR [--genuine]
# Focused: [--bwrap] KIT [tests.e2e.contract.Client.test_... ...] (default: Podman).
set -euo pipefail
umask 077
root=$(cd "$(dirname "$0")/../.." && pwd -P)
if [[ ${1:-} == --dist ]]; then
    kit=$(mktemp -d /tmp/cm-kit.XXXXXX)
    trap 'rm -rf "$kit"' EXIT
    python3 -IB "$root/tests/e2e/kit.py" "$kit" "$@"
    if command -v bwrap >/dev/null; then
        bash "$0" --bwrap "$kit"
    else
        bash "$0" "$kit"
    fi
    exit
fi
case $1 in
    --bwrap)
        shift
        kit=$(cd "$1" && pwd -P)
        shift
        exec bwrap --die-with-parent --unshare-net --unshare-pid --ro-bind / / --proc /proc --dev /dev \
            --tmpfs /tmp --tmpfs /run --tmpfs "$HOME" --ro-bind "$root" /tmp/src --ro-bind "$kit" /tmp/kit \
            --chdir /tmp/src --clearenv --setenv PATH /usr/bin:/bin \
            bash tests/e2e/run.sh --inside /tmp/kit "$@" ;;
    --inside)
        shift
        kit=$1
        shift ;;
    *)
        kit=$(cd "$1" && pwd -P)
        shift
        podman build -t localhost/charmer-tests "$root/tests/e2e"
        exec podman run --rm --network=none --userns=keep-id --security-opt label=disable \
            -v "$root:/tmp/src:ro" -v "$kit:/kit:ro" -w /tmp/src localhost/charmer-tests \
            bash tests/e2e/run.sh --inside /kit "$@" ;;
esac

case $(uname -s) in
    Linux)
        [[ $root == /tmp/src ]] || exit 1
        python3 -I -c 'import socket,sys; sys.exit({n for _, n in socket.if_nameindex()} != {"lo"})' ;;
    Darwin)
        [[ $root == /private/tmp/cm.* && ${GITHUB_ACTIONS:-} == true ]] || exit 1 ;;
    *) exit 1 ;;
esac
export LANG=C.UTF-8 TERM=xterm-256color DISABLE_AUTOUPDATER=1 DISABLE_UPDATES=1
export CHARMER_TEST_KIT=$kit CHARMER_TEST_GATEWAY=$kit/cli-proxy-api
if [[ -e $kit/genuine ]]; then
    export CHARMER_TEST_GENUINE=1
    set -- tests.e2e.journeys.Upgrade
elif [[ $# == 0 ]]; then
    set -- tests.e2e.gateway tests.e2e.contract tests.e2e.journeys
fi
private=$(mktemp -d /tmp/cm.XXXXXX)
trap 'rm -rf "$private"' EXIT
TMPDIR=$private python3 "$root/tools/test.py" --claude "$kit/claude" -v "$@"
