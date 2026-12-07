/* SPDX-License-Identifier: BSD-3-Clause */
#include "context.h"
#include "full_policy.inc"
    .globl __dasics_context_size
    .equ __dasics_context_size, CTX_SIZE
    .option norelax
    .option norvc
    .section .text.sort_gate,"ax",@progbits
    .balign 8
    .globl sort_gate,gate_call,gate_return,gate_ret
    .type sort_gate,@function
sort_gate:
    csrr t0,0x8b4
    sd ra,CTX_RA(t0)
    sd sp,CTX_SP(t0)
    sd gp,CTX_GP(t0)
    sd tp,CTX_TP(t0)
    frcsr t1
    sd t1,CTX_FCSR(t0)
    // Two nblock-word arrays. The allocating block has spare words.
    slli t1,a3,2
    addi t1,t1,7
    andi t1,t1,-8
    csrw 0x890,a0
    add t2,t1,a0
    csrw 0x891,t2
    csrw 0x892,a1
    add t2,t1,a1
    csrw 0x893,t2
    // The last boundary sentinel is at bit nblock + 63.
    csrw 0x894,a2
    addi t1,a3,63
    srli t1,t1,5
    addi t1,t1,1
    slli t1,t1,2
    addi t1,t1,7
    andi t1,t1,-8
    add t1,t1,a2
    csrw 0x895,t1
    lla t1,__sort_stack_lo
    csrw 0x896,t1
    lla sp,__sort_stack_hi
    csrw 0x897,sp
    lla t1,__sort_ro_lo
    csrw 0x898,t1
    lla t1,__sort_ro_hi
    csrw 0x899,t1
    li t1,0xabbbb
    csrw 0x880,t1
    csrwi fcsr,0
    mv ra,t0
    li gp,0
    li tp,0
    li a5,0
    li a6,0
    li a7,0
    full_enter
    lla ra,b_fallback_sort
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
    .size sort_gate,.-sort_gate
    .section .dasics.sort.error,"ax",@progbits
    .globl sort_assert_fail, sort_guard_fail, sort_write_fail, sort_print_fail
sort_assert_fail:
sort_guard_fail:
sort_write_fail:
sort_print_fail:
    unimp
    .section .note.GNU-stack,"",@progbits
