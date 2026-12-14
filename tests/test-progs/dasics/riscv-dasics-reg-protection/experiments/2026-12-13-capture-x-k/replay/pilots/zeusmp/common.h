// SPDX-License-Identifier: BSD-3-Clause
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

enum
{
    N = 133,
    CELLS = N * N * N,
    ROOT_SIZE = 392,
    GRID_SIZE = 69184
};
typedef struct
{
    int lo1, hi1, lo2, hi2, lo3, hi3;
    double min_gradient;
} Bounds;
_Static_assert(sizeof(Bounds) == 32, "Unexpected Fortran ABI");

#define ARGS                                                                  \
    int *lo1, int *hi1, int *lo2, int *hi2, int *lo3, int *hi3,               \
        double *gradient, double *w1, double *w2, double *w3, double *u1,     \
        double *u2, double *u3, double *s1, double *s2, double *s3
#define ORIGINAL                                                              \
    lo1, hi1, lo2, hi2, lo3, hi3, gradient, w1, w2, w3, u1, u2, u3, s1, s2, s3

static void
span(const Bounds *b, size_t *start, size_t *length)
{
    // Include one cell of ghost data along each axis. The native leading
    // dimension and all inter-row and inter-plane gaps are left untouched.
    assert(b->lo1 >= 2 && b->lo2 >= 2 && b->lo3 >= 2);
    assert(b->hi1 < N && b->hi2 < N && b->hi3 < N);
    assert(b->lo1 <= b->hi1 && b->lo2 <= b->hi2 && b->lo3 <= b->hi3);
    *start = (b->lo1 - 2) + N * ((b->lo2 - 2) + N * (b->lo3 - 2));
    *length = 1 + b->hi1 + N * (b->hi2 + N * b->hi3) - *start;
    assert(*length && *start + *length <= CELLS);
}

static void
emit(FILE *out, const void *data, size_t n)
{
    assert(fwrite(data, 1, n, out) == n);
}

static void
output(const Bounds *b, double **fields)
{
    size_t start, length;
    span(b, &start, &length);
    FILE *out = fopen("avisc-output.bin", "wb");
    assert(out);
    emit(out, &b->min_gradient, sizeof(double));
    // Outputs are e, u1-u3 and s1-s3. Include the untouched halo bytes.
    for (int field = 1; field < 11; ++field) {
        if (field == 1 || field >= 5) {
            emit(out, fields[field] + start, length * sizeof(double));
        }
    }
    assert(fclose(out) == 0);
}
