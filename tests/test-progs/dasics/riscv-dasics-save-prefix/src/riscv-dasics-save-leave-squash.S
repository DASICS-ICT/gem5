/* SPDX-License-Identifier: BSD-3-Clause */
#define SQUASH_LEAVE 1

    .macro squash_leave
prefix_after_save:
    /* The trusted CSR read drains the older SAVE and its borrower. */
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    /* The dependent divides let the fall-through LEAVE reach Rename before
     * the branch resolves. Both operands still hold 1.0. */
    .rept 6
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
prefix_branch:
    bnez    t3, prefix_callee_read
prefix_wrong_leave:
    .word   0x0000500b              /* leave */
    j       prefix_bad
prefix_callee_read:
    sd      s0, -16(sp)
prefix_check_recovered:
    ld      t3, -16(sp)
prefix_verify_recovered:
    bne     t3, t5, prefix_bad
    /* Complete the observation of B before Rename consumes the slot again. */
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    .endm

#include "riscv-dasics-save-load.S"
