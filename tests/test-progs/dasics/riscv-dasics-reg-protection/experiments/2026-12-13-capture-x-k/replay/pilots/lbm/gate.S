/* SPDX-License-Identifier: BSD-3-Clause */
#include "context.h"
#include "full_policy.inc"

.globl __dasics_context_size
.equ __dasics_context_size, CTX_SIZE
.option norelax
.option norvc
.text
.balign 8
.globl invoke_lbm, start_gate, end_gate
.type invoke_lbm,@function
invoke_lbm:
    addi    sp, sp, -16
    sd      ra, 0(sp)
    jal     ra, start_gate
end_gate:
    ld      ra, 0(sp)
    addi    sp, sp, 16
    ret
    .size invoke_lbm,.-invoke_lbm

.globl gate_call, gate_return, gate_ret
.type start_gate,@function
start_gate:
    csrr    t0, 0x8b4
    sd      ra, CTX_RA(t0)
    sd      sp, CTX_SP(t0)
    sd      gp, CTX_GP(t0)
    sd      tp, CTX_TP(t0)
    frcsr   t1
    sd      t1, CTX_FCSR(t0)
    lla     t1, lbm_ro
    csrw    0x890, t1
    lla     t1, lbm_ro_end
    csrw    0x891, t1
    lla     t1, lbm_source
    csrw    0x892, t1
    lla     t1, lbm_source_end
    csrw    0x893, t1
    lla     t1, lbm_destination
    csrw    0x894, t1
    lla     t1, lbm_destination_end
    csrw    0x895, t1
    lla     t1, lbm_stack
    csrw    0x896, t1
    lla     sp, lbm_stack_end
    csrw    0x897, sp
    /* Constants and source read-only, destination and private stack RW. */
    li      t1, 0xbbaa
    csrw    0x880, t1
    csrwi   fcsr, 0
    .irp r,gp,tp,a2,a3,a4,a5,a6,a7
    li      \r, 0
    .endr
    .irp r,ft7,ft8,ft9,ft10,ft11,fa0,fa1,fa2,fa3,fa4,fa5,fa6,fa7
    fmv.d.x \r,zero
    .endr
    mv      ra, t0
    full_enter
    lla     ra, b_lbm
gate_call:
    .insn i 0x0b,1,ra,ra,0
gate_return:
    csrw    0x880, zero
    csrr    ra, 0x8b4
    full_leave
    ld      t0, CTX_FCSR(ra)
    fscsr   t0
    ld      sp, CTX_SP(ra)
    ld      gp, CTX_GP(ra)
    ld      tp, CTX_TP(ra)
    ld      ra, CTX_RA(ra)
gate_ret:
    ret
    .size start_gate,.-start_gate
    .section .note.GNU-stack,"",@progbits
