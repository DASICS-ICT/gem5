// SPDX-License-Identifier: BSD-3-Clause
// Capture the first complete inl1130_ invocation. Each outer and neighbor
// index addresses three consecutive atoms, each with three coordinates.
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef int32_t *I;
typedef float *F;
#define PARAMETERS                                                            \
    I n, I ii, I j, I jj, I sh, F sv, F fs, I gid, F pos, F out, F q, F sc,   \
        F vc, I ty, I nt, F nb, F v
extern void __real_inl1130_(PARAMETERS);

static int
range(I list, int count)
{
    int top = -1;
    for (int i = 0; i < count; ++i) {
        assert(list[i] >= 0);
        if (list[i] > top) {
            top = list[i];
        }
    }
    return top + 1;
}

void
__wrap_inl1130_(PARAMETERS)
{
    assert(*n > 0 && j[0] == 0 && *nt > 0);
    int nodes = *n, edges = j[nodes];
    assert(edges > 0);
    int ia = range(ii, nodes), ja = range(jj, edges);
    int atoms = (ia > ja ? ia : ja) + 2;
    int shifts = range(sh, nodes), groups = range(gid, nodes);
    uint32_t dims[] = {
        1,          nodes, nodes + 1, edges,         nodes, shifts * 3,
        shifts * 3, nodes, atoms * 3, atoms * 3,     atoms, 1,
        groups,     atoms, 1,         2 * *nt * *nt, groups};
    const void *args[] = {n,   ii, j,  jj, sh, sv, fs, gid, pos,
                          out, q,  sc, vc, ty, nt, nb, v};
    printf("nri=%d edges=%d atoms=%d shifts=%d groups=%d types=%d\n", nodes,
           edges, atoms, shifts, groups, *nt);
    FILE *f = fopen("capture.bin", "wbx");
    assert(f && fwrite(dims, sizeof(dims), 1, f) == 1);
    for (unsigned i = 0; i < 17; ++i) {
        assert(fwrite(args[i], 4, dims[i], f) == dims[i]);
    }
    assert(!fclose(f));

    __real_inl1130_(n, ii, j, jj, sh, sv, fs, gid, pos, out, q, sc, vc, ty, nt,
                    nb, v);

    // All four modified buffers, including untouched values within each span.
    const unsigned writable[] = {6, 9, 12, 16};
    f = fopen("after.bin", "wbx");
    assert(f);
    for (unsigned i = 0; i < 4; ++i) {
        unsigned k = writable[i];
        assert(fwrite(args[k], 4, dims[k], f) == dims[k]);
    }
    assert(!fclose(f));
    puts("Reference inl1130_ returned");
    exit(EXIT_SUCCESS);
}
