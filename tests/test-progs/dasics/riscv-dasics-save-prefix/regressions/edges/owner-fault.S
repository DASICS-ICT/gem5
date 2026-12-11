/* SPDX-License-Identifier: BSD-3-Clause */
#define TEST_TRAP_ENTRY owner_trap
#include "runtime.inc"

    .section .text.trusted,"ax",@progbits
trusted_entry:
    li      a6, 0
    li      t0, 0x456
    fmv.d.x fs0, t0
    .word   0x0010400b              /* proreg.f.i fs0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    .word   0x0000500b              /* leave */
    fmv.x.d t1, fs0
    li      t0, 0x456
    bne     t1, t0, .Lfail
    li      t2, 1
    bne     a6, t2, .Lfail
    li      a0, 0
    j       .Ldone
.Lfail:
    li      a0, 42
.Ldone:
    li      a3, COMPLETION_TOKEN
user_done:
    ecall
    unimp

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
    fmv.d.x fs0, zero
    .globl owner_fault
owner_fault:
    /* FADD.D ft3,ft0,ft0 with reserved rounding mode 5. */
    .word   0x020051d3
    ret

    .section .text.machine,"ax",@progbits
owner_trap:
    csrr    t0, mepc
    la      t1, owner_fault
    bne     t0, t1, machine_trap_handler
    csrr    t1, mcause
    li      t2, 2
    bne     t1, t2, machine_fail
    addi    a6, a6, 1
    addi    t0, t0, 4
    csrw    mepc, t0
    mret
