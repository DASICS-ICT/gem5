/* SPDX-License-Identifier: BSD-3-Clause */
#include "context.h"
#include "full_policy.inc"
.globl __dasics_context_size
.equ __dasics_context_size, CTX_SIZE
.option norelax
.option norvc

.macro context base
#if CHECK_ABI
    lla \base,__dasics_context_base
#else
    csrr \base,0x8b4
    nop
#endif
.endm

.macro configure csr,reg
#if CHECK_ABI
    nop
#else
    csrw \csr,\reg
#endif
.endm

.text
.balign 8
.globl measured_avisc, gate_start, gate_end
.type measured_avisc,@function
measured_avisc:
    addi sp,sp,-16
    sd ra,8(sp)
gate_start:
    jal ra,zeus_gate
gate_end:
    ld ra,8(sp)
    addi sp,sp,16
    ret
.size measured_avisc,.-measured_avisc

.balign 8
.globl zeus_gate, gate_call, gate_return, gate_ret
.type zeus_gate,@function
zeus_gate:
    context t0
    sd ra,CTX_RA(t0)
    sd sp,CTX_SP(t0)
    sd gp,CTX_GP(t0)
    sd tp,CTX_TP(t0)
    frcsr t1
    sd t1,CTX_FCSR(t0)

    /* Preserve the first eight pointer arguments in a0-a7. Put the last
       eight on the private stack at the ABI offsets before abdicating sp. */
    lla t1,z_top
    addi t1,t1,-64
    .irp n,0,1,2,3,4,5,6,7
    ld t2,(16+8*\n)(sp)
    sd t2,(8*\n)(t1)
    .endr
    mv sp,t1

    lla t2,z_ranges
    .irp n,0,1,2,3,4,5,6,7,8,9,10,11,12,13,14,15,16,17,18,19,20,21,22,23,24,25,26,27
    ld t1,(8*\n)(t2)
    configure (0x890+\n), t1
    .endr
    /* Read/write regions are stack, dvdxmn, e, u1-u3 and s1-s3. */
    li t1,0xaaaabbabaaabab
    configure 0x880,t1
    csrwi fcsr,0
    li gp,0
    li tp,0
    .irp reg,ft7,ft8,ft9,ft10,ft11,fa0,fa1,fa2,fa3,fa4,fa5,fa6,fa7
    fmv.d.x \reg,zero
    .endr
    mv ra,t0
#if CHECK_ABI
    .rept 64
    nop
    .endr
#else
    full_enter
#endif
    lla ra,avisc_
gate_call:
#if CHECK_ABI
    jalr ra,ra,0
#else
    .insn i 0x0b,1,ra,ra,0
#endif
gate_return:
    configure 0x880,zero
    context ra
#if CHECK_ABI
    .rept 26
    nop
    .endr
#else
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
.size zeus_gate,.-zeus_gate

.section .rodata
.balign 8
.globl private_got
private_got:
    .quad ROOT_SLOT, GRID_SLOT, FIELD_SLOT
.section .note.GNU-stack,"",@progbits
