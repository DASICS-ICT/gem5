/* SPDX-License-Identifier: BSD-3-Clause */
#include "context.h"
#include "full_policy.inc"
    .globl __dasics_context_size
    .equ __dasics_context_size, CTX_SIZE
    .option norelax
    .option norvc
    .section .text.huff_gate,"ax",@progbits
    .balign 8
    .globl huff_gate, gate_ret, gate_call, gate_return
    .type huff_gate,@function
huff_gate:
    csrr t0, 0x8b4
    sd ra, CTX_RA(t0)
    sd sp, CTX_SP(t0)
    sd gp, CTX_GP(t0)
    sd tp, CTX_TP(t0)
    frcsr t1
    sd t1, CTX_FCSR(t0)
    /* Authorize the aligned output, frequency table, guard and B stack. */
    csrw 0x890, a0
    addi t1, a2, 7
    andi t1, t1, -8
    add t1, a0, t1
    csrw 0x891, t1
    csrw 0x892, a1
    slli t1,a2,2
    addi t1,t1,7
    andi t1,t1,-8
    add t1,a1,t1
    csrw 0x893,t1
    lla t1,__huff_ro_start
    csrw 0x894,t1
    lla t1,__huff_ro_end
    csrw 0x895,t1
    lla t1,__huff_stack_bottom
    csrw 0x896,t1
    lla sp,__huff_stack_top
    csrw 0x897,sp
    li t1,0xbaab
    csrw 0x880,t1
    csrwi fcsr,0
    mv ra,t0
    .irp r,gp,tp,a4,a5,a6,a7
    li \r,0
    .endr
    full_enter
    lla ra,b_huff
gate_call:
    .insn i 0x0b,1,ra,ra,0
gate_return:
    csrw 0x880,zero
    csrr ra,0x8b4
    full_leave
    ld t0,CTX_FCSR(ra)
    fscsr t0
    ld sp,CTX_SP(ra)
    ld gp,CTX_GP(ra)
    ld tp,CTX_TP(ra)
    ld ra,CTX_RA(ra)
gate_ret:
    ret
    .size huff_gate,.-huff_gate
    .section .dasics.huff.failure,"ax",@progbits
    .globl b_huff_fail
    .globl b_huff_stack_fail
b_huff_stack_fail:
b_huff_fail:
    unimp
    .section .note.GNU-stack,"",@progbits
