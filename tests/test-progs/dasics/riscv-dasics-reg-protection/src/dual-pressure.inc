/* SPDX-License-Identifier: BSD-3-Clause */
/* clang-format off */
    /* Retirement waits on each divide chain while integer Rename advances.
     * The later pressure writes can borrow after the first owner retires. */
prefix_pressure_begin:
    .rept 2
        .rept 10
        fdiv.d  ft0, ft0, ft1
        .endr
        .set n, 0
        .rept 96
        addi    t2, zero, (0x300 + n)
        .set n, n + 1
        .endr
    .endr
prefix_pressure_end:
    /* clang-format on */
