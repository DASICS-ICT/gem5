/* SPDX-License-Identifier: BSD-3-Clause */
#define SECOND_CALL 1
#define POST_WRITES 0

    .equ prefix_second_value, 0x202
    .macro second_call
    /* A protects the unconsumed slot again before its first read of s0. */
prefix_second_protect:
    .word   0x0010300b              /* PROREG.G.I s0 */
    la      t1, prefix_second_entry
prefix_second_call:
    .insn   i 0x0b, 1, ra, t1, 0   /* DASICSCALL.JR */
prefix_check_entry:
    bnez    t4, prefix_bad
    li      t1, prefix_second_value
prefix_check_second:
    bne     s0, t1, prefix_bad
prefix_second_leave:
    .word   0x0000500b              /* LEAVE */
    .endm

#include "riscv-dasics-save-load.S"

    .section .text.untrusted,"ax",@progbits
prefix_second_entry:
    or      t4, s0, s0
prefix_second_write:
    li      s0, prefix_second_value
    ret
