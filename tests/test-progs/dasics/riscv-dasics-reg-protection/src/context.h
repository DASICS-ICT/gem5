/* SPDX-License-Identifier: BSD-3-Clause */
#ifndef DASICS_REG_CONTEXT_H
#define DASICS_REG_CONTEXT_H

#include "../../../../../include/gem5/asm/riscv/dasics_frame.h"

/* RV64 software and hardware share one slot per architectural register.
 * x1-x31 and fcsr fill the first 256 bytes; f0-f31 fill the second half.
 * Trusted A owns the frame and excludes it from B's LibBounds.
 */
#define CTX_GPR(n) DASICS_CTX_GPR(n)
#define CTX_FPR(n) DASICS_CTX_FPR(n)
#define CTX_RA CTX_GPR(1)
#define CTX_SP CTX_GPR(2)
#define CTX_GP CTX_GPR(3)
#define CTX_TP CTX_GPR(4)
#define CTX_FCSR DASICS_CTX_FCSR
#define CTX_SIZE DASICS_CTX_SIZE

/* s0-s11 and fs0-fs11 use the same architectural register numbers. */
#define CTX_CALLEE_SAVED_REGS 8, 9, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27

/* Keep whole-register save strides and the complete e64 argument in sync
 * with the VLEN selected for this ELF and checked against vlenb at boot.
 */
#ifndef VECTOR_VLEN
#define VECTOR_VLEN 128
#endif
#if VECTOR_VLEN != 128 && VECTOR_VLEN != 256 && VECTOR_VLEN != 512 &&         \
    VECTOR_VLEN != 1024
#error Unsupported vector width
#endif
#define VEC_BYTES (VECTOR_VLEN / 8)
#define VEC_LANES (VECTOR_VLEN / 64)

/* The functional test uses the complete gate. ROI builds add one operation
 * at a time so adjacent variants differ only by the selected instructions.
 */
#define GATE_BOUNDARY 0
#define GATE_SAVE 1
#define GATE_RESTORE 2
#define GATE_SOFTWARE 3
#ifndef GATE_MODE
#define GATE_MODE GATE_SOFTWARE
#endif
#if GATE_MODE < GATE_BOUNDARY || GATE_MODE > GATE_SOFTWARE
#error Invalid gate mode
#endif

#endif
