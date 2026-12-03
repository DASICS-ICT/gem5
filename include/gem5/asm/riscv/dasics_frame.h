/* SPDX-License-Identifier: BSD-3-Clause */

#ifndef GEM5_ASM_RISCV_DASICS_FRAME_H
#define GEM5_ASM_RISCV_DASICS_FRAME_H

/* Byte offsets from DASICS_CONTEXT_BASE in the trusted RV64 frame.
 * Use architectural register numbers: x1..x31 and f0..f31.
 * Software saves and hardware spills share the same eight-byte slots.
 */
#define DASICS_CTX_GPR(n) (8 * ((n) - 1))
#define DASICS_CTX_FCSR 248
#define DASICS_CTX_FPR(n) (256 + 8 * (n))
#define DASICS_CTX_SIZE 512

#endif
