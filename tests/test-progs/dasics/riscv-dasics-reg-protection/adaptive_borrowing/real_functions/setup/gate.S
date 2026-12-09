/* SPDX-License-Identifier: BSD-3-Clause */
#include "context.h"
#include "full_policy.inc"
#ifdef DASICS_JOINT_CHECKS
#include "joint_gate.inc"
#endif
.globl __dasics_context_size
.equ __dasics_context_size, CTX_SIZE
.option norelax
.option norvc
.text
.balign 8
.globl h264_gate, gate_call, gate_return, gate_ret
.type h264_gate,@function
h264_gate:
#ifdef DASICS_JOINT_CHECKS
    joint_configure
#endif
    csrr t0,0x8b4
    sd ra,CTX_RA(t0)
    sd sp,CTX_SP(t0)
    sd gp,CTX_GP(t0)
    sd tp,CTX_TP(t0)
    frcsr t1
    sd t1,CTX_FCSR(t0)
    lla t1,h_ro
    csrw 0x890,t1
    lla t1,h_ro_end
    csrw 0x891,t1
    lla t1,h_data
    csrw 0x892,t1
    lla t1,h_data_end
    csrw 0x893,t1
    lla t1,h_stack
    csrw 0x894,t1
    lla sp,h_stack_end
    csrw 0x895,sp
    lla t2,h_ranges
    .irp i,0,1,2,3,4,5
    ld t1,(8*\i)(t2)
    csrw (0x896+\i),t1
    .endr
    li t1,0xaaabba
    csrw 0x880,t1
    csrwi fcsr,0
    .irp r,gp,tp,a2,a3,a4,a5,a6,a7
    li \r,0
    .endr
    .irp r,ft7,ft8,ft9,ft10,ft11,fa0,fa1,fa2,fa3,fa4,fa5,fa6,fa7
    fmv.d.x \r,zero
    .endr
    mv ra,t0
#ifdef DASICS_HELDOUT
    full_enter JOINT_CFG, JOINT_POLICY
#else
    full_enter
#endif
    lla ra,b_SetupFastFullPelSearch
gate_call:
    .insn i 0x0b,1,ra,ra,0
gate_return:
    csrw 0x880,zero
#ifdef DASICS_JOINT_CHECKS
    csrwi 0x8c8,0
#endif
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
    .size h264_gate,.-h264_gate
    .section .note.GNU-stack,"",@progbits

.text
.option norelax
.option norvc
.balign 4
.global measured_setup,setup_start,setup_end
measured_setup:
    addi sp,sp,-16
    sd ra,8(sp)
setup_start:
    jal ra,h264_gate
setup_end:
    ld ra,8(sp)
    addi sp,sp,16
    ret
