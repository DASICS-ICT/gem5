/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"

    .section .text.trusted,"ax",@progbits
trusted_entry:
    la      a5, context_frame
    sd      zero, CTX_FPR(8)(a5)
    li      t0, 0x3ff0000000000000
    fmv.d.x ft2, t0
    fmv.d   ft5, ft2
    fmv.d   fs0, ft2
    li      t0, 0x4000000000000000
    fmv.d.x fs1, t0
    li      t0, 0x4008000000000000
    fmv.d.x fs2, t0
    .word   0x0070400b              /* PROREG.F.I fs0,fs1,fs2 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    .word   0x0000500b              /* LEAVE */
first_fma:
    fmadd.d ft6, fs0, fs1, fs2, rne
    fmv.x.d t1, ft6
    li      t0, 0x4014000000000000
    bne     t0, t1, .Lbad
    fence   rw, rw
    .irp n,8,9,18
    ld      t0, CTX_FPR(\n)(a5)
    fmv.x.d t1, f\n
    bne     t0, t1, .Lbad
    .endr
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
    fmv.d.x fs0, zero
    fmv.d.x fs1, zero
    fmv.d.x fs2, zero
    /* The integer chain delays retirement while the taken branch
       redirects away from three independent floating borrowers. */
    li      t3, 7
    li      t4, 7
    .rept 16
    divu    t3, t3, t4
    .endr
    .rept 8
    fdiv.d  ft5, ft5, ft2, rne
    .endr
    feq.d   t5, ft5, ft2
    bnez    t5, .Lreturn
    .rept 48
    fadd.d  ft4, ft2, ft2, rne
    .endr
    unimp
.Lreturn:
    ret
