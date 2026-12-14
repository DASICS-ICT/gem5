/* SPDX-License-Identifier: BSD-3-Clause */
#include "context.h"
#include "full_policy.inc"
    .globl __dasics_context_size
    .equ __dasics_context_size, CTX_SIZE
    .option norelax
    .option norvc
    .text
    .balign 8
    .globl invoke, gate_start, gate_end
    .type invoke,@function
invoke:
    /* Rebuild the ordinary Fortran ABI of 17 pass-by-reference arguments. */
    addi sp,sp,-80
    sd ra,72(sp)
    mv t0,a0
    .irp n,0,1,2,3,4,5,6,7
        ld a\n,(8*\n)(t0)
    .endr
    .irp n,0,1,2,3,4,5,6,7,8
        ld t1,(64+8*\n)(t0)
        sd t1,(8*\n)(sp)
    .endr
    jal ra,gate_start
gate_end:
    ld ra,72(sp)
    addi sp,sp,80
    ret
    .size invoke,.-invoke

    .balign 8
    .globl gate_call,gate_return,gate_ret
    .type gate_start,@function
gate_start:
#ifdef PLAIN
    lla t0,__dasics_context_base
#else
    csrr t0,0x8b4
#endif
    sd ra,CTX_RA(t0)
    sd sp,CTX_SP(t0)
    sd gp,CTX_GP(t0)
    sd tp,CTX_TP(t0)
    frcsr t1
    sd t1,CTX_FCSR(t0)
#ifndef PLAIN
    lla t1,__gro_ro
    csrw 0x890,t1
    lla t1,__gro_ro_end
    csrw 0x891,t1
    lla t1,__gro_inputs
    csrw 0x892,t1
    lla t1,__gro_inputs_end
    csrw 0x893,t1
    lla t1,__gro_outputs
    csrw 0x894,t1
    lla t1,__gro_outputs_end
    csrw 0x895,t1
    lla t1,__gro_stack
    csrw 0x896,t1
    lla t1,__gro_stack_end
    csrw 0x897,t1
    li t1,0xbbaa
    csrw 0x880,t1
#endif
    lla t1,__gro_stack_end
    addi t1,t1,-80
    .irp n,0,1,2,3,4,5,6,7,8
        ld t2,(8*\n)(sp)
        sd t2,(8*\n)(t1)
    .endr
    mv sp,t1
    csrwi fcsr,0
    mv gp,zero
    mv tp,zero
    .irp r,ft7,ft8,ft9,ft10,ft11,fa0,fa1,fa2,fa3,fa4,fa5,fa6,fa7
        fmv.d.x \r,zero
    .endr
    mv ra,t0
#ifndef PLAIN
    full_enter
#endif
    lla ra,inl1130_
gate_call:
#ifdef PLAIN
    jalr ra,0(ra)
#else
    .insn i 0x0b,1,ra,ra,0
#endif
gate_return:
#ifdef PLAIN
    lla ra,__dasics_context_base
#else
    csrw 0x880,zero
    csrr ra,0x8b4
    full_leave
#endif
    ld t0,CTX_FCSR(ra)
    fscsr t0
    ld sp,CTX_SP(ra)
    ld gp,CTX_GP(ra)
    ld tp,CTX_TP(ra)
    ld ra,CTX_RA(ra)
gate_ret:
    ret
    .size gate_start,.-gate_start
    .section .gro_kernel,"ax",@progbits
    .globl inl1130_
    .type inl1130_,@function
inl1130_:
    .incbin "guest/body.bin"
    .size inl1130_,.-inl1130_
    .section .gro_literals,"a",@progbits
    .incbin "guest/literals.bin"
    .section .note.GNU-stack,"",@progbits
