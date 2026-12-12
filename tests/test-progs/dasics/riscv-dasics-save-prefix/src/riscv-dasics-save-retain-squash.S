/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"

#ifndef RETAIN_DELAY
#if !defined(AFTER_WRITE) && !defined(BEFORE_CAPTURE)
#define RETAIN_DELAY 2
#else
#define RETAIN_DELAY 1
#endif
#endif
    .equ prefix_delay, RETAIN_DELAY
    .equ prefix_arch, 8
    .equ prefix_pressure_reg, 7
    .equ prefix_caller_value, 0x401
    .equ prefix_callee_value, 0x101
    .equ prefix_save_address, context_frame + CTX_GPR(8)
    .equ prefix_slot_sentinel, 0
    .equ prefix_before_address, a_stack_top - 16
    .equ prefix_after_address, a_stack_top - 8
    .equ prefix_before_sentinel, 0x51
    .equ prefix_after_sentinel, 0x52
    .equ prefix_wrong_value, 0x777

    .section .text.trusted,"ax",@progbits
trusted_entry:
    /* Fetch the recovery instructions before the timed branch redirect. */
#if !defined(AFTER_WRITE) && !defined(BEFORE_CAPTURE)
    j       .Lwarm_pressure
#else
    j       .Lwarm_recovery
#endif
.Linitialize:
    /* Warm only the ordinary stores' page. The frame's U translation stays
     * cold; its zero sentinel comes from the machine-mode BSS clear. */
    la      a5, prefix_before_address
    li      t1, prefix_before_sentinel
prefix_init_before:
    sd      t1, 0(a5)
    li      t1, prefix_after_sentinel
prefix_init_after:
    sd      t1, 8(a5)
    li      a6, prefix_wrong_value
    li      t1, 1
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
prefix_caller_init:
    li      s0, prefix_caller_value
prefix_protect:
    .word   0x0010300b              /* PROREG.G.I s0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    /* Serialization commits B's overwrite and A's protected generation. */
    csrr    t0, CSR_DASICS_CONTEXT_BASE
#if !defined(AFTER_WRITE) && !defined(BEFORE_CAPTURE)
    /* This independent chain holds the ROB head and the borrower's operand
     * while the branch resolves. The recovery LOAD can still execute. */
    fmv.d   ft3, ft1
    .rept 16
    fmul.d  ft3, ft3, ft1
    .endr
    fcvt.l.d t4, ft3, rtz
#endif
    .rept RETAIN_DELAY
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
prefix_branch:
    bnez    t3, prefix_check_callee
prefix_wrong_before:
    sd      a6, 0(a5)
#ifdef BEFORE_CAPTURE
    /* The wrong-path fence blocks issue of the younger allocated SAVE. */
    fence   rw, rw
#endif
prefix_writes:
    .set n, 0
#if !defined(AFTER_WRITE) && !defined(BEFORE_CAPTURE)
    .rept 12
    addi    t2, zero, (0x300 + n)
    .set n, n + 1
    .endr
    j       .Lcontinue
.Lwarm_pressure:
    j       .Lwarm_recovery
.Lcontinue:
    .rept 8
#else
    .rept 21
#endif
    addi    t2, zero, (0x300 + n)
    .set n, n + 1
    .endr
prefix_expected_borrower:
#if !defined(AFTER_WRITE) && !defined(BEFORE_CAPTURE)
    addi    t2, t4, 0x314
#else
    addi    t2, zero, (0x300 + n)
#endif
    .set n, n + 1
    /* A destination-free store can enter behind the blocked borrower. */
prefix_wrong_after:
    sd      a6, 8(a5)
    .rept 26
    addi    t2, zero, (0x300 + n)
    .set n, n + 1
    .endr
prefix_writes_end:
    j       .Lbad
    .balign 64
.Lwarm_recovery:
    j       .Linitialize
prefix_check_callee:
    li      t2, prefix_callee_value
prefix_verify_callee:
    bne     s0, t2, .Lbad
prefix_leave:
    .word   0x0000500b              /* LEAVE */
    li      t2, prefix_caller_value
prefix_first_read:
    bne     s0, t2, .Lbad
    /* Order the retained internal write before the guest's slot read. */
    fence   rw, rw
prefix_check_slot:
    ld      t1, CTX_GPR(8)(t0)
#ifdef BEFORE_CAPTURE
    li      t2, prefix_slot_sentinel
#else
    li      t2, prefix_caller_value
#endif
prefix_verify_slot:
    bne     t1, t2, .Lbad
prefix_check_before:
    ld      t1, 0(a5)
    li      t2, prefix_before_sentinel
prefix_verify_before:
    bne     t1, t2, .Lbad
prefix_check_after:
    ld      t1, 8(a5)
    li      t2, prefix_after_sentinel
prefix_verify_after:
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
    li      s0, prefix_callee_value
    ret
