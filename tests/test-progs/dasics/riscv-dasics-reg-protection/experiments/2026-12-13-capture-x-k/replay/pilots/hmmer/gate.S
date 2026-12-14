/* SPDX-License-Identifier: BSD-3-Clause */
#include "context.h"
#include "full_policy.inc"

.globl __dasics_context_size
.equ __dasics_context_size, CTX_SIZE
.option norelax
.option norvc
.text
.balign 8
.globl measured_viterbi,gate_start,gate_call,gate_return,gate_end
.type measured_viterbi,@function
measured_viterbi:
    addi    sp,sp,-16
    sd      ra,8(sp)
gate_start:
    jal     ra,hmmer_gate
gate_end:
    ld      ra,8(sp)
    addi    sp,sp,16
    ret
.size measured_viterbi,.-measured_viterbi

.balign 8
.type hmmer_gate,@function
hmmer_gate:
    csrr    t0,0x8b4
    sd      ra,CTX_RA(t0)
    sd      sp,CTX_SP(t0)
    sd      gp,CTX_GP(t0)
    sd      tp,CTX_TP(t0)
    frcsr   t1
    sd      t1,CTX_FCSR(t0)
    lla     t1,hmmer_input
    csrw    0x890,t1
    lla     t1,hmmer_input_end
    csrw    0x891,t1
    lla     t1,hmmer_result
    csrw    0x892,t1
    lla     t1,hmmer_result_end
    csrw    0x893,t1
    lla     t1,hmmer_stack
    csrw    0x894,t1
    lla     sp,hmmer_stack_end
    csrw    0x895,sp
    li      t1,0xbba
    csrw    0x880,t1
    csrwi   fcsr,0
    .irp r,gp,tp,a5,a6,a7
    li      \r,0
    .endr
    .irp r,ft7,ft8,ft9,ft10,ft11,fa0,fa1,fa2,fa3,fa4,fa5,fa6,fa7
    fmv.d.x \r,zero
    .endr
    mv      ra,t0
    full_enter
    lla     ra,b_P7Viterbi
gate_call:
    .insn i 0x0b,1,ra,ra,0
gate_return:
    csrw    0x880,zero
    csrr    ra,0x8b4
    full_leave
    ld      t0,CTX_FCSR(ra)
    fscsr   t0
    ld      sp,CTX_SP(ra)
    ld      gp,CTX_GP(ra)
    ld      tp,CTX_TP(ra)
    ld      ra,CTX_RA(ra)
    ret
.size hmmer_gate,.-hmmer_gate
.section .note.GNU-stack,"",@progbits
