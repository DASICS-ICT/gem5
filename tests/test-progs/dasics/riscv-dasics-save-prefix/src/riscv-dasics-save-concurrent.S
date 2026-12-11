/* SPDX-License-Identifier: BSD-3-Clause */
#define TEST_TRAP_ENTRY prefix_trap
#include "runtime.inc"

#ifndef POLICY
#define POLICY 0
#endif
#ifndef BRANCH_AT
#define BRANCH_AT -1
#endif
#ifndef FAULT_AT
#define FAULT_AT -1
#endif
#ifndef WRITES
#define WRITES 64
#endif

    .section .text.trusted,"ax",@progbits
trusted_entry:
    la      a4, prefix_cold_word
    li      a6, 0
    li      t0, 1
    fcvt.d.l ft0, t0
    .irp n,8,9,18,19,20,21,22,23,24,25,26,27
    li      x\n, (0x400 + \n)
    li      t0, (0x500 + \n)
    fmv.d.x f\n, t0
    .endr
    .word   (POLICY << 24) | (POLICY << 20) | 0x700b
    .word   0xfff0300b              /* PROREG.G.I s0-s11 */
    .word   0xfff0400b              /* PROREG.F.I fs0-fs11 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    csrr    a1, CSR_DASICS_CONTEXT_BASE
    /* A cold load holds retirement while independent writes fill both PRFs. */
    ld      a2, 0(a4)
    .set i, 0
prefix_pressure:
    .rept WRITES
    .if i == BRANCH_AT
prefix_branch:
    bnez    a2, prefix_target
    .endif
    addi    t2, zero, (0x200 + i)
    .if i == FAULT_AT
prefix_fault:
    /* FADD.D ft3,ft0,ft0 with reserved rounding mode 5. */
    .word   0x020051d3
    .else
    fadd.d  ft3, ft0, ft0, rne
    .endif
    .set i, i + 1
    .endr
prefix_target:
    .word   0x0000500b              /* LEAVE */
    .irp n,8,9,18,19,20,21,22,23,24,25,26,27
    li      t0, (0x400 + \n)
    bne     x\n, t0, .Lbad
    li      t0, (0x500 + \n)
    fmv.x.d t1, f\n
    bne     t0, t1, .Lbad
    .endr
#if FAULT_AT >= 0
    li      t0, 1
    bne     a6, t0, .Lbad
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

    .section .text.machine,"ax",@progbits
prefix_trap:
#if FAULT_AT >= 0
    csrr    t0, mepc
    la      t1, prefix_fault
    bne     t0, t1, machine_trap_handler
    csrr    t1, mcause
    li      t2, 2
    bne     t1, t2, machine_fail
    addi    a6, a6, 1
    addi    t0, t0, 4
    csrw    mepc, t0
    mret
#else
    j       machine_trap_handler
#endif

    .section .rodata.trusted,"a",@progbits
    .balign 1024
prefix_cold_word:
    .dword 1

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
    .irp n,8,9,18,19,20,21,22,23,24,25,26,27
    li      x\n, (0x100 + \n)
    fmv.d.x f\n, x\n
    .endr
    ret
