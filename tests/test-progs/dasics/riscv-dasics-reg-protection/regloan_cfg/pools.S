/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"

    .equ fp_value, 0x3ff8000000000000
    .section .text.trusted,"ax",@progbits
trusted_entry:
    li      s11, 4
.Lcall:
    la      s0, output_buffer
    li      t0, fp_value
    fmv.d.x fs0, t0
    li      t0, 0x3ff0000000000000
    fmv.d.x ft10, t0
    fmv.d   ft11, ft10
    fmv.d   ft0, ft10
    li      t0, 0x28
    csrw    fcsr, t0
    .word   (F_POLICY << 24) | (G_POLICY << 20) | 0x700b
    .word   0x0010300b              /* proreg.g.i s0 */
    .word   0x0010400b              /* proreg.f.i fs0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    bnez    a5, .Lbad
    csrr    a1, CSR_DASICS_CONTEXT_BASE
    .word   0x0000500b              /* leave */
    fsd     fs0, 0(s0)
    la      t1, output_buffer
    ld      t2, 0(t1)
    li      t0, fp_value
    bne     t2, t0, .Lbad
    frcsr   t2
    li      t0, 0x28
    bne     t2, t0, .Lbad
    addi    s11, s11, -1
    bnez    s11, .Lcall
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
    fmv.x.d a5, fs0
    or      a5, a5, s0
    li      s0, 0x101
    fmv.d   fs0, ft10
    /* Hold retirement behind older divides while integer writes rename. */
    .rept 10
    fdiv.d  ft0, ft0, ft11
    .endr
    .rept 96
    addi    t2, zero, 1
    .endr
    /* A second chain generates pressure in the floating-point pool. */
    li      t3, 1
    li      t4, 1
    .rept 9
    divu    t3, t3, t4
    .endr
    .rept 72
    fadd.d  ft2, ft10, ft11
    .endr
    ret
