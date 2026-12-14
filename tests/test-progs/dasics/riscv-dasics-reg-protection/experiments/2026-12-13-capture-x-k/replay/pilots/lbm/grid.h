// SPDX-License-Identifier: BSD-3-Clause
#ifndef LBM_REPLAY_GRID_H
#define LBM_REPLAY_GRID_H

#include "lbm.h"

#define HALO_CELLS (2 * SIZE_X * SIZE_Y)
#define MARGIN (HALO_CELLS * N_CELL_ENTRIES)
#define ELEMENTS ((SIZE_Z + 4) * SIZE_Y * SIZE_X * N_CELL_ENTRIES)
#define GRID_BYTES (ELEMENTS * sizeof(double))

_Static_assert(GRID_BYTES == 214400000, "Unexpected SPEC test grid size");

#endif
