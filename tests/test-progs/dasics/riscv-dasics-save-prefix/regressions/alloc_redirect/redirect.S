/* SPDX-License-Identifier: BSD-3-Clause */
#define TEST_TRAP_ENTRY load_trap
#if BRANCH
#define PRF_PRESSURE 1
#endif
#include "runtime.inc"

    .section .text.trusted,"ax",@progbits
trusted_entry:
    li      a6, 0
    li      a5, 0x233
    fmv.d.x ft3, a5
    li      t0, 0x456
    fmv.d.x fs0, t0
    la      a2, output_buffer
    li      a4, 0x123
    sd      a4, 0(a2)
    la      t1, context_frame
    sd      zero, CTX_FPR(8)(t1)
#if LATE
    csrw    CSR_DASICS_LIB_BOUND_LO0, a2
    addi    t0, a2, 8
    csrw    CSR_DASICS_LIB_BOUND_HI0, t0
    li      t0, 0xa
    csrw    CSR_DASICS_LIB_CFG, t0
#elif BRANCH
    la      a2, prf_hot_word
    ld      t0, 0(a2)              /* Warm the translation only. */
    addi    a2, a2, 1024
#elif PAGE
    la      a2, a_stack_top         /* Unmapped guard page. */
#endif
    fence   rw, rw
    .word   0x0010400b              /* PROREG.F.I fs0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
#if ORDER || BRANCH
    li      t0, 1
    li      t1, 7
    .rept 4
    divu    t0, t0, t1
    .endr
#if ORDER
    /* Resolve the store address after the younger load. */
    add     t0, a2, t0
    li      a5, 0x321
    sd      a5, 0(t0)
#else
    beqz    t0, correct_path
#endif
#endif
#if !DENIED && !LATE
owner_load:
    fld     ft3, 0(a2)
consumer:
    fmv.x.d a1, ft3
#if BRANCH
    j       .Lfail
correct_path:
    /* Reuse the only returned floating destination. */
    fmv.d.x ft3, a5
    .rept 12
    divu    t0, t0, t1
    .endr
    /* O3 serializes after this CSR read. Keep the independent FMV behind
     * the divide chain, then verify the response ordering in the trace. */
    frcsr   t0
prefix_readback:
#elif ORDER
    bne     a1, a5, .Lfail
#endif
#endif
    fmv.x.d t1, ft3
#if LATE
    bne     t1, a4, .Lfail
#else
    bne     t1, a5, .Lfail
#endif
    .word   0x0000500b              /* LEAVE */
restore:
    fmv.x.d t1, fs0
    li      t0, 0x456
    bne     t1, t0, .Lfail
#if PAGE || DENIED
    li      t0, 1
    bne     a6, t0, .Lfail
#else
    bnez    a6, .Lfail
#endif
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
#if DENIED || LATE
owner_load:
    fld     ft3, 0(a2)
consumer:
    fmv.x.d a1, ft3
#endif
    ret

    .section .text.machine,"ax",@progbits
load_trap:
#if PAGE || DENIED
    csrr    t0, mepc
    la      t1, owner_load
    bne     t0, t1, machine_trap_handler
    csrr    t1, mcause
#if DENIED
    li      t2, 24
    bne     t1, t2, machine_fail
    csrr    t1, CSR_DASICS_FREASON
    li      t2, 2
#else
    li      t2, 13
#endif
    bne     t1, t2, machine_fail
    csrr    t1, mtval
    bne     t1, a2, machine_fail
    addi    a6, a6, 1
    addi    t0, t0, 4
    csrw    mepc, t0
    mret
#else
    j       machine_trap_handler
#endif
#if BRANCH
    .section .rodata.prf_pressure,"a",@progbits
    .balign 4096
prf_hot_word:
    .dword 0
    .org prf_hot_word + 1024
    .dword 0x777
    .org prf_hot_word + 4096
#endif
