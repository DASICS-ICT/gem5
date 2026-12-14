/* SPDX-License-Identifier: BSD-3-Clause */
#include "context.h"
#include "full_policy.inc"
    .option norelax
    .option norvc
    .globl __dasics_context_size
    .equ __dasics_context_size, CTX_SIZE
    .text
    .balign 8
    .globl mcf_invoke, mcf_end
    .type mcf_invoke,@function
mcf_invoke:
    addi sp,sp,-16
    sd ra,8(sp)
    jal ra,mcf_gate
mcf_end:
    ld ra,8(sp)
    addi sp,sp,16
    ret
    .size mcf_invoke,.-mcf_invoke

    .balign 8
    .globl mcf_gate,gate_call,gate_return
    .type mcf_gate,@function
mcf_gate:
#ifdef PLAIN_REPLAY
    j mcf_plain
#else
    csrr t0,0x8b4
#endif
    sd ra,CTX_RA(t0)
    sd sp,CTX_SP(t0)
    sd gp,CTX_GP(t0)
    sd tp,CTX_TP(t0)
    frcsr t1
    sd t1,CTX_FCSR(t0)
    /* The current arc and node ranges are read-only. The result word,
       basket state and private stack are the only writable ranges. */
    csrw 0x890,a1
    csrw 0x891,a2
    csrw 0x892,a4
    csrw 0x893,a5
    lla t1,__mcf_data_lo
    csrw 0x894,t1
    lla t1,__mcf_data_hi
    csrw 0x895,t1
    lla t1,__mcf_stack_lo
    csrw 0x896,t1
    lla sp,__mcf_stack_hi
    csrw 0x897,sp
    li t1,0xbbaa
    csrw 0x880,t1
    csrwi fcsr,0
    .irp r,gp,tp,a4,a5,a6,a7
    li \r,0
    .endr
    .irp r,ft7,ft8,ft9,ft10,ft11,fa0,fa1,fa2,fa3,fa4,fa5,fa6,fa7
    fmv.d.x \r,zero
    .endr
    mv ra,t0
    full_enter
    lla ra,__real_primal_bea_mpp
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
    ret
    .size mcf_gate,.-mcf_gate

    /* Keep the linked instruction layout identical in the QEMU replay. */
    .balign 8
mcf_plain:
#ifdef PLAIN_REPLAY
    addi sp,sp,-32
    sd ra,24(sp)
    sd gp,16(sp)
    sd tp,8(sp)
    sd s11,0(sp)
    mv s11,sp
    lla sp,__mcf_stack_hi
    li gp,0
    li tp,0
    jal ra,__real_primal_bea_mpp
    mv sp,s11
    ld s11,0(sp)
    ld tp,8(sp)
    ld gp,16(sp)
    ld ra,24(sp)
    addi sp,sp,32
    ret
#else
    .space 72
#endif
    .section .note.GNU-stack,"",@progbits
