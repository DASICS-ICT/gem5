// SPDX-License-Identifier: BSD-3-Clause
#include <stdio.h>
#include <stdlib.h>

#include "grid.h"

void __real_LBM_performStreamCollide(LBM_Grid src, LBM_Grid dst);

static void
snapshot(const char *path, const double *grid)
{
    FILE *out = fopen(path, "wbx");
    if (!out || fwrite(grid - MARGIN, 1, GRID_BYTES, out) != GRID_BYTES ||
        fclose(out) != 0) {
        perror(path);
        exit(2);
    }
}

// Keep the native grid initialization and channel boundary updates intact.
void
__wrap_LBM_performStreamCollide(LBM_Grid src, LBM_Grid dst)
{
    static unsigned calls;
    if (++calls == 1) {
        snapshot("source.bin", src);
        snapshot("destination.bin", dst);
    }
    __real_LBM_performStreamCollide(src, dst);
    if (calls == 1) {
        snapshot("collided.bin", dst);
    }
}
