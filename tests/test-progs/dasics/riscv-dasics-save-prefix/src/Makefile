# SPDX-License-Identifier: BSD-3-Clause
SAVE_CASE ?= squash
ifeq ($(SAVE_CASE),squash)
PROGRAM := riscv-dasics-save-prefix
else ifeq ($(SAVE_CASE),retire)
PROGRAM := riscv-dasics-save-retire
else
$(error Unknown SAVE_CASE=$(SAVE_CASE))
endif
include ../../riscv-dasics-csr/src/Makefile

COMMON := ../../riscv-dasics-reg-protection/src
CFLAGS := -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib -nostartfiles -static -I$(COMMON)
LDFLAGS := -no-pie -Wl,--build-id=none -Wl,-T,$(COMMON)/link.ld
$(OUT): $(COMMON)/runtime.inc $(COMMON)/context.h $(COMMON)/link.ld

ifeq ($(CPU),v5_full)
override GEM5_CONFIG := $(abspath config.py)
GEM5_TEST_RUNNER := python3 -B "$(abspath check_prefix.py)" --case $(SAVE_CASE) "$(CROSS_COMPILE)nm"
else ifeq ($(SAVE_CASE),retire)
ifneq ($(filter run,$(MAKECMDGOALS)),)
$(error SAVE_CASE=retire requires CPU=v5_full)
endif
endif
