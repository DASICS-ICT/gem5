/* SPDX-License-Identifier: BSD-3-Clause */
    .file "guest.S"
#include "runtime.inc"

    .section .text.trusted,"ax",@progbits
trusted_entry:
    li      s0, 0x401
    la      a4, output_buffer
    sd      zero, 0(a4)
#if defined(TEST_GATE)
    la      a5, callee_entry
#else
    la      a5, prefix_leave
#endif
    li      a6, 1
#if VECTOR_ABI
    vsetivli zero, 2, e8, m1, ta, ma
#endif
    .word   0x0010300b              /* PROREG.G.I s0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    /* Drain the callee's s0 write so the saved mapping is lendable. */
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    li      t1, 1
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
    .rept 10
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
    beqz    t3, fail
    .rept 3
    fmv.d   ft2, ft1
    .endr
#if defined(TEST_VSET_FREE)
    /* Keep one GPR available at the same instruction address. */
    nop
    .rept 19
#else
    .rept 20
#endif
    addi    t2, zero, 0x300
    .endr
#if defined(TEST_VECTOR)
    /* Use the only spare vector name while the divide holds retirement. */
    vmv.s.x v1, a6
#endif
prefix_last_write:
    li      t2, -19
    mul     zero, a4, a5
prefix_target:
#if defined(TEST_JAL)
    jal     zero, prefix_leave
    unimp
#elif defined(TEST_JALR)
    jalr    zero, 0(a5)
    unimp
#elif defined(TEST_JR)
    .option push
    .option rvc
    c.jr    a5
    c.ebreak
    .option pop
#elif defined(TEST_VSETVL)
    vsetvl  zero, a6, zero
#elif defined(TEST_VSETVLI)
    vsetvli zero, a6, e16, m1, tu, mu
#elif defined(TEST_VSETIVLI)
    vsetivli zero, 1, e16, m1, tu, mu
#elif defined(TEST_VSET_FREE)
    vsetvli t2, a6, e16, m1, tu, mu
#elif defined(TEST_VECTOR)
    vmv.s.x v2, a6
#elif defined(TEST_CSR)
    csrr    t2, CSR_DASICS_CONTEXT_BASE
#elif defined(TEST_LR)
    lr.d    t2, (a4)
#elif defined(TEST_SC)
    sc.d    t2, a6, (a4)
#elif defined(TEST_AMO)
    amoadd.d t2, a6, (a4)
#elif defined(TEST_GATE)
    .word   0x0007908b              /* DASICSCALL.JR ra, 0(a5) */
#else
#error Select an excluded instruction
#endif
prefix_leave:
    .word   0x0000500b              /* LEAVE */
    li      t1, 0x401
    bne     s0, t1, fail
#if VECTOR_ABI && !defined(TEST_VECTOR)
    /* The new VL and VTYPE must take effect even when rd is zero. */
    csrr    t1, vl
    bne     t1, a6, fail
    csrr    t1, vtype
#if defined(TEST_VSETVL)
    bnez    t1, fail
#else
    li      t0, 8
    bne     t1, t0, fail
#endif
#if defined(TEST_VSET_FREE)
    bne     t2, a6, fail
#else
    li      t1, -19
    bne     t2, t1, fail
#endif
#elif defined(TEST_VECTOR)
    vmv.x.s t2, v2
    bne     t2, a6, fail
#elif defined(TEST_CSR)
    bne     t2, t0, fail
#elif defined(TEST_LR) || defined(TEST_AMO)
    bnez    t2, fail
#elif defined(TEST_SC)
    beqz    t2, fail
#elif defined(TEST_GATE)
    la      t1, prefix_leave
    bne     ra, t1, fail
#else
    li      t1, -19
    bne     t2, t1, fail
#endif
    li      a0, 0
    j       .Ldone
fail:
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
