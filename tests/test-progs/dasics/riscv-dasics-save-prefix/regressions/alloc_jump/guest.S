/* SPDX-License-Identifier: BSD-3-Clause */
    /* Keep the ELF file symbol independent of GCC's temporary object name. */
    .file   "guest.S"
#include "runtime.inc"

    .equ prefix_caller_value, 0x401
    .equ prefix_save_address, context_frame + CTX_GPR(8)

    .section .text.trusted,"ax",@progbits
trusted_entry:
    la      a5, prefix_consumer
    li      t5, 0x101
    li      s0, prefix_caller_value
    .word   0x0010300b              /* PROREG.G.I s0 */
    .globl gate_call, return_gate
gate_call:
    .word   dasics_call_encoding
return_gate:
    /* Keep the ROB busy while using all ordinary integer registers. */
    csrr    t0, CSR_DASICS_CONTEXT_BASE
    li      t1, 1
    fcvt.d.l ft0, t1
    fmv.d   ft1, ft0
    .rept 10
    fdiv.d  ft0, ft0, ft1
    .endr
    feq.d   t3, ft0, ft1
    beqz    t3, prefix_bad
    .rept 3
    fmv.d   ft2, ft1
    .endr
    .rept 20
    addi    t2, zero, 0x300
    .endr
prefix_last_write:
#if defined(TEST_JALR)
    /* t3 arrives late. JALR must read the old ra and clear bit zero. */
    add     ra, a5, t3
#else
    li      t2, -19
#endif
    nop
prefix_borrower:
#if defined(TEST_JAL)
#define LINK t2
    jal     t2, prefix_consumer
#elif defined(TEST_JALR)
#define LINK ra
    jalr    ra, 0(ra)
#elif defined(TEST_CJALR)
#define LINK ra
    .option push
    .option rvc
    c.jalr  a5
    .option pop
#else
#error Select a jump
#endif
prefix_link:
    /* A fall-through instruction must never retire. */
    fmv.d.x ft4, LINK
    j       prefix_bad
prefix_consumer:
    fmv.d.x ft3, LINK
    bne     s0, t5, prefix_bad
prefix_leave:
    .word   0x0000500b              /* LEAVE */
prefix_first_read:
    sd      s0, -8(sp)
    li      t1, prefix_caller_value
    ld      t3, -8(sp)
    bne     t3, t1, prefix_bad
    la      t1, prefix_link
    bne     LINK, t1, prefix_bad
    fmv.x.d t4, ft3
    bne     t4, t1, prefix_bad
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
    li      s0, 0x101
    ret
