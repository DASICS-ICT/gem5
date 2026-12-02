/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"
#ifdef DUAL_REPLAY
#include "dual-replay.inc"
#endif
#ifdef DUAL_FAULT
#include "dual-fault.inc"
#endif

    .equ prefix_caller_s0, 0x401
    .equ prefix_caller_s1, 0x402
    .equ prefix_s0_slot, context_frame + CTX_GPR_SAVE
    .equ prefix_s1_slot, context_frame + CTX_GPR_SAVE + 8
#ifdef DUAL_SAME
    .equ prefix_result_value, 0x802
#else
    .equ prefix_result_value, 0x803
#endif

    .section .text.trusted,"ax",@progbits
trusted_entry:
    la      a4, prefix_cold_word
    la      t0, context_frame
    li      t1, 0x55
    sd      t1, CTX_GPR_SAVE(t0)
    sd      t1, (CTX_GPR_SAVE + 8)(t0)
    li      t1, 1
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
    li      s0, prefix_caller_s0
    li      s1, prefix_caller_s1
    .word   0x0030300b              /* proreg.g.i s0,s1 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    /* Drain B's pressure writes. The cold demand delays LEAVE retirement
     * while younger writes consume the ordinary integer registers. */
    csrr    a1, CSR_DASICS_CONTEXT_BASE
prefix_cold_load:
    fld     ft3, 0(a4)
prefix_leave:
    .word   0x0000500b              /* leave */
prefix_post_begin:
#ifdef POST_WRITES
    .set n, 0
    .rept POST_WRITES
    addi    t4, zero, (0x500 + n)
    .set n, n + 1
    .endr
#endif
prefix_post_end:
#ifdef DUAL_SQUASH
    /* A taken, initially unpredicted branch waits for a dependent FP result. */
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    .rept 8
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
prefix_branch:
    bnez    t3, prefix_dual_read
prefix_wrong_read:
    add     t0, s0, s1
prefix_wrong_store:
    sd      t0, -16(sp)
    j       prefix_bad
#elif defined(DUAL_REPLAY)
    dual_replay
#elif defined(DUAL_FAULT)
prefix_arm_s1_fault:
    ecall
#elif defined(DUAL_SAME)
prefix_overwrite:
    li      s1, 0x123
#endif
prefix_dual_read:
#ifdef DUAL_SAME
    add     t0, s0, s0
#else
    add     t0, s0, s1
#endif
    li      t1, prefix_result_value
prefix_verify_result:
    bne     t0, t1, prefix_bad
#ifdef DUAL_SAME
    li      t1, 0x123
    bne     s1, t1, prefix_bad
#elif defined(DUAL_SQUASH)
    ld      t3, -16(sp)
    bnez    t3, prefix_bad
#endif
    la      t2, context_frame
    li      t1, prefix_caller_s0
    ld      t3, CTX_GPR_SAVE(t2)
    bne     t3, t1, prefix_bad
    li      t1, prefix_caller_s1
    ld      t3, (CTX_GPR_SAVE + 8)(t2)
    bne     t3, t1, prefix_bad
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

    /* Keep the return demand off the boot zeroing and instruction lines. */
    .section .rodata.trusted,"a",@progbits
    .balign 1024
prefix_cold_word:
    .double 1.0

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
    li      s0, 0x101
    li      s1, 0x102
#include "dual-pressure.inc"
    ret
