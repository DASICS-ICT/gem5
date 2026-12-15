/* SPDX-License-Identifier: BSD-3-Clause */
    .file "vstart.S"
#include "runtime.inc"

    .section .text.trusted,"ax",@progbits
trusted_entry:
    li      s0, 0x401
    li      t1, 1
    li      a6, 1
    li      a7, 8
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
    vsetivli zero, 2, e8, m1, ta, ma
    .word   0x0010300b              /* PROREG.G.I s0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    /* Establish a visible nonzero vstart before the speculative window. */
    csrwi   vstart, 1
probe_before:
    csrr    s2, vstart
    bne     s2, a6, bad
    /* Delay the older branch so the younger operation can execute. */
    .rept 12
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
probe_branch:
#if SQUASH
    bnez    t3, probe_read
#else
    beqz    t3, bad
#endif
    .rept 3
    fmv.d   ft2, ft1
    .endr
    .rept 21
    li      t2, 0x300
    .endr
    nop
probe_target:
#if defined(VSETVL)
    vsetvl  t2, a6, a7
#elif defined(VSETVLI)
    vsetvli t2, a6, e16, m1, tu, mu
#elif defined(VSETIVLI)
    vsetivli t2, 1, e16, m1, tu, mu
#elif defined(CONTROL)
    addi    t2, zero, 1
#else
#error Select a configuration instruction or its scalar control
#endif
#if SQUASH
    j       bad
#endif
probe_read:
    /* No intervening vector instruction may mask an early reset. */
    csrr    s3, vstart
    csrr    s4, vl
    csrr    s5, vtype
    .word   0x0000500b              /* LEAVE */
    li      t1, 0x401
    bne     t1, s0, bad
#if SQUASH || defined(CONTROL)
    li      t1, 2
    bne     s4, t1, bad
    li      t1, 0xc0
    bne     s5, t1, bad
    bne     s3, a6, start_mismatch
#else
    bne     t2, a6, bad
    bne     s4, a6, bad
    bne     s5, a7, bad
    bnez    s3, start_mismatch
#endif
pass:
    li      a0, 0
    j       done
start_mismatch:
    li      a0, 41
    j       done
bad:
    li      a0, 42
done:
    li      a3, COMPLETION_TOKEN
user_done:
    ecall
    unimp

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
    li      s0, 0x101
    ret
