/* SPDX-License-Identifier: BSD-3-Clause */
#if COLD
#define PRF_PRESSURE 1
#endif
#include "runtime.inc"

#if FLOAT_DEST
    .equ prefix_caller_value, 0x7ff8123456789abc
    .equ prefix_save_address, context_frame + CTX_FPR(8)
#else
    .equ prefix_caller_value, 0x408
    .equ prefix_save_address, context_frame + CTX_GPR(8)
#endif
    .equ initial_bits, 0x4008000000000041
#if PARTIAL
    .equ prefix_result, 0x400800000000061a
#elif STORESET
    .equ prefix_result, 0x61a
#else
    .equ prefix_result, initial_bits
#endif

    .section .text.trusted,"ax",@progbits
trusted_entry:
    /* Only the result buffer is writable by B. */
    la      s4, output_buffer
    csrw    CSR_DASICS_LIB_BOUND_LO0, s4
    addi    t0, s4, 24
    csrw    CSR_DASICS_LIB_BOUND_HI0, t0
#if COLD
    la      a2, prf_hot_word
    csrw    CSR_DASICS_LIB_BOUND_LO1, a2
    addi    t0, a2, 8
    csrw    CSR_DASICS_LIB_BOUND_HI1, t0
    li      t0, 0xab
#else
    mv      a2, s4
    li      t0, initial_bits
    sd      t0, 0(a2)
    li      t0, 0xb
#endif
    csrw    CSR_DASICS_LIB_CFG, t0
    la      s5, prefix_save_address
#if !STORESET
    li      t0, 0x55
    sd      t0, 0(s5)
#endif
    li      t1, 0x61a
    li      t0, 0x3ff0000000000000
    fmv.d.x ft0, t0
    fmv.d.x ft1, t0
#if FLOAT_DEST
    li      t0, prefix_caller_value
    fmv.d.x fs0, t0
    li      t0, 1 << 40
    csrw    0x8b5, t0
    .word   0x0000408b              /* PROREG.F.C */
#else
    li      s0, prefix_caller_value
    .word   0x0010300b              /* PROREG.G.I s0 */
#endif
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    bnez    a4, .Lbad
    li      t0, prefix_result
#if FLOAT_DEST
    fmv.x.d t2, ft4
    bne     t2, t0, .Lbad
#else
    bne     a2, t0, .Lbad
#endif
    fence   rw, rw
    ld      t2, 8(s4)
    bne     t2, t0, .Lbad
prefix_leave:
    .word   0x0000500b              /* LEAVE */
prefix_first_read:
#if FLOAT_DEST
    fmv.x.d t2, fs0
#else
    mv      t2, s0
#endif
    li      t0, prefix_caller_value
    bne     t2, t0, .Lbad
    ld      t2, 0(s5)
    bne     t2, t0, .Lbad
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
#if STORESET
    /* Train the measured load PC before displacing the protected mapping.
     * The late store address forces the ordinary load to be refetched. */
    li      t3, 1
    .rept 10
    divu    t3, t3, t1
    .endr
    add     t3, s4, t3
prefix_training_store:
    sd      t1, 0(t3)
    j       prefix_borrower
.Lmeasure:
#endif
#if FLOAT_DEST
    fmv.x.d a4, fs0
    fmv.d.x fs0, t1
#else
    or      a4, s0, s0
    li      a0, 0x101
    mv      s0, a0
    sd      s0, 16(s4)
#endif
    /* Hold retirement while the remaining destinations drain the FIFO. */
    .rept 10
    fdiv.d  ft0, ft0, ft1, rne
    .endr
#if PARTIAL
    /* Only the low four bytes of the upcoming eight-byte read overlap. */
prefix_store:
    sw      t1, 0(s4)
#endif
#if FLOAT_DEST
    .rept 5
    fadd.d  ft4, ft1, ft1, rne
    .endr
#else
#if DELAY
    .rept 19
#else
    .rept 22
#endif
    addi    a1, zero, 0x303
    .endr
#endif
#if DELAY
    /* Extract the zero sign bit. SAVE can capture before the base is ready. */
    fmv.x.d t2, ft0
    srli    t2, t2, 63
    add     a2, a2, t2
#endif
#if BARRIER
    /* Both SAVE and its owner must wait for the older fence. */
prefix_barrier:
    fence   rw, rw
#endif
prefix_borrower:
#if FLOAT_DEST
    fld     ft4, 0(a2)
#else
    ld      a2, 0(a2)
#endif
#if STORESET
    bnez    t3, .Ltrained
#endif
prefix_consumer:
#if FLOAT_DEST
    fsd     ft4, 8(s4)
#else
    sd      a2, 8(s4)
#endif
    ret

#if STORESET
.Ltrained:
    /* Drain the training iteration. Leave the frame translation cold so
     * SAVE captures before it wakes the load through the store set. */
    li      t3, 0
    mv      a2, s4
    frcsr   t0
    j       .Lmeasure
#endif

#if COLD
    /* The shared runtime maps this page read-only without warming the DTLB. */
    .section .rodata.prf_pressure,"a",@progbits
    .balign 4096
prf_hot_word:
    .dword  initial_bits
    .org    prf_hot_word + 4096
#endif
