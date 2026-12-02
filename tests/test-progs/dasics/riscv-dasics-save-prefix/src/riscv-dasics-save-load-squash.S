/* SPDX-License-Identifier: BSD-3-Clause */
#define SQUASH_FIRST_READ 1

    .macro squash_first_read
    /* CSR reads serialize younger Rename until LEAVE has retired. */
prefix_after_leave:
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    /* Both operands are 1.0. The dependent divides keep the branch pending
     * while the first reader and its source restore execute. */
    .rept 6
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
prefix_branch:
    bnez    t3, prefix_first_read
prefix_wrong_read:
#ifdef SQUASH_FIRST_RMW
    addi    s0, s0, 1
prefix_wrong_store:
#endif
    sd      s0, -16(sp)
    j       prefix_bad
prefix_first_read:
    sd      s0, -8(sp)
    /* The boot-time BSS clear initialized both caller-owned stack words. */
prefix_check_wrong:
    ld      t3, -16(sp)
prefix_verify_wrong:
    bnez    t3, prefix_bad
    .endm

#include "riscv-dasics-save-load.S"
