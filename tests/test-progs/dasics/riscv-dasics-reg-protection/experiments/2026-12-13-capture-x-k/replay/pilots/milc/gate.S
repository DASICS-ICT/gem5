/* SPDX-License-Identifier: BSD-3-Clause */
#include "context.h"
#include "full_policy.inc"
.globl __dasics_context_size
.equ __dasics_context_size, CTX_SIZE

.option norelax
.option norvc
.text
.balign 8
.globl milc_gate, gate_call, gate_return, gate_ret
.type milc_gate,@function
milc_gate:
    csrr t0,0x8b4
    sd ra,CTX_RA(t0)
    sd sp,CTX_SP(t0)
    sd gp,CTX_GP(t0)
    sd tp,CTX_TP(t0)
    frcsr t1
    sd t1,CTX_FCSR(t0)

    /* Two double constants, the current matrix, two accumulators, stack. */
    lla t1,milc_ro
    csrw 0x890,t1
    lla t1,milc_ro_end
    csrw 0x891,t1
    csrw 0x892,a0
    addi t1,a0,144
    csrw 0x893,t1
    lla t1,milc_state
    csrw 0x894,t1
    lla t1,milc_state_end
    csrw 0x895,t1
    lla t1,milc_stack
    csrw 0x896,t1
    lla sp,milc_stack_end
    csrw 0x897,sp
    li t1,0xbbba
    csrw 0x880,t1
    csrwi fcsr,0
    .irp r,gp,tp,a1,a2,a3,a4,a5,a6,a7
    li \r,0
    .endr
    .irp r,ft7,ft8,ft9,ft10,ft11,fa0,fa1,fa2,fa3,fa4,fa5,fa6,fa7
    fmv.d.x \r,zero
    .endr
    mv ra,t0
    full_enter
    lla ra,reunit_su3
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
.size milc_gate,.-milc_gate
.section .note.GNU-stack,"",@progbits
