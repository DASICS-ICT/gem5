/* SPDX-License-Identifier: BSD-3-Clause */
/* clang-format off */
    .macro fpr_replay
    /* Keep the older store address pending while the FMA's recovery loads
     * read their known slots. Only the third slot overlaps the store. */
    csrr    a1, CSR_DASICS_CONTEXT_BASE
    li      t1, 3
    li      t2, 2
    li      t3, prefix_f18_value
    .rept 8
    divu    t1, t1, t2
    .endr
    add     t1, t1, a1
prefix_replay_store:
    sd      t3, CTX_FPR(18)(t1)
    .endm
                                          /* clang-format on */
