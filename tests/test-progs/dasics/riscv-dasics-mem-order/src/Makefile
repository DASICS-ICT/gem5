# SPDX-License-Identifier: BSD-3-Clause

PROGRAM := riscv-dasics-mem-order
include ../../riscv-dasics-csr/src/Makefile

ifeq ($(CPU),v5_full)
GEM5_TEST_RUNNER := python3 "$(abspath check_replay.py)" "$(CROSS_COMPILE)nm"
endif
