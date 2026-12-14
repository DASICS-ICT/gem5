// SPDX-License-Identifier: BSD-3-Clause
#include "common.h"

extern double fieldr_[];
extern void __real_avisc_(ARGS);

void
__wrap_avisc_(ARGS)
{
    static int number;
    ++number;
    Bounds b = {*lo1, *hi1, *lo2, *hi2, *lo3, *hi3, *gradient};
    size_t start, length;
    span(&b, &start, &length);
    double *e = fieldr_ + CELLS;
    uint64_t *old = malloc(length * sizeof(double));
    assert(old);
    __builtin_memcpy(old, e + start, length * sizeof(double));
    __real_avisc_(ORIGINAL);
    int changed = 0;
    for (size_t k = 0; k < length; k++) {
        uint64_t cell;
        __builtin_memcpy(&cell, e + start + k, sizeof(cell));
        changed += old[k] != cell;
    }
    free(old);
    fprintf(stderr,
            "call=%d bounds=%d:%d,%d:%d,%d:%d changed_energy=%d min_before=%a "
            "min_after=%a\n",
            number, *lo1, *hi1, *lo2, *hi2, *lo3, *hi3, changed,
            b.min_gradient, *gradient);
    if (changed || number == 25) {
        _exit(changed ? 0 : 4);
    }
}
