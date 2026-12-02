# SPDX-License-Identifier: BSD-3-Clause
SAVE_CASE ?= squash
ifeq ($(SAVE_CASE),squash)
PROGRAM := riscv-dasics-save-prefix
else ifeq ($(SAVE_CASE),retire)
PROGRAM := riscv-dasics-save-retire
else ifeq ($(SAVE_CASE),load)
PROGRAM := riscv-dasics-save-load
else ifeq ($(SAVE_CASE),load-squash)
PROGRAM := riscv-dasics-save-load-squash
else ifeq ($(SAVE_CASE),first-rmw)
PROGRAM := riscv-dasics-save-first-rmw
else ifeq ($(SAVE_CASE),first-rmw-squash)
PROGRAM := riscv-dasics-save-first-rmw-squash
else
$(error Unknown SAVE_CASE=$(SAVE_CASE))
endif
include ../../riscv-dasics-csr/src/Makefile

COMMON := ../../riscv-dasics-reg-protection/src
CFLAGS := -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib -nostartfiles -static -I$(COMMON)
LDFLAGS := -no-pie -Wl,--build-id=none -Wl,-T,$(COMMON)/link.ld
ifneq ($(filter load load-squash first-rmw first-rmw-squash,$(SAVE_CASE)),)
CFLAGS += $(CPPFLAGS)
LDFLAGS += -Wl,--defsym,prefix_result_address=a_stack_top-8
endif
ifneq ($(filter load-squash first-rmw-squash,$(SAVE_CASE)),)
LDFLAGS += -Wl,--defsym,prefix_wrong_address=a_stack_top-16
endif
ifneq ($(filter load-squash first-rmw first-rmw-squash,$(SAVE_CASE)),)
$(OUT): riscv-dasics-save-load.S
endif
ifeq ($(SAVE_CASE),first-rmw-squash)
$(OUT): riscv-dasics-save-load-squash.S
endif
$(OUT): $(COMMON)/runtime.inc $(COMMON)/context.h $(COMMON)/link.ld

ifeq ($(CPU),v5_full)
override GEM5_CONFIG := $(abspath config.py)
GEM5_TEST_RUNNER := python3 -B "$(abspath check_prefix.py)" --case $(SAVE_CASE) "$(CROSS_COMPILE)nm"
else ifneq ($(filter retire load load-squash first-rmw first-rmw-squash,$(SAVE_CASE)),)
ifneq ($(filter run,$(MAKECMDGOALS)),)
$(error SAVE_CASE=$(SAVE_CASE) requires CPU=v5_full)
endif
endif
