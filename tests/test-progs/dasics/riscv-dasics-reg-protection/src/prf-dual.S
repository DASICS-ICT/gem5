/* SPDX-License-Identifier: BSD-3-Clause */
#define PRF_PRESSURE 1
#include "runtime.inc"

    .equ prefix_s0_slot, context_frame + CTX_GPR_SAVE
    .equ prefix_s1_slot, prefix_s0_slot + 8
    .equ prefix_caller_s0, 0x401
    .equ prefix_caller_s1, 0x402

    .section .text.trusted,"ax",@progbits
trusted_entry:
    li      t1, 1
    fcvt.d.l ft1, t1
    fmv.d   ft0, ft1
    li      s0, prefix_caller_s0
    li      s1, prefix_caller_s1
    la      a4, marginal_hot_word
    li      t5, 4
marginal_warm_call:
    jal     ra, protected_gate
marginal_warm_add:
    add     t0, s0, s1
    li      t1, 0x803
    bne     t0, t1, prefix_bad
    bnez    t6, prefix_bad
    addi    t5, t5, -1
    bnez    t5, marginal_warm_call

    la      a4, marginal_cold_word
marginal_call:
    jal     ra, protected_gate
marginal_add:
    add     t0, s0, s1
    li      t1, 0x803
marginal_check:
    bne     t0, t1, prefix_bad
    bnez    t6, prefix_bad
    li      t1, 0x35f
    bne     t2, t1, prefix_bad
    feq.d   t1, ft3, ft1
    beqz    t1, prefix_bad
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

    .balign 64
protected_gate:
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    sd      ra, CTX_RA(t0)
#if PRF_DUAL_SOFTWARE
    sd      s0, CTX_GPR_SAVE(t0)
    sd      s1, (CTX_GPR_SAVE + 8)(t0)
    li      s0, 0
    li      s1, 0
#else
    .word   0x0030300b              /* proreg.g.i s0,s1 */
#endif
    /* Both gates skip the layout padding and enter B from the same PC. */
    j       gate_call
    .balign 64
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    csrr    t0, CSR_DASICS_CONTEXT_BASE
marginal_cold_load:
    fld     ft3, 0(a4)
#if PRF_DUAL_SOFTWARE
    ld      s0, CTX_GPR_SAVE(t0)
    ld      s1, (CTX_GPR_SAVE + 8)(t0)
#else
    .word   0x0000500b              /* leave */
#endif
    j       .Lresume
    .balign 64
.Lresume:
    ld      ra, CTX_RA(t0)
    ret

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
marginal_entry_check:
    or      t6, s0, s1              /* A checks both B entry values are zero. */
    li      s0, 0x101
    li      s1, 0x102
#include "dual-pressure.inc"
marginal_b_ret:
    ret

    /* Warm and cold demands share one translation but occupy distant lines. */
    .section .rodata.prf_pressure,"a",@progbits
    .balign 4096
prf_hot_word:
marginal_hot_word:
    .double 1.0
    .org prf_hot_word + 2048
marginal_cold_word:
    .double 1.0
    .org prf_hot_word + 4096
