/* SPDX-License-Identifier: BSD-3-Clause */

/* clang-format off */
    /* The two libraries share one ELF. Grant only the current library's
     * executable range before transferring control into it. */
    .macro joint_configure
#ifndef DASICS_HELDOUT
    .globl JOINT_CFG
JOINT_CFG:
    .word JOINT_POLICY
#endif
    csrwi 0x8c8,0
    lla t1,JOINT_TEXT_LO
    csrw 0x8c0,t1
    lla t1,JOINT_TEXT_HI
    csrw 0x8c1,t1
    csrwi 0x8c8,1
    .endm
    /* clang-format on */
