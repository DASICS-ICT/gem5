/* SPDX-License-Identifier: BSD-3-Clause */
    .file "guest.S"
#include "runtime.inc"

#if defined(VFMV) || defined(SQUASH)
#define FLOAT_RESULT 1
    .equ prefix_caller_value, 0x7ff8123456789abc
    .equ prefix_save_address, context_frame + CTX_FPR(8)
    .equ prefix_answer, 0x4008000000000041
#else
    .equ prefix_caller_value, 0x401
    .equ prefix_save_address, context_frame + CTX_GPR(8)
#if defined(VMV)
    .equ prefix_answer, 0x123456789abcdef0
#elif defined(POP)
    .equ prefix_answer, 3
#elif defined(POP_MASK) || defined(FIRST)
    .equ prefix_answer, 2
#elif defined(FIRST_MASK)
    .equ prefix_answer, 3
#elif defined(FIRST_MISS)
    .equ prefix_answer, -1
#else
#error Select a vector-to-scalar operation
#endif
#endif

    .section .text.trusted,"ax",@progbits
trusted_entry:
    /* Keep element zero distinct from the mask and from the old scalar. */
    vsetivli zero, 1, e64, m1, tu, mu
#if FLOAT_RESULT || defined(VMV)
    li      t0, prefix_answer
    vmv.s.x v1, t0
#else
    /* 0x2c selects bits 2,3,5. The mask removes bit 2, or all matches. */
    li      t0, 0x2c
    vmv.s.x v1, t0
#if defined(FIRST_MISS)
    li      t0, 0x41
#else
    li      t0, 0x29
#endif
    vmv.s.x v0, t0
    vsetivli zero, 8, e8, m1, tu, mu
#endif

    li      t0, 0x3ff0000000000000
    fmv.d.x ft0, t0
    fmv.d.x ft1, t0
    li      t5, 0x101
    la      t0, prefix_save_address
    sd      zero, 0(t0)
#if FLOAT_RESULT
    li      t0, prefix_caller_value
    fmv.d.x fs0, t0
    .word   0x0010400b              /* PROREG.F.I fs0 */
#else
    li      s0, prefix_caller_value
    .word   0x0010300b              /* PROREG.G.I s0 */
#endif
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    /* The serialized read separates the pressure window from the call. */
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    .rept 10
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
#if defined(SQUASH)
prefix_branch:
    bnez    t3, prefix_redirect
#else
    beqz    t3, prefix_bad
#endif
#if FLOAT_RESULT
    .rept 5
    fadd.d  ft3, ft1, ft1
    .endr
#else
    .rept 21
    li      t2, 0x300
    .endr
#endif
prefix_borrower:
#if FLOAT_RESULT
    vfmv.f.s ft3, v1
#elif defined(VMV)
    vmv.x.s t2, v1
#elif defined(POP)
    vcpop.m t2, v1
#elif defined(POP_MASK)
    vcpop.m t2, v1, v0.t
#elif defined(FIRST)
    vfirst.m t2, v1
#else
    vfirst.m t2, v1, v0.t
#endif
prefix_consumer:
    /* Use the other bank so the consumer does not need a second loan. */
#if FLOAT_RESULT
    fmv.x.d t2, ft3
#else
    fmv.d.x ft3, t2
#endif
#if defined(SQUASH)
    j       prefix_bad
prefix_redirect:
    /* The wrong-path result must not replace the old scalar. */
    fmv.x.d t1, ft3
    bne     t1, t5, prefix_bad
    bne     t2, t5, prefix_bad
#endif
prefix_leave:
    .word   0x0000500b              /* LEAVE */
prefix_first_read:
#if FLOAT_RESULT
    fmv.x.d t6, fs0
#else
    mv      t6, s0
#endif
    li      t1, prefix_caller_value
    bne     t1, t6, prefix_bad
#if !defined(SQUASH)
    li      t1, prefix_answer
    bne     t1, t2, prefix_bad
    fmv.x.d t4, ft3
    bne     t1, t4, prefix_bad
#endif
    frcsr   t1
    bnez    t1, prefix_bad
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
#if FLOAT_RESULT
    fmv.d.x fs0, t5
#if defined(SQUASH)
    fmv.d.x ft3, t5
    mv      t2, t5
#endif
#else
    mv      s0, t5
#endif
    ret
