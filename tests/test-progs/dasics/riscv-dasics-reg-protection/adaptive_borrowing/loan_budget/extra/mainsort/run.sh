#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd -- "$(dirname -- "$0")"
case "${1:-}" in
    prepare|run) exec python3 -B mainsort.py "$1" ;;
    check)
        python3 -B mainsort.py check
        exec python3 -B finalize.py ;;
    *) echo "Usage: run.sh prepare|run|check" >&2; exit 2 ;;
esac
