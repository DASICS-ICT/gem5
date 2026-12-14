// SPDX-License-Identifier: BSD-3-Clause
#include "common.h"

extern double fieldr_[];
extern unsigned char rootr_[], gridcomr_[];
extern void __real_avisc_(ARGS);

// Interpose on the Fortran driver, preserving all scalar references and
// array base pointers for the original, unprotected guest.
void
__wrap_avisc_(ARGS)
{
    static int ordinal;
    if (++ordinal != 4) {
        __real_avisc_(ORIGINAL);
        return;
    }
    Bounds b = {*lo1, *hi1, *lo2, *hi2, *lo3, *hi3, *gradient};
    double *fields[] = {
        fieldr_, fieldr_ + CELLS, w1, w2, w3, u1, u2, u3, s1, s2, s3};
    size_t start, length;
    span(&b, &start, &length);
    fprintf(stderr,
            "AVISC test fourth call %d:%d %d:%d %d:%d start=%zu length=%zu\n",
            *lo1, *hi1, *lo2, *hi2, *lo3, *hi3, start, length);
    FILE *out = fopen("avisc-input.bin", "wb");
    assert(out);
    emit(out, &b, sizeof(b));
    emit(out, rootr_, ROOT_SIZE);
    emit(out, gridcomr_, GRID_SIZE);
    for (int i = 0; i < 11; ++i) {
        uintptr_t a = (uintptr_t)fields[i];
        fprintf(stderr, "field %d base=%#lx\n", i, (unsigned long)a);
        for (int j = 0; j < i; ++j) {
            uintptr_t p = (uintptr_t)fields[j];
            assert((a > p ? a - p : p - a) >= length * sizeof(double));
        }
        emit(out, fields[i] + start, length * sizeof(double));
    }
    assert(fclose(out) == 0);
    __real_avisc_(ORIGINAL);
    b.min_gradient = *gradient;
    output(&b, fields);
    fprintf(stderr, "AVISC gradient=%a\n", *gradient);
    _exit(0);
}
