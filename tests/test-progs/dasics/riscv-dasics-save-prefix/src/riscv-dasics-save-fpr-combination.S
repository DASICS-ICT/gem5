/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"
#ifdef FPR_REPLAY
#include "fpr-replay.inc"
#endif

    .equ prefix_f8_value,  0x3ff8000000000000   /* 1.5 */
    .equ prefix_f9_value,  0x4000000000000000   /* 2 */
    .equ prefix_f18_value, 0x3fe0000000000000   /* 0.5 */
    .equ prefix_f8_slot,  context_frame + CTX_FPR(8)
    .equ prefix_f9_slot,  context_frame + CTX_FPR(9)
    .equ prefix_f18_slot, context_frame + CTX_FPR(18)
    .equ prefix_x8_slot,  context_frame + CTX_GPR(8)
    .equ prefix_fcsr_value, 0x28                /* RTZ with accrued DZ */
#ifdef FPR_SAME
    .equ prefix_result_value, 0x4012000000000000 /* 1.5 * 2 + 1.5 */
#elif defined(FPR_MIXED)
    .equ prefix_result_value, prefix_f8_value
#else
    .equ prefix_result_value, 0x400c000000000000 /* 1.5 * 2 + 0.5 */
#endif

    .section .text.trusted,"ax",@progbits
trusted_entry:
    li      t0, prefix_f8_value
    fmv.d.x fs0, t0
    li      t0, 0x3ff0000000000000
    fmv.d.x ft10, t0
    fmv.d   ft11, ft10
    fmv.d   ft0, ft10
    la      a4, prefix_cold_word
    li      t0, prefix_fcsr_value
    csrw    fcsr, t0
#ifdef FPR_MIXED
    la      s0, prefix_mixed_address
    .word   0x0010300b              /* proreg.g.i s0 */
    .word   0x0010400b              /* proreg.f.i fs0 */
#else
    li      t0, prefix_f9_value
    fmv.d.x fs1, t0
    li      t0, prefix_f18_value
prefix_roi_start:
    fmv.d.x fs2, t0
prefix_roi_protect:
    .word   0x0070400b              /* proreg.f.i fs0,fs1,fs2 */
#endif
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    bnez    a5, prefix_bad
    /* A serial boundary drains B. The cold word delays retirement while
     * independent floating writes can consume A's ordinary free entries. */
    csrr    a1, CSR_DASICS_CONTEXT_BASE
prefix_cold_load:
    ld      a2, 0(a4)
prefix_leave:
    .word   0x0000500b              /* leave */
prefix_post_begin:
#ifdef POST_WRITES
    .rept POST_WRITES
    fadd.d  ft2, ft10, ft11
    .endr
#endif
prefix_post_end:
#ifdef FPR_SQUASH
    csrr    t1, CSR_DASICS_CONTEXT_BASE
    li      a2, 7
    li      a3, 7
    .rept 8
    divu    a2, a2, a3
    .endr
prefix_branch:
    beqz    a2, prefix_consumer
prefix_wrong_read:
    fmadd.d ft3, fs0, fs1, fs2
prefix_wrong_store:
    fsd     ft3, -16(sp)
    j       prefix_bad
#elif defined(FPR_REPLAY)
    fpr_replay
#elif defined(FPR_SAME)
prefix_overwrite:
    fmv.d.x fs2, zero
#endif
prefix_consumer:
#ifdef FPR_MIXED
    fsd     fs0, 0(s0)
    la      t1, prefix_mixed_address
    ld      t2, 0(t1)
#elif defined(FPR_SAME)
    fmadd.d ft3, fs0, fs1, fs0
    fmv.x.d t2, ft3
#else
    fmadd.d ft3, fs0, fs1, fs2
    fmv.x.d t2, ft3
#endif
    li      t1, prefix_result_value
prefix_verify_result:
    bne     t2, t1, prefix_bad
#ifdef FPR_SQUASH
    ld      t2, -16(sp)
    bnez    t2, prefix_bad
#elif defined(FPR_SAME)
    fmv.x.d t2, fs2
    bnez    t2, prefix_bad
#endif
    frcsr   t2
    li      t1, prefix_fcsr_value
prefix_verify_fcsr:
    bne     t2, t1, prefix_bad
#ifdef FPR_SAME
    /* A real invalid FMA must accrue NV alongside the original flags. */
    li      t1, 0x7ff0000000000000
    fmv.d.x ft4, t1
    fmv.d.x ft5, zero
prefix_invalid_fma:
    fmadd.d ft4, ft4, ft5, ft10
    frcsr   t2
    li      t1, (prefix_fcsr_value | 0x10)
    bne     t2, t1, prefix_bad
#endif
#ifdef FPR_BORROW_ROI
    /* A validates the architectural values with either borrowing policy. */
    .irp n,8,9,18
prefix_roi_read_f\n:
    fmv.x.d t1, f\n
    li      t0, prefix_f\n\()_value
prefix_roi_check_f\n:
    bne     t1, t0, prefix_bad
    .endr
#else
    csrr    t2, CSR_DASICS_CONTEXT_BASE
    ld      t1, CTX_FPR(8)(t2)
    li      t0, prefix_f8_value
    bne     t1, t0, prefix_bad
#ifdef FPR_MIXED
    ld      t1, CTX_GPR(8)(t2)
    la      t0, prefix_mixed_address
    bne     t1, t0, prefix_bad
#else
    ld      t1, CTX_FPR(9)(t2)
    li      t0, prefix_f9_value
    bne     t1, t0, prefix_bad
    ld      t1, CTX_FPR(18)(t2)
    li      t0, prefix_f18_value
    bne     t1, t0, prefix_bad
#endif
#endif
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

    .section .rodata.trusted,"a",@progbits
    .balign 1024
prefix_cold_word:
    .dword  1

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
prefix_entry_f8:
    fmv.x.d a5, fs0
#ifdef FPR_MIXED
    or      a5, a5, s0
    li      s0, 0x101
#else
    fmv.x.d t3, fs1
    or      a5, a5, t3
    fmv.x.d t3, fs2
    or      a5, a5, t3
    fmv.d   fs1, ft10
    fmv.d   fs2, ft10
#endif
    fmv.d   fs0, ft10
prefix_pressure_begin:
#ifdef FPR_MIXED
    .rept 10
    fdiv.d  ft0, ft0, ft11
    .endr
    .rept 96
    addi    t2, zero, 1
    .endr
#endif
    /* In-order retirement waits on the older divides. Independent FP
     * destinations drive real FP allocations behind each chain. */
    li      t3, 1
    li      t4, 1
#ifdef FPR_MIXED
    .rept 1
#else
    .rept 3
#endif
        .rept 9
        divu    t3, t3, t4
        .endr
        .rept 72
        fadd.d  ft2, ft10, ft11
        .endr
    .endr
prefix_pressure_end:
prefix_b_ret:
    ret
