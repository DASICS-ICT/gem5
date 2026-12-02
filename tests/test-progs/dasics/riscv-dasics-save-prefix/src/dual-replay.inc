/* SPDX-License-Identifier: BSD-3-Clause */
/* clang-format off */
    .macro dual_replay
    /* The older store writes the original s1 value. Its address waits for
     * a zero displacement, while the two recovery loads have known slots. */
    csrr    a1, CSR_DASICS_CONTEXT_BASE
    li      t1, 3
    li      t2, 2
    li      t3, prefix_caller_s1
    .rept 8
    divu    t1, t1, t2
    .endr
    add     t1, t1, a1
prefix_replay_store:
    sd      t3, (CTX_GPR_SAVE + 8)(t1)
    .endm
                                          /* clang-format on */
