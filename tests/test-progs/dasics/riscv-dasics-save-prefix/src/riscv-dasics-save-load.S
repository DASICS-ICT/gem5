/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"

#ifndef PRE_WRITES
#define PRE_WRITES 21
#endif
#ifndef POST_WRITES
#define POST_WRITES 23
#endif

    .equ prefix_caller_value, 0x401
    .equ prefix_callee_value, 0x101
    .equ prefix_save_address, context_frame + CTX_GPR(8)
    .equ prefix_borrower_value, prefix_cold_word
#ifdef FIRST_RMW
    .equ prefix_result_value, prefix_caller_value + 1
#else
    .equ prefix_result_value, prefix_caller_value
#endif

    .section .text.trusted,"ax",@progbits
trusted_entry:
    la      a4, prefix_cold_word
    li      t5, prefix_callee_value
    la      t0, context_frame
    li      t1, 0x55
#ifdef COLD_FRAME
    /* Warm the unrelated load while leaving SAVE's translation cold. */
    fld     ft3, 0(a4)
#else
    sd      t1, CTX_GPR(8)(t0)
#endif
    li      s0, prefix_caller_value
    .word   0x0010300b              /* proreg.g.i s0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    li      t1, 1
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
    /* Keep the integer overwrites in flight until Rename sees the borrower. */
    .rept 10
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
    beqz    t3, prefix_bad
    .rept 3
    fmv.d   ft2, ft1
    .endr
    .set n, 0
    .rept PRE_WRITES
    addi    t2, zero, (0x300 + n)
    .set n, n + 1
    .endr
prefix_borrower:
    addi    t2, a4, 0
    /* The unrelated cold read waits for the borrower's writeback. */
prefix_cold_load:
    fld     ft3, 0(t2)
prefix_check_callee:
    bne     s0, t5, prefix_bad
#ifdef SQUASH_LEAVE
    squash_leave
#endif
prefix_leave:
    .word   0x0000500b              /* leave */

#ifdef SECOND_CALL
    second_call
#endif
#ifdef SQUASH_LEAVE
prefix_first_read:
    sd      s0, -8(sp)
#elif defined(SQUASH_FIRST_READ)
    squash_first_read
#else
    /* Retirements older than the cold load replenish exactly this many
     * registers. These overwrites cannot retire ahead of LEAVE. */
prefix_pressure_begin:
    .set n, 0
    .rept POST_WRITES
    addi    t4, zero, (0x500 + n)
    .set n, n + 1
    .endr
prefix_pressure_end:
prefix_first_read:
#ifdef FIRST_RMW
    addi    s0, s0, 1
prefix_store_result:
    sd      s0, -8(sp)
#else
    sd      s0, -8(sp)
prefix_reuse:
    addi    s0, s0, 1
    li      t1, prefix_caller_value + 1
prefix_verify_reuse:
    bne     s0, t1, prefix_bad
#endif
#endif
prefix_check_borrower:
    bne     t2, a4, prefix_bad
    li      t1, prefix_result_value
prefix_check_result:
    ld      t3, -8(sp)
prefix_verify_result:
    bne     t3, t1, prefix_bad
#ifdef FIRST_RMW
    li      t1, prefix_caller_value
#endif
prefix_check_slot:
    ld      t3, CTX_GPR(8)(t0)
prefix_verify_slot:
    bne     t3, t1, prefix_bad
    feq.d   t3, ft3, ft1
    beqz    t3, prefix_bad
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

    /* The boot-time clear skips trusted text. The demand and instruction
     * stream use distant lines on the same mapped user page. */
    .section .rodata.trusted,"a",@progbits
    .balign 1024
prefix_cold_word:
    .double 1.0

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
prefix_callee_write:
    li      s0, prefix_callee_value
    ret
