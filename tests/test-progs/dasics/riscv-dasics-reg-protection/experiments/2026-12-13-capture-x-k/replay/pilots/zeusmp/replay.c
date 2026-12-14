// SPDX-License-Identifier: BSD-3-Clause
#include "common.h"

extern void measured_avisc(ARGS);
extern double fieldr_[], scratch_[];
extern unsigned char rootr_[], gridcomr_[], z_const[], z_stack[], z_top[];
extern const uintptr_t private_got[3];
static Bounds bounds __attribute__((aligned(16)));
uintptr_t z_ranges[28];

static void
region(unsigned n, const void *start, size_t bytes)
{
    uintptr_t addr = (uintptr_t)start;
    assert(n < 14 && addr && bytes && ((addr | bytes) % 8) == 0);
    z_ranges[2 * n] = addr;
    z_ranges[2 * n + 1] = addr + bytes;
}

static void
load(FILE *in, void *ptr, size_t bytes)
{
    assert(fread(ptr, 1, bytes, in) == bytes);
}

int
main(void)
{
    FILE *in = fopen("avisc-input.bin", "rb");
    assert(in);
    Bounds *b = &bounds;
    load(in, b, sizeof(*b));
    assert(b->lo1 == 3 && b->hi1 == 66 && b->lo2 == 4 && b->hi2 == 65);
    assert(b->lo3 == 25 && b->hi3 == 45);
    size_t begin, length;
    span(b, &begin, &length);
    load(in, rootr_, ROOT_SIZE);
    load(in, gridcomr_, GRID_SIZE);

    // Reconstruct the actual COMMON block aliases in the captured invocation.
    double *d = fieldr_, *e = d + CELLS, *u = e + CELLS;
    double *s = scratch_ + 21 * N, *w = s + 3 * CELLS;
    double *fields[] = {d,
                        e,
                        w,
                        w + CELLS,
                        w + 2 * CELLS,
                        u,
                        u + CELLS,
                        u + 2 * CELLS,
                        s,
                        s + CELLS,
                        s + 2 * CELLS};
    for (int field = 0; field < 11; ++field) {
        load(in, fields[field] + begin, length * sizeof(double));
    }
    assert(fgetc(in) == EOF && !ferror(in));
    assert(fclose(in) == 0);

    region(0, z_stack, (uintptr_t)z_top - (uintptr_t)z_stack);
    region(1, b, 24);
    region(2, &b->min_gradient, sizeof(double));
    region(3, rootr_, ROOT_SIZE);
    region(4, gridcomr_, GRID_SIZE);
    region(5, d + begin, length * sizeof(double));
    region(6, e + begin, length * sizeof(double));
    region(7, w + begin, (2 * CELLS + length) * sizeof(double));
    region(8, u + begin, (2 * CELLS + length) * sizeof(double));
    region(9, s + begin, (2 * CELLS + length) * sizeof(double));
    const uintptr_t bases[] = {(uintptr_t)rootr_, (uintptr_t)gridcomr_,
                               (uintptr_t)fieldr_};
    for (int k = 0; k < 3; ++k) {
        const uintptr_t *slot = (uintptr_t *)private_got[k];
        assert(*slot == bases[k]);
        region(10 + k, slot, sizeof(*slot));
    }
    region(13, z_const, sizeof(double));
    measured_avisc(&b->lo1, &b->hi1, &b->lo2, &b->hi2, &b->lo3, &b->hi3,
                   &b->min_gradient, w, w + CELLS, w + 2 * CELLS, u, u + CELLS,
                   u + 2 * CELLS, s, s + CELLS, s + 2 * CELLS);
    output(b, fields);
    return 0;
}
