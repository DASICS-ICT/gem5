/* SPDX-License-Identifier: BSD-3-Clause */
    .equ prefix_slot_sentinel, 0x55
#ifdef BOUNDS_STORE
#define TEST_SCENARIO 2
#define SAVE_SLOT_SENTINEL prefix_slot_sentinel
#endif
#include "runtime.inc"

#ifdef BOUNDS_S1
#define SPILL_REG s1
    .equ prefix_caller_value, 0x402
    .equ prefix_save_address, context_frame + CTX_GPR_SAVE + 8
    .equ prefix_protection, 0x0030300b  /* proreg.g.i s0,s1 */
    .equ prefix_resident_value, 0x401
    .equ prefix_resident_sentinel, 0x66
#else
#define SPILL_REG s0
    .equ prefix_caller_value, 0x401
    .equ prefix_save_address, context_frame + CTX_GPR_SAVE
    .equ prefix_protection, 0x0010300b  /* proreg.g.i s0 */
#endif
    .equ prefix_callee_value, 0x101
    .equ prefix_pressure_value, 0x300
    .equ pressure_writes, 48

    .section .text.trusted,"ax",@progbits
trusted_entry:
    /* B's sole writable word is outside A's mapped save frame. */
    la      a1, output_buffer
prefix_bound_lo:
    csrw    CSR_DASICS_LIB_BOUND_LO0, a1
    addi    t1, a1, 8
prefix_bound_hi:
    csrw    CSR_DASICS_LIB_BOUND_HI0, t1
    li      t1, 0xb
prefix_bound_cfg:
    csrw    CSR_DASICS_LIB_CFG, t1
    la      a4, prefix_save_address
    li      t1, prefix_slot_sentinel
prefix_init_slot:
    sd      t1, 0(a4)
#ifdef BOUNDS_S1
    li      t1, prefix_resident_sentinel
    sd      t1, -8(a4)
    li      s0, prefix_resident_value
#endif
    li      t1, 1
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
    li      SPILL_REG, prefix_caller_value
    .word   prefix_protection
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
#ifdef BOUNDS_STORE
    unimp
#else
    li      t1, prefix_callee_value
prefix_check_callee:
    bne     SPILL_REG, t1, prefix_bad
    li      t1, prefix_pressure_value + pressure_writes - 1
    bne     t2, t1, prefix_bad
prefix_leave:
    .word   0x0000500b              /* leave */
#ifdef BOUNDS_S1
    li      t1, prefix_resident_value
prefix_read_resident:
    bne     s0, t1, prefix_bad
#endif
prefix_first_read:
    sd      SPILL_REG, -8(sp)
    li      t1, prefix_caller_value
prefix_check_result:
    ld      t3, -8(sp)
prefix_verify_result:
    bne     t3, t1, prefix_bad
prefix_check_slot:
    ld      t3, 0(a4)
prefix_verify_slot:
    bne     t3, t1, prefix_bad
#ifdef BOUNDS_S1
    li      t1, prefix_resident_sentinel
prefix_check_resident_slot:
    ld      t3, -8(a4)
prefix_verify_resident_slot:
    bne     t3, t1, prefix_bad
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
#endif

    .section .text.untrusted,"ax",@progbits
    .globl callee_entry
callee_entry:
prefix_callee_write:
    li      SPILL_REG, prefix_callee_value
prefix_allowed_store:
    sd      SPILL_REG, 0(a1)
#ifdef BOUNDS_STORE
fault_probe:
    sd      SPILL_REG, 0(a4)
    unimp
#else
    /* The dependent divides hold retirement behind B's register overwrite. */
    .rept 10
    fdiv.d  ft0, ft0, ft1
    .endr
prefix_pressure_begin:
    .set n, 0
    .rept pressure_writes
    addi    t2, zero, (prefix_pressure_value + n)
    .set n, n + 1
    .endr
prefix_pressure_end:
    ret
#endif
