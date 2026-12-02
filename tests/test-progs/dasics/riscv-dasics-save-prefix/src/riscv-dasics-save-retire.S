/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"

    .equ prefix_caller_value, 0x401
    .equ prefix_save_address, context_frame + CTX_GPR_SAVE
    .equ prefix_borrower_value, 0x61a
    .equ prefix_overwrite_value, 0x721
    .section .text.trusted,"ax",@progbits
trusted_entry:
    la      t0, context_frame
    li      t1, 0x55
    sd      t1, CTX_GPR_SAVE(t0)
    li      s0, prefix_caller_value
    .word   0x0010300b              /* proreg.g.i s0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    li      t1, 1
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
    /* Delay retirement while 21 integer writes consume the FIFO. */
    .rept 10
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
    beqz    t3, .Lbad
    .rept 3
    fmv.d   ft2, ft1
    .endr
    .set n, 0
    .rept 21
    addi    t2, zero, (0x300 + n)
    .set n, n + 1
    .endr
prefix_borrower:
    addi    t2, zero, prefix_borrower_value
prefix_leave:
    .word   0x0000500b              /* leave */
prefix_first_write:
    addi    s0, zero, prefix_overwrite_value
prefix_consumer:
    addi    t4, s0, 1
    li      t1, (prefix_overwrite_value + 1)
    bne     t4, t1, .Lbad
    li      t1, prefix_borrower_value
    bne     t2, t1, .Lbad
prefix_check_slot:
    ld      t1, CTX_GPR_SAVE(t0)
    li      t2, prefix_caller_value
    bne     t1, t2, .Lbad
prefix_pass:
    li      a0, 0
    j       .Ldone
.Lbad:
    li      a0, 42
.Ldone:
    li      a3, COMPLETION_TOKEN
user_done:
    ecall
    unimp

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
prefix_callee_write:
    li      s0, 0x101
    ret
