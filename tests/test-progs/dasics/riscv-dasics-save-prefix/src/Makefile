# SPDX-License-Identifier: BSD-3-Clause
PROGRAM := riscv-dasics-save-prefix
include ../../riscv-dasics-csr/src/Makefile

COMMON := ../../riscv-dasics-reg-protection/src
CFLAGS := -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib -nostartfiles -static -I$(COMMON)
LDFLAGS := -no-pie -Wl,--build-id=none -Wl,-T,$(COMMON)/link.ld
$(OUT): $(COMMON)/runtime.inc $(COMMON)/context.h $(COMMON)/link.ld

ifeq ($(CPU),v5_full)
override GEM5_CONFIG := $(abspath config.py)
GEM5_TEST_RUNNER := python3 -B "$(abspath check_prefix.py)" "$(CROSS_COMPILE)nm"
endif
