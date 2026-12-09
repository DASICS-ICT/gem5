/* SPDX-License-Identifier: BSD-3-Clause */
#if BOOT_PRIV != 0 && BOOT_PRIV != 1
#error "Expected a U or S boot"
#endif
    .option norvc
    .option norelax
    .option nopic
    .equ MAIN_CFG, 0xbc0
#if BOOT_PRIV == 1
    .equ OWN_LO, 0xbc2
    .equ OWN_HI, 0xbc3
    .equ OTHER_LO, 0x9e2
    .equ OTHER_HI, 0x9e3
#else
    .equ OWN_LO, 0x9e2
    .equ OWN_HI, 0x9e3
    .equ OTHER_LO, 0xbc2
    .equ OTHER_HI, 0xbc3
#endif
    .equ G_NOW_F_AUTO, 0x0e00700b
    .equ G_OFF_F_ONE, 0x01f0700b
    .equ BOTH_NOW, 0x0000700b
    .equ LEAVE, 0x0000500b
    .equ ROUNDS, 32
    .section .text.init
    .globl _start
_start:
    la      t0, trap
    csrw    mtvec, t0
    csrw    medeleg, zero
    csrw    mie, zero
    csrw    satp, zero
    li      t0, 0x24000000
    csrw    pmpaddr0, t0
    li      t0, 0xf
    csrw    pmpcfg0, t0
    la      t0, trusted_begin
    csrw    OWN_LO, t0
    la      t0, trusted_end
    csrw    OWN_HI, t0
    la      t0, untrusted_begin
    csrw    OTHER_LO, t0
    la      t0, untrusted_end
    csrw    OTHER_HI, t0
    li      t0, 3
    csrw    MAIN_CFG, t0
    li      s8, 0
    li      s9, 1
    la      t2, trusted_begin
    j       enter_mode

    .balign 4
trap:
    csrr    t0, mstatus
    srli    t0, t0, 11
    andi    t0, t0, 3
    li      t1, BOOT_PRIV
    bne     t0, t1, finish
    csrr    t0, mcause
    csrr    t1, mepc
    beqz    s8, begin_denials
    la      t2, denied_end
    beq     s8, t2, check_final
    li      t2, 2
    bne     t0, t2, finish
    ld      t2, 0(s8)
    bne     t1, t2, finish
    lwu     t1, 0(t2)
    csrr    t0, mtval
    bne     t0, t1, finish
    addi    s8, s8, 16
    la      t2, denied_end
    bne     s8, t2, next_denial
    li      t0, 3
    csrw    MAIN_CFG, t0
    la      t2, after_denial_cfg
    j       enter_mode
begin_denials:
    li      t2, 3
    bne     t0, t2, finish
    la      t2, before_denial
    bne     t1, t2, finish
    la      s8, denied_cases
next_denial:
    ld      t0, 8(s8)
    csrw    MAIN_CFG, t0
    ld      t2, 0(s8)
    j       enter_mode
check_final:
    li      t2, 3
    bne     t0, t2, finish
    la      t2, final_break
    bne     t1, t2, finish
    li      s9, 0
    j       finish
enter_mode:
    csrw    mepc, t2
    li      t0, 3 << 11
    csrc    mstatus, t0
    li      t0, BOOT_PRIV << 11
    csrs    mstatus, t0
    mret
finish:
    la      a1, exit_args
    sd      s9, 8(a1)
    fence   rw, rw
    li      a0, 0x20
    .balign 16
    slli    zero, zero, 0x1f
    ebreak
    srai    zero, zero, 7
hang:
    j       hang

    /* Train taken loop branches and delay their resolution using the divide. */
    .macro training_tail prefix
    .rept 16
    addi    a1, a1, 1
    .endr
\prefix\()_base:
    .word   G_NOW_F_AUTO
    addi    a0, a0, -1
    divu    a0, a0, a3
\prefix\()_branch:
    bnez    a0, \prefix\()_wrong
    .endm

    .balign 8
trusted_begin:
initial_zero:
    .word   BOTH_NOW
initial_base:
    .word   G_NOW_F_AUTO
    li      a0, ROUNDS
    li      a1, 0
    li      a3, 1
    .balign 32
cfg_wrong:
    .word   G_OFF_F_ONE
    training_tail cfg
cfg_exit:
    .word   BOTH_NOW
    .word   G_NOW_F_AUTO
    li      a0, ROUNDS
    .balign 32
leave_wrong:
    .word   LEAVE
    training_tail leave
leave_exit:
    .word   G_OFF_F_ONE
final_leave:
    .word   LEAVE
after_leave_zero:
    .word   BOTH_NOW
before_denial:
    ebreak
after_denial_cfg:
    .word   G_NOW_F_AUTO
after_denial_leave:
    .word   LEAVE
final_break:
    ebreak
bad_imm:
    .word   BOTH_NOW | (1 << 28)
bad_rs1:
    .word   BOTH_NOW | (1 << 15)
bad_rd:
    .word   BOTH_NOW | (1 << 7)
disabled_cfg:
    .word   G_NOW_F_AUTO
    .balign 8
trusted_end:
untrusted_begin:
denied_cfg:
    .word   G_OFF_F_ONE
    ebreak
untrusted_end:

    .section .rodata
    .balign 8
denied_cases:
    .dword denied_cfg, 3
    .dword bad_imm, 3
    .dword bad_rs1, 3
    .dword bad_rd, 3
#if BOOT_PRIV == 1
    .dword disabled_cfg, 2
#else
    .dword disabled_cfg, 1
#endif
denied_end:

    .section .data
    .balign 8
exit_args:
    .dword 0x20026, 0
