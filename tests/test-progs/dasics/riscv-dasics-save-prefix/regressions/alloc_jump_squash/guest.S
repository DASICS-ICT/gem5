/* SPDX-License-Identifier: BSD-3-Clause */
    .file "guest.S"
#if DENIED
#define TEST_TRAP_ENTRY jump_trap
#endif
#include "runtime.inc"

    .equ prefix_caller_value, 0x401
    .equ prefix_link_value, 0x221
    .equ prefix_save_address, context_frame + CTX_GPR(8)

    .section .text.trusted,"ax",@progbits
#if DENIED
    /* Use a mapped target on the warm entry line, distinct from ReturnPC. */
prefix_consumer:
    fmv.d.x ft3, t4
    j       .Lbad
#endif
trusted_entry:
    li      a6, 0
    li      t4, prefix_link_value
    li      t5, prefix_link_value
    li      t1, 1
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
    li      s0, prefix_caller_value
    .word   0x0010300b              /* PROREG.G.I s0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
prefix_readback:
    bne     t4, t5, .Lbad
    li      t2, 0x101
    bne     s0, t2, .Lbad
    .word   0x0000500b              /* LEAVE */
    li      t2, prefix_caller_value
prefix_restore:
    bne     s0, t2, .Lbad
#if DENIED
    li      t2, 1
    bne     a6, t2, .Lbad
#endif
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
    li      s0, 0x101
    /* Serialize after B's overwrite, then hold retirement with FP work. */
    frcsr   t0
    .rept 4
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
#if !DENIED
prefix_branch:
    bnez    t3, .Lresume
#if BEFORE
    /* Prevent the younger SAVE from capturing its source before squash. */
    fence   rw, rw
#endif
#endif
    .rept 21
    addi    t2, zero, 0x300
    .endr
prefix_owner:
    jal     t4, prefix_consumer
#if !DENIED
prefix_consumer:
    fmv.d.x ft3, t4
    unimp
#endif
.Lresume:
    ret

#if DENIED
    .section .text.machine,"ax",@progbits
jump_trap:
    csrr    t0, mepc
    la      t1, prefix_owner
    bne     t0, t1, machine_trap_handler
    csrr    t1, mcause
    li      t2, 24
    bne     t1, t2, machine_fail
    csrr    t1, CSR_DASICS_FREASON
    li      t2, 4
    bne     t1, t2, machine_fail
    csrr    t1, mtval
    la      t2, prefix_consumer
    bne     t1, t2, machine_fail
    addi    a6, a6, 1
    addi    t0, t0, 4
    csrw    mepc, t0
    mret
#endif
