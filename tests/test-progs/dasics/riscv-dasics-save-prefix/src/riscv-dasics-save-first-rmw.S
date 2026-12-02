/* SPDX-License-Identifier: BSD-3-Clause */
#define FIRST_RMW 1
/* Leave one ordinary register available for a first reader that also writes. */
#ifndef POST_WRITES
#define POST_WRITES 22
#endif

#include "riscv-dasics-save-load.S"
