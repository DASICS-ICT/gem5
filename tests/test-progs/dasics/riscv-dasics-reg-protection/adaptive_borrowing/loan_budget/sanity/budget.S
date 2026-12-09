/* SPDX-License-Identifier: BSD-3-Clause */
#define PRF_PRESSURE 1
#include "runtime.inc"
    .section .text.trusted,"ax",@progbits
trusted_entry:
    la      tp, prf_hot_word
    csrw    CSR_DASICS_LIB_BOUND_LO0, tp
    li      gp, 4096
    add     gp, gp, tp
    csrw    CSR_DASICS_LIB_BOUND_HI0, gp
    csrwi   CSR_DASICS_LIB_CFG, 10
    li      gp, 0xffffffe0
    csrw    0x8b5, gp
    li      gp, 1
    fcvt.d.l ft0, gp
    fmv.d   ft1, ft0
    li      s11, 3
next_call:
    .word   0x0f00700b              /* G immediate, F disabled. */
    .irp n,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,28,29,30,31
    li      x\n, (0x400 + \n)
    .endr
    .word   0x0000308b              /* Use the same candidate set in each call. */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    .word   0x0000500b
    .irp n,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,28,29,30,31
    li      gp, (0x400 + \n)
    bne     gp, x\n, bad_value
    .endr
    addi    tp, tp, 64
    addi    s11, s11, -1
    bnez    s11, next_call
    li      a0, 0
    j       finish
bad_value:
    li      a0, 41
finish:
    li      a3, COMPLETION_TOKEN
user_done:
    ecall
    unimp

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
    .irp n,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27,28,29,30,31
    li      x\n, (0x100 + \n)
    .endr
    .rept 10
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
    /* The entry/register checks remain identical on each return path. */
    bnez    t3, correct_path
wrong_writes:
    .rept 112
    addi    t2, zero, 1
    .endr
    j       correct_path
correct_path:
    .irp offset,0,1024,1792
    ld      t4, \offset(tp)
    .rept   112
    addi    t2, zero, 3
    .endr
    .endr
    ret

    .section .rodata.prf_pressure,"a",@progbits
    .balign 4096
    .globl prf_hot_word
prf_hot_word:
    .fill 512,8,1
