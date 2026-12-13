/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"

#ifndef CHAIN_LENGTH
#error "Set CHAIN_LENGTH to the number of dependent integer adds"
#endif
#ifndef PRESSURE_WRITES
#define PRESSURE_WRITES 22
#endif
#ifndef EARLY_WRITES
#define EARLY_WRITES 0
#endif
#if EARLY_WRITES < 0 || EARLY_WRITES > PRESSURE_WRITES
#error "EARLY_WRITES must fit within PRESSURE_WRITES"
#endif
#ifndef CALLS
#define CALLS 36
#endif

    .equ caller_value, 0x401
    .equ seed_value, 0x61a
    .equ chain_length, CHAIN_LENGTH
    .section .text.trusted,"ax",@progbits
trusted_entry:
    li      s1, CALLS
    li      s2, caller_value
    li      s3, seed_value + CHAIN_LENGTH
    add     s4, s2, s3
    li      t1, 1
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
.Lcall:
    /* Finish the previous iteration before taking the start timestamp. */
    csrr    t0, CSR_DASICS_CONTEXT_BASE
roi_start:
    li      s0, caller_value
protect:
    .word   0x0010300b              /* PROREG.G.I s0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    .word   0x0000500b              /* LEAVE */
    /* The first consumer requires both the restored s0 and the chain end. */
first_use:
    add     t3, s0, t2
    bne     t3, s4, .Lbad
    bne     s0, s2, .Lbad
    bne     t2, s3, .Lbad
    bnez    a0, .Lbad
    ld      t1, CTX_GPR(8)(t0)
    bne     t1, s2, check_empty_slot
.Lnext:
    addi    s1, s1, -1
    bnez    s1, .Lcall
passed:
    li      a0, 0
    j       .Ldone
.Lbad:
    li      a0, 42
.Ldone:
    li      a3, COMPLETION_TOKEN
user_done:
    ecall
    unimp

    /* The first cold call may never borrow s0. Only that call may
       leave the slot zero. The trace must confirm direct recovery. */
check_empty_slot:
    bnez    t1, .Lbad
    li      t1, CALLS
    beq     s1, t1, .Lnext
    j       .Lbad

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
    mv      a0, s0
    li      s0, 0x101
    /* Move a prefix of the writes between two groups of divides.
       Keep the borrower PC and the sequence of t2 values fixed. */
    .rept 5
    fdiv.d  ft0, ft0, ft1
    .endr
early_pressure:
    .set n, 0
    .rept EARLY_WRITES
    addi    t2, zero, (0x300 + n)
    .set n, n + 1
    .endr
second_divides:
    .rept 5
    fdiv.d  ft0, ft0, ft1
    .endr
pressure:
    .rept PRESSURE_WRITES - EARLY_WRITES
    addi    t2, zero, (0x300 + n)
    .set n, n + 1
    .endr
borrower:
    addi    t2, zero, seed_value
chain_start:
    .rept CHAIN_LENGTH
    addi    t2, t2, 1
    .endr
chain_end:
    ret
