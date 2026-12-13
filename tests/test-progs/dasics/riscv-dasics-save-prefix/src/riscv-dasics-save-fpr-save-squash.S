/* SPDX-License-Identifier: BSD-3-Clause */
#include "runtime.inc"

    .equ prefix_arch, 8
    .equ prefix_pressure_reg, 4
    .equ prefix_save_address, context_frame + CTX_FPR(8)
    .equ prefix_slot_sentinel, 0x55
    .equ prefix_caller_value, 0x8000000000000000
    .equ prefix_callee_value, 0x4008000000000000

    .section .text.trusted,"ax",@progbits
trusted_entry:
    la      a5, prefix_save_address
    li      t0, prefix_slot_sentinel
prefix_init_slot:
    sd      t0, 0(a5)
    li      t0, 0x3ff0000000000000
    fmv.d.x ft2, t0
#ifdef FPR_SAVE_FORWARD
    fmv.d   ft5, ft2
#endif
    li      t2, prefix_callee_value
    li      t0, prefix_caller_value
prefix_caller_init:
    fmv.d.x fs0, t0
prefix_protect:
    .word   0x0010400b              /* PROREG.F.I fs0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
prefix_leave:
    .word   0x0000500b              /* LEAVE */
prefix_first_read:
    fmv.x.d t3, fs0
    li      t0, prefix_caller_value
prefix_verify_result:
    bne     t3, t0, .Lbad
    fence   rw, rw
prefix_check_slot:
    ld      t3, 0(a5)
    li      t0, prefix_caller_value
prefix_verify_slot:
    bne     t3, t0, .Lbad
    bnez    a4, .Lbad
    bne     a3, t2, .Lbad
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
prefix_entry_read:
    fmv.x.d a4, fs0
prefix_callee_write:
    fmv.d.x fs0, t2
    /* Keep the branch unresolved while the fall-through path fills the
     * floating-point register file with independent destinations. */
    li      t3, 7
    li      t4, 7
#ifdef FPR_SAVE_FORWARD
    /* The long integer chain holds retirement beyond the redirect.
     * The independent FP chain lets the borrower write before squash,
     * then the caller can recover from the retained, unsent SQ entry. */
    .rept 14
    divu    t3, t3, t4
    .endr
    .rept 8
    fdiv.d  ft5, ft5, ft2, rne
    .endr
    feq.d   t5, ft5, ft2
prefix_branch:
    bnez    t5, prefix_check_callee
#else
    .rept 10
    divu    t3, t3, t4
    .endr
prefix_branch:
    beqz    t3, prefix_check_callee
#endif
prefix_writes:
prefix_pressure_begin:
    .rept 64
    fadd.d  ft4, ft2, ft2, rne
    .endr
prefix_writes_end:
prefix_pressure_end:
    unimp
prefix_check_callee:
    fmv.x.d a3, fs0
    ret
