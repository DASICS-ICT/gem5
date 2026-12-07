#!/usr/bin/env bash
# SPDX-License-Identifier: BSD-3-Clause
set -euo pipefail
cd "$(dirname "$0")"
exec python3 capture_call.py "${V5_SPEC_ROOT:?Set V5_SPEC_ROOT to the prepared SPEC cases}/riscv-bzip2" --output capture
