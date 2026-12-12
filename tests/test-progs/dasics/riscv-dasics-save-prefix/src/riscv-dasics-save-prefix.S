/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"

    .equ prefix_caller_value, 0x401
    .equ prefix_save_address, context_frame + CTX_GPR(8)
    .section .text.trusted,"ax",@progbits
trusted_entry:
    la      t0, context_frame
    li      t1, 0x55
    sd      t1, CTX_GPR(8)(t0)
    li      s0, prefix_caller_value
    .word   0x0010300b              /* proreg.g.i s0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    /* Test the internal store in trusted U, with the B mapping still live. */
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    li      t1, 1
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
    .rept 10
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
    .globl prefix_branch, prefix_writes, prefix_writes_end
prefix_branch:
    bnez    t3, .Lcheck
    /* Shift the integer shortage to the last slot of a rename group. */
    .rept 3
    fmv.d   ft2, ft1
    .endr
prefix_writes:
    .set n, 0
    .rept 64
    addi    t2, zero, (0x300 + n)
    .set n, n + 1
    .endr
prefix_writes_end:
    j       .Lbad
.Lcheck:
    li      t2, 0x101
    bne     s0, t2, .Lbad           /* Rollback preserved B's value. */
    .word   0x0000500b              /* leave */
    li      t2, prefix_caller_value
    bne     s0, t2, .Lbad
    fence   rw, rw
    ld      t1, CTX_GPR(8)(t0)
    li      t2, prefix_caller_value
    bne     t1, t2, .Lbad
    .globl prefix_pass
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
    li      s0, 0x101
    ret
