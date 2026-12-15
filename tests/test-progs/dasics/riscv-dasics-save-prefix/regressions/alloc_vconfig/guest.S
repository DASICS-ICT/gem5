/* SPDX-License-Identifier: BSD-3-Clause */
    .file "guest.S"
#include "runtime.inc"

    .equ prefix_caller_value, 0x401
    .equ prefix_save_address, context_frame + CTX_GPR(8)

    .section .text.trusted,"ax",@progbits
trusted_entry:
    /* Give the low element and the mask different views under VL and SEW. */
    vsetivli zero, 1, e64, m1, tu, mu
    li      t0, 0x1234
    vmv.s.x v1, t0
    li      t0, 2
    vmv.s.x v2, t0
    vsetivli zero, 2, e8, m1, ta, ma
    li      a6, 1
    li      a7, 8
    /* Prove that decoding either consumer with the old state is observable. */
    vcpop.m t4, v2
    vmv.x.s t6, v1
    li      t0, 0x34
    bne     t4, a6, prefix_bad
    bne     t6, t0, prefix_bad
    fcvt.d.l ft0, a6
    fmv.d   ft1, ft0
    li      s0, prefix_caller_value
    .word   0x0010300b              /* PROREG.G.I s0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    .rept 10
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
    beqz    t3, prefix_bad
    .rept 3
    fmv.d   ft2, ft1
    .endr
    .rept 20
    li      t2, 0x300
    .endr
prefix_last_write:
#if defined(VSETVLI)
    /* The old AVL source is produced by the divide chain. */
    mv      t2, t3
#else
    /* VSETVL needs the old type (8) before overwriting t2 with VL (1). */
    mv      t2, a7
#endif
    nop
prefix_borrower:
#if defined(VSETVL)
    vsetvl  t2, a6, t2
#elif defined(VSETVLI)
    vsetvli t2, t2, e16, m1, tu, mu
#elif defined(VSETIVLI)
    vsetivli t2, 1, e16, m1, tu, mu
#else
#error Select a vector configuration operation
#endif
prefix_count:
    vcpop.m t4, v2
prefix_element:
    vmv.x.s t6, v1
    csrr    s2, vl
    csrr    s3, vtype
prefix_leave:
    .word   0x0000500b              /* LEAVE */
prefix_first_read:
    mv      t5, s0
    li      t1, prefix_caller_value
    bne     t5, t1, prefix_bad
    bne     t2, a6, prefix_bad
    bne     s2, a6, prefix_bad
    bne     s3, a7, prefix_bad
    bnez    t4, prefix_bad
    li      t0, 0x1234
    bne     t6, t0, prefix_bad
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
    li      s0, 0x101
    ret
