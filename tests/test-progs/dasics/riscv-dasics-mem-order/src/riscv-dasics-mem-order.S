/* SPDX-License-Identifier: BSD-3-Clause */

    .option norelax
    .option nopic
    .option norvc
    .section .text.init
    .globl _start
_start:
    la      t0, cell
    li      t1, 3
    li      t2, 2
    li      t3, 42

    /* Only the older store waits for the zero displacement. */
    .rept 4
    divu    t1, t1, t2
    .endr
    add     t1, t0, t1
order_store:
    sd      t3, 0(t1)
order_load:
    ld      t4, 0(t0)
    bne     t4, t3, fail
pass:
    la      a1, pass_args
    j       exit_test
fail:
    la      a1, fail_args
exit_test:
    li      a0, 0x20
    .balign 16
    slli    zero, zero, 0x1f
    ebreak
    srai    zero, zero, 7
1:
    j       1b

    .section .data
    .balign 8
cell:
    .dword  17

    .section .rodata
    .balign 8
pass_args:
    .dword  0x20026, 0
fail_args:
    .dword  0x20026, 1
