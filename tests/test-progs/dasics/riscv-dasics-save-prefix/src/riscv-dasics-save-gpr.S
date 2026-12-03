/* SPDX-License-Identifier: BSD-3-Clause */
#if GPR_INDEX < 1 || GPR_INDEX > 31
#error Select an architectural integer register from x1 to x31
#endif
#include "runtime.inc"

#define GPR_NAME_I(n) x##n
#define GPR_NAME(n) GPR_NAME_I(n)
#define TARGET GPR_NAME(GPR_INDEX)

/* Keep all address, value and link operands distinct from the selected GPR. */
#if GPR_INDEX >= 10 && GPR_INDEX <= 15
#define TMP x18
#define PRESSURE x19
#define OUTPUT x20
#define SLOT x21
#define OBSERVED x22
#define LINK x23
    .equ prefix_pressure_reg, 19
    .equ prefix_entry_result_reg, 22
    .equ prefix_link_reg, 23
#else
#define TMP x10
#define PRESSURE x11
#define OUTPUT x12
#define SLOT x13
#define OBSERVED x14
#define LINK x15
    .equ prefix_pressure_reg, 11
    .equ prefix_entry_result_reg, 14
    .equ prefix_link_reg, 15
#endif

    .equ prefix_arch, GPR_INDEX
    .equ prefix_mask_value, 1 << GPR_INDEX
    .equ prefix_save_address, context_frame + CTX_GPR(GPR_INDEX)
    .equ prefix_slot_sentinel, 0x55
    .equ prefix_pressure_value, 0x300
    .equ pressure_writes, 48
    .equ csr_mask, 0x8b5
#if GPR_INDEX == 2
    /* The linker supplies the two real stack tops. */
#define LOAD_VALUE(dst, sym) la dst, sym
#else
    .equ prefix_caller_value, 0x400 + GPR_INDEX
    .equ prefix_callee_value, 0x101
#define LOAD_VALUE(dst, sym) li dst, sym
#endif

    .section .text.trusted,"ax",@progbits
trusted_entry:
    la      OUTPUT, output_buffer
prefix_bound_lo:
    csrw    CSR_DASICS_LIB_BOUND_LO0, OUTPUT
    addi    TMP, OUTPUT, 8
prefix_bound_hi:
    csrw    CSR_DASICS_LIB_BOUND_HI0, TMP
    li      TMP, 0xb
prefix_bound_cfg:
    csrw    CSR_DASICS_LIB_CFG, TMP
    la      SLOT, prefix_save_address
    li      TMP, prefix_slot_sentinel
prefix_init_slot:
    sd      TMP, 0(SLOT)
    li      TMP, 1
    fcvt.d.l ft0, TMP
    fmv.d   ft1, ft0
    la      LINK, callee_entry
    LOAD_VALUE(TMP, prefix_caller_value)
prefix_caller_init:
    mv      TARGET, TMP
    li      TMP, prefix_mask_value
prefix_mask_write:
    csrw    csr_mask, TMP
prefix_protect:
    .word   0x0000308b             /* PROREG.G.C */
    .globl gate_call, return_gate
gate_call:
    /* An explicit link keeps ra available as a test operand. */
    .insn i 0x0b, 1, LINK, LINK, 0  /* DASICSCALL.JR */
return_gate:
    bnez    OBSERVED, prefix_bad
    LOAD_VALUE(TMP, prefix_callee_value)
prefix_check_callee:
    bne     TARGET, TMP, prefix_bad
    li      TMP, prefix_pressure_value + pressure_writes - 1
    bne     PRESSURE, TMP, prefix_bad
prefix_leave:
    .word   0x0000500b             /* LEAVE */
prefix_first_read:
    sd      TARGET, 8(OUTPUT)
    LOAD_VALUE(TMP, prefix_caller_value)
prefix_check_result:
    ld      PRESSURE, 8(OUTPUT)
prefix_verify_result:
    bne     PRESSURE, TMP, prefix_bad
prefix_check_slot:
    ld      PRESSURE, 0(SLOT)
prefix_verify_slot:
    bne     PRESSURE, TMP, prefix_bad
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
prefix_entry_read:
    or      OBSERVED, TARGET, TARGET
    LOAD_VALUE(TMP, prefix_callee_value)
prefix_callee_write:
    mv      TARGET, TMP
prefix_allowed_store:
    sd      TARGET, 0(OUTPUT)
    .rept 10
    fdiv.d  ft0, ft0, ft1
    .endr
prefix_pressure_begin:
    .set n, 0
    .rept pressure_writes
    addi    PRESSURE, zero, (prefix_pressure_value + n)
    .set n, n + 1
    .endr
prefix_pressure_end:
    jr      LINK
