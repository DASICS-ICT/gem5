/* SPDX-License-Identifier: BSD-3-Clause */
#if FPR_INDEX < 0 || FPR_INDEX > 31
#error Select an architectural floating-point register from f0 to f31
#endif
#include "runtime.inc"

#define FP_NAME_I(n) f##n
#define FP_NAME(n) FP_NAME_I(n)
#define TARGET FP_NAME(FPR_INDEX)

/* The constants, divide chain and borrower must not alias the target. */
#if FPR_INDEX >= 2 && FPR_INDEX <= 4
#define ONE f29
#define CHAIN f30
#define PRESSURE f31
    .equ prefix_pressure_reg, 31
#else
#define ONE f2
#define CHAIN f3
#define PRESSURE f4
    .equ prefix_pressure_reg, 4
#endif

    .equ prefix_arch, FPR_INDEX
    .equ prefix_mask_value, 1 << (32 + FPR_INDEX)
    .equ prefix_save_address, context_frame + CTX_FPR(FPR_INDEX)
    .equ prefix_slot_sentinel, 0x55
#if FPR_INDEX % 2 == 0
    .equ prefix_caller_value, 0x8000000000000000
#else
    .equ prefix_caller_value, 0x7ff8000000000100 + FPR_INDEX
#endif
    .equ prefix_callee_value, 0x4008000000000000
    .equ prefix_pressure_value, 0x4000000000000000
    .equ prefix_fcsr_value, 0x65

    .section .text.trusted,"ax",@progbits
trusted_entry:
    la      a5, prefix_save_address
    li      t0, prefix_slot_sentinel
    sd      t0, 0(a5)
    li      t0, 0x3ff0000000000000
    fmv.d.x ONE, t0
    fmv.d.x CHAIN, t0
    li      t0, prefix_fcsr_value
prefix_write_fcsr:
    csrw    fcsr, t0
    li      t0, prefix_caller_value
prefix_caller_init:
    fmv.d.x TARGET, t0
    li      t2, prefix_callee_value
    li      t0, prefix_mask_value
prefix_mask_write:
    csrw    0x8b5, t0
prefix_protect:
    .word   0x0000408b              /* proreg.f.c */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    bnez    a4, prefix_bad
prefix_check_callee:
    fmv.x.d t3, TARGET
    bne     t3, t2, prefix_bad
    fmv.x.d t3, PRESSURE
    li      t0, prefix_pressure_value
    bne     t3, t0, prefix_bad
prefix_leave:
    .word   0x0000500b              /* leave */
prefix_first_read:
    fmv.x.d t3, TARGET
    li      t0, prefix_caller_value
prefix_verify_result:
    bne     t3, t0, prefix_bad
prefix_check_slot:
    ld      t3, 0(a5)
prefix_verify_slot:
    bne     t3, t0, prefix_bad
prefix_read_fcsr:
    frcsr   t3
    li      t0, prefix_fcsr_value
prefix_verify_fcsr:
    bne     t3, t0, prefix_bad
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
prefix_entry_read:
    fmv.x.d a4, TARGET
prefix_callee_write:
    fmv.d.x TARGET, t2
    /* All operands of these numerical operations are exact positive 1.0. */
    .rept 10
    fdiv.d  CHAIN, CHAIN, ONE, rne
    .endr
prefix_pressure_begin:
    .rept 64
    fadd.d  PRESSURE, ONE, ONE, rne
    .endr
prefix_pressure_end:
    ret
