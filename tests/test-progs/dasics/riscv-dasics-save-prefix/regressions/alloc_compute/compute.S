/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"

    .equ prefix_caller_value, 0x401
    .equ prefix_save_address, context_frame + CTX_GPR(8)

    .section .text.trusted,"ax",@progbits
trusted_entry:
    li      a4, -17
    li      a5, 3
    li      t5, 0x101
    la      t0, context_frame
    li      t1, 0x55
    sd      t1, CTX_GPR(8)(t0)
    li      s0, prefix_caller_value
    .word   0x0010300b              /* PROREG.G.I s0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    /* Match the single-SAVE load probe's pressure window. Sources a4/a5
     * are ready at dispatch. The floating cases wait for the final divide. */
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    li      t1, 1
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
    .rept 10
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
    beqz    t3, prefix_bad
    .rept 3
    fmv.d   ft2, ft1
    .endr
    .rept 20
    addi    t2, zero, 0x300
    .endr
prefix_last_write:
    li      t2, -19
prefix_discard:
    /* The decoder counts an integer destination even for rd = x0. */
    mul     zero, a4, a5
prefix_borrower:
#if defined(TEST_MUL)
    mul     t2, a4, a5
    .equ answer, -51
#elif defined(TEST_MULW)
    mulw    t2, t2, a5
    .equ answer, -57
#elif defined(TEST_DIVW)
    divw    t2, a4, a5
    .equ answer, -5
#elif defined(TEST_REMW)
    remw    t2, a4, a5
    .equ answer, -2
#elif defined(TEST_FCVT)
    fcvt.w.d t2, ft0, rtz
    .equ answer, 1
#elif defined(TEST_FEQ)
    feq.d   t2, ft0, ft1
    .equ answer, 1
#elif defined(TEST_FCLASS)
    fclass.d t2, ft0
    .equ answer, 64
#elif defined(TEST_FMV)
    fmv.x.d t2, ft0
    .equ answer, 0x3ff0000000000000
#else
#error Select a scalar computation
#endif
prefix_consumer:
    /* Use a different destination bank to avoid another integer stall. */
    fmv.d.x ft3, t2
    bne     s0, t5, prefix_bad
prefix_leave:
    .word   0x0000500b              /* LEAVE */
prefix_first_read:
    sd      s0, -8(sp)
    li      t1, prefix_caller_value
    ld      t3, -8(sp)
    bne     t3, t1, prefix_bad
    ld      t3, CTX_GPR(8)(t0)
    bne     t3, t1, prefix_bad
    li      t1, answer
    bne     t2, t1, prefix_bad
    fmv.x.d t4, ft3
    bne     t4, t1, prefix_bad
prefix_pass:
    li      a0, 0
    j       .Ldone
prefix_bad:
    li      a0, 42
.Ldone:
    li      a3, COMPLETION_TOKEN
user_done:
    ecall
    unimp

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
    li      s0, 0x101
    ret
