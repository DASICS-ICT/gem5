/* SPDX-License-Identifier: BSD-3-Clause */
/* clang-format off */
    .section .text.machine,"ax",@progbits
    .balign 4
dual_fault_handler:
    csrr    t0, mepc
    la      t1, prefix_arm_s1_fault
    beq     t0, t1, .Larm_s1
    la      t1, prefix_dual_read
    bne     t0, t1, machine_trap_handler

    /* A precise load-access exception must name the add's PC and s1's slot. */
    li      t6, 43
    csrr    t2, mcause
    li      t3, 5
    bne     t2, t3, machine_fail
    csrr    t2, mtval
    la      t3, prefix_s1_slot
    bne     t2, t3, machine_fail
    csrr    t2, pmpcfg0
    li      t3, 0x0f080f
    bne     t2, t3, machine_fail
    /* Restore the original permissions and retry the same guest instruction. */
    li      t2, 0x0f0f0f
    csrw    pmpcfg0, t2
    sfence.vma
prefix_fault_return:
    mret

.Larm_s1:
    li      t6, 44
    csrr    t2, mcause
    li      t3, 8
    bne     t2, t3, machine_fail
    /* Split the runtime's existing TOR region into three ranges. Only the
     * eight bytes of s1's slot lose access; s0 remains readable. */
    la      t2, prefix_s1_slot
    srli    t2, t2, 2
    csrw    pmpaddr0, t2
    addi    t2, t2, 2
    csrw    pmpaddr1, t2
    li      t2, (0x90000000 >> 2)
    csrw    pmpaddr2, t2
    li      t2, 0x0f080f
    csrw    pmpcfg0, t2
    sfence.vma
    addi    t0, t0, 4
    csrw    mepc, t0
    mret
    /* clang-format on */
