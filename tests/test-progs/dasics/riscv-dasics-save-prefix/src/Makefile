# SPDX-License-Identifier: BSD-3-Clause
SAVE_CASE ?= squash
DUAL_LOAD_CASES := dual-load-free0 dual-load-free1 dual-load-same \
    dual-load-squash dual-load-replay dual-load-fault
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
else ifeq ($(SAVE_CASE),leave-squash)
PROGRAM := riscv-dasics-save-leave-squash
else ifneq ($(filter bounds bounds-store bounds-s1 bounds-s1-store,$(SAVE_CASE)),)
PROGRAM := riscv-dasics-save-$(SAVE_CASE)
else ifneq ($(filter $(DUAL_LOAD_CASES),$(SAVE_CASE)),)
PROGRAM := riscv-dasics-save-$(SAVE_CASE)
else
$(error Unknown SAVE_CASE=$(SAVE_CASE))
endif
include ../../riscv-dasics-csr/src/Makefile

COMMON := ../../riscv-dasics-reg-protection/src
LOAD_VARIANTS := load-squash first-rmw first-rmw-squash leave-squash
CFLAGS := -march=rv64imafdc_zicsr -mabi=lp64d -nostdlib -nostartfiles -static -I$(COMMON)
LDFLAGS := -no-pie -Wl,--build-id=none -Wl,-T,$(COMMON)/link.ld
ifneq ($(filter load $(LOAD_VARIANTS),$(SAVE_CASE)),)
CFLAGS += $(CPPFLAGS)
LDFLAGS += -Wl,--defsym,prefix_result_address=a_stack_top-8
endif
ifneq ($(filter load-squash first-rmw-squash,$(SAVE_CASE)),)
LDFLAGS += -Wl,--defsym,prefix_wrong_address=a_stack_top-16
endif
ifeq ($(SAVE_CASE),leave-squash)
LDFLAGS += -Wl,--defsym,prefix_recovered_address=a_stack_top-16
endif
ifneq ($(filter $(LOAD_VARIANTS),$(SAVE_CASE)),)
$(OUT): riscv-dasics-save-load.S
endif
ifeq ($(SAVE_CASE),first-rmw-squash)
$(OUT): riscv-dasics-save-load-squash.S
endif
ifneq ($(filter bounds bounds-s1,$(SAVE_CASE)),)
LDFLAGS += -Wl,--defsym,prefix_result_address=a_stack_top-8
endif
ifneq ($(filter bounds-store bounds-s1 bounds-s1-store,$(SAVE_CASE)),)
$(OUT): riscv-dasics-save-bounds.S
endif
ifneq ($(filter $(DUAL_LOAD_CASES),$(SAVE_CASE)),)
CFLAGS += $(CPPFLAGS)
$(OUT): riscv-dasics-save-dual-load.S $(COMMON)/dual-pressure.inc
endif
ifeq ($(SAVE_CASE),dual-load-replay)
$(OUT): dual-replay.inc
endif
ifeq ($(SAVE_CASE),dual-load-fault)
$(OUT): dual-fault.inc
endif
$(OUT): $(COMMON)/runtime.inc $(COMMON)/context.h $(COMMON)/link.ld

ifeq ($(CPU),v5_full)
override GEM5_CONFIG := $(abspath config.py)
GEM5_TEST_RUNNER := python3 -B "$(abspath check_prefix.py)" --case $(SAVE_CASE) "$(CROSS_COMPILE)nm"
else ifneq ($(SAVE_CASE),squash)
ifneq ($(filter run,$(MAKECMDGOALS)),)
$(error SAVE_CASE=$(SAVE_CASE) requires CPU=v5_full)
endif
endif
