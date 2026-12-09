#!/usr/bin/env bash
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
case "${1:-}" in
    prepare)
        python3 -B "$here/prepare.py"
        python3 -B "$here/run.py" reference
        ;;
    run)
        shift
        bash "$here/../common/build.sh"
        python3 -B "$here/run.py" run "$@"
        ;;
    check) python3 -B "$here/run.py" check ;;
    *) echo "usage: $0 {prepare|run [MODE ...]|check}" >&2; exit 2 ;;
esac
