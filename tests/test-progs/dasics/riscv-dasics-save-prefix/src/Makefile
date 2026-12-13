# SPDX-License-Identifier: BSD-3-Clause
SAVE_CASE ?= squash
DUAL_LOAD_CASES := dual-load-free0 dual-load-free1 dual-load-same \
    dual-load-squash dual-load-replay dual-load-fault
FPR_COMBINATION_CASES := fpr-fma-free0 fpr-fma-free1 fpr-fma-same \
    fpr-fma-squash fpr-fma-replay fpr-mixed-fsd

ifeq ($(SAVE_CASE),squash)
PROGRAM := riscv-dasics-save-prefix
else ifeq ($(SAVE_CASE),retire)
PROGRAM := riscv-dasics-save-retire
else ifneq ($(filter retain-squash retain-after-write retain-before-capture,$(SAVE_CASE)),)
PROGRAM := riscv-dasics-save-$(SAVE_CASE)
else ifeq ($(SAVE_CASE),load)
PROGRAM := riscv-dasics-save-load
else ifeq ($(SAVE_CASE),sequential-calls)
PROGRAM := riscv-dasics-save-sequential-calls
else ifeq ($(SAVE_CASE),load-squash)
PROGRAM := riscv-dasics-save-load-squash
else ifeq ($(SAVE_CASE),first-rmw)
PROGRAM := riscv-dasics-save-first-rmw
else ifeq ($(SAVE_CASE),first-rmw-squash)
PROGRAM := riscv-dasics-save-first-rmw-squash
else ifeq ($(SAVE_CASE),leave-squash)
PROGRAM := riscv-dasics-save-leave-squash
else ifeq ($(SAVE_CASE),fpr)
PROGRAM := riscv-dasics-save-fpr
FPR_INDEX ?= 8
ifneq ($(origin OUT),command line)
override OUT := ../build/$(PROGRAM)-f$(FPR_INDEX).elf
endif
else ifneq ($(filter gpr gpr-t0,$(SAVE_CASE)),)
PROGRAM := riscv-dasics-save-gpr
GPR_INDEX ?= 5
ifeq ($(SAVE_CASE),gpr-t0)
ifneq ($(GPR_INDEX),5)
$(error Use SAVE_CASE=gpr to select a GPR other than t0)
endif
endif
ifneq ($(origin OUT),command line)
# Each one-bit mask has a distinct ELF, including when invoked from the root.
override OUT := ../build/$(PROGRAM)-x$(GPR_INDEX).elf
endif
else ifneq ($(filter bounds bounds-store bounds-s1 bounds-s1-store,$(SAVE_CASE)),)
PROGRAM := riscv-dasics-save-$(SAVE_CASE)
else ifneq ($(filter $(DUAL_LOAD_CASES),$(SAVE_CASE)),)
PROGRAM := riscv-dasics-save-$(SAVE_CASE)
else ifneq ($(filter $(FPR_COMBINATION_CASES),$(SAVE_CASE)),)
PROGRAM := riscv-dasics-save-$(SAVE_CASE)
else ifeq ($(SAVE_CASE),concurrent)
PROGRAM := riscv-dasics-save-concurrent
else ifneq ($(filter fpr-save-squash fpr-save-forward,$(SAVE_CASE)),)
PROGRAM := riscv-dasics-save-$(SAVE_CASE)
else
$(error Unknown SAVE_CASE=$(SAVE_CASE))
endif
include ../../riscv-dasics-csr/src/Makefile

.PHONY: fpr-borrow-roi
# Share the pressure and consumer instructions with the free0 regression.
fpr-borrow-roi:
	$(MAKE) --no-print-directory all SAVE_CASE=fpr-fma-free0 CPPFLAGS=-DFPR_BORROW_ROI \
	    OUT="$(if $(filter command line,$(origin OUT)),$(OUT),../build/riscv-dasics-fpr-borrow-roi.elf)"

COMMON := ../../riscv-dasics-reg-protection/src
LOAD_VARIANTS := load-squash first-rmw first-rmw-squash leave-squash sequential-calls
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
ifneq ($(filter gpr gpr-t0,$(SAVE_CASE)),)
CFLAGS += -DGPR_INDEX=$(GPR_INDEX)
LDFLAGS += -Wl,--defsym,prefix_result_address=output_buffer+8
ifeq ($(GPR_INDEX),2)
LDFLAGS += -Wl,--defsym,prefix_caller_value=a_stack_top \
    -Wl,--defsym,prefix_callee_value=b_stack_top
endif
endif
ifneq ($(filter $(DUAL_LOAD_CASES),$(SAVE_CASE)),)
CFLAGS += $(CPPFLAGS)
$(OUT): riscv-dasics-save-dual-load.S $(COMMON)/dual-pressure.inc
endif
ifeq ($(SAVE_CASE),concurrent)
CFLAGS += $(CPPFLAGS)
endif
ifneq ($(filter retain-squash retain-after-write retain-before-capture,$(SAVE_CASE)),)
CFLAGS += $(CPPFLAGS)
LDFLAGS += -Wl,--defsym,prefix_before_address=a_stack_top-16 \
    -Wl,--defsym,prefix_after_address=a_stack_top-8
endif
ifneq ($(filter retain-after-write retain-before-capture,$(SAVE_CASE)),)
$(OUT): riscv-dasics-save-retain-squash.S
endif
ifeq ($(SAVE_CASE),fpr)
CFLAGS += -DFPR_INDEX=$(FPR_INDEX)
endif
ifeq ($(SAVE_CASE),fpr-save-forward)
$(OUT): riscv-dasics-save-fpr-save-squash.S
endif
ifneq ($(filter $(FPR_COMBINATION_CASES),$(SAVE_CASE)),)
CFLAGS += $(CPPFLAGS)
$(OUT): riscv-dasics-save-fpr-combination.S
endif
ifeq ($(SAVE_CASE),fpr-fma-replay)
$(OUT): fpr-replay.inc
endif
ifeq ($(SAVE_CASE),fpr-mixed-fsd)
LDFLAGS += -Wl,--defsym,prefix_mixed_address=output_buffer+16
endif
ifeq ($(SAVE_CASE),dual-load-replay)
$(OUT): dual-replay.inc
endif
ifeq ($(SAVE_CASE),dual-load-fault)
$(OUT): dual-fault.inc
endif
$(OUT): $(COMMON)/runtime.inc $(COMMON)/context.h $(COMMON)/link.ld
$(OUT): ../../../../../include/gem5/asm/riscv/dasics_frame.h

ifeq ($(CPU),v5_full)
override GEM5_CONFIG := $(abspath config.py)
GEM5_TEST_RUNNER := python3 -B "$(abspath check_prefix.py)" --case $(SAVE_CASE) "$(CROSS_COMPILE)nm"
ifneq ($(origin MAX_PENDING_BORROWS),undefined)
ifneq ($(words $(MAX_PENDING_BORROWS)),2)
$(error MAX_PENDING_BORROWS requires two limits in GPR FPR order)
endif
GEM5_TEST_RUNNER += --max-pending-borrows "$(word 1,$(MAX_PENDING_BORROWS))" \
    "$(word 2,$(MAX_PENDING_BORROWS))"
endif
else ifneq ($(SAVE_CASE),squash)
ifneq ($(filter run,$(MAKECMDGOALS)),)
$(error SAVE_CASE=$(SAVE_CASE) requires CPU=v5_full)
endif
endif
