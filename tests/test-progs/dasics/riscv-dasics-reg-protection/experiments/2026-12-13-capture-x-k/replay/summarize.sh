#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
label="$1"
shift
python3 -B primary/pair_results.py --output "$label" "$@"
python3 -B statistics_check.py "$label"
