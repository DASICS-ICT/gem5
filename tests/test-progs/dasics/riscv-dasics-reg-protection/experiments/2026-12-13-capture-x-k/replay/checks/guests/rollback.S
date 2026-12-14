/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"

    .section .text.trusted,"ax",@progbits
trusted_entry:
    li t1, 2
    sd t1,-8(sp)
budget_round:
    la t0, context_frame
    li t1, 0x55
    .irp n,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27
        sd t1,CTX_GPR(\n)(t0)
        li x\n,0x401
    .endr
    li t1,1
    fcvt.d.l ft0,t1
    fmv.d ft1,ft0
    li t1,0x0fffff00
    csrw 0x8b5,t1
    .word 0x0f00700b
budget_proreg:
    .word 0x0000308b
    .globl gate_call, return_gate
gate_call:
    .word dasics_call_encoding
return_gate:
    csrr t0,CSR_DASICS_CONTEXT_BASE
    .rept 5
        fdiv.d ft0,ft0,ft1
    .endr
    feq.d t3,ft0,ft1
budget_squashing_branch:
    bnez t3,budget_right
budget_wrong_writes:
    fence rw,rw
    .rept 112
        addi t2,zero,0x312
    .endr
    j budget_bad
budget_right:
    ld t1,CTX_GPR(8)(t0)
    li t2,0x55
    bne t1,t2,budget_bad

    .macro pressure
        .rept 5
            fdiv.d ft0,ft0,ft1
        .endr
        .rept 112
            addi t2,zero,0x321
        .endr
    .endm
    /* Independent windows allow an earlier legal borrower to retire. */
    pressure
    pressure
    csrr t0,CSR_DASICS_CONTEXT_BASE
    .rept 5
        fdiv.d ft0,ft0,ft1
    .endr
    feq.d t3,ft0,ft1
budget_leave_branch:
    bnez t3,budget_leave_recovered
budget_wrong_leave:
    .word 0x0000500b
    j budget_bad
budget_leave_recovered:
    li t3,0x101
    bne s0,t3,budget_bad
    csrr t0,CSR_DASICS_CONTEXT_BASE
    pressure
budget_leave:
    .word 0x0000500b
    li t1,0x401
    .irp n,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27
        bne x\n,t1,budget_bad
    .endr
    ld t1,-8(sp)
    addi t1,t1,-1
    sd t1,-8(sp)
    bnez t1,budget_round
budget_pass:
    li a0,0
    j .Ldone
budget_bad:
    li a0,42
.Ldone:
    li a3,COMPLETION_TOKEN
user_done:
    ecall
    unimp
    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
    .irp n,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27
        li x\n,0x101
    .endr
    ret
