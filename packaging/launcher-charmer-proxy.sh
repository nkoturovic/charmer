#!/bin/sh
case ${1:-} in
    init) exit 0 ;;
    run) echo 'charmer 3 starts its gateway on demand; this unit is no longer used' ;;
    --version) exec "$(dirname "$0")/charmer" --version ;;
    *) echo 'use: charmer gateway …' >&2; exit 2 ;;
esac
