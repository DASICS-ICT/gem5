// SPDX-License-Identifier: BSD-3-Clause
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

typedef int32_t *I;
typedef float *F;
static unsigned seen;
#define ARGS                                                                  \
    I n, I ii, I j, I jj, I sh, F sv, F fs, I gid, F pos, F out, F q, F sc,   \
        F vc, I ty, I nt, F nb, F v
#define PASS n, ii, j, jj, sh, sv, fs, gid, pos, out, q, sc, vc, ty, nt, nb, v
#define SHOW(tag)                                                             \
    do {                                                                      \
        fprintf(stderr, "call %u " #tag " n=%d j0=%d end=%d nt=%d\n", ++seen, \
                *n, j[0], j[*n], *nt);                                        \
        if (seen >= 36)                                                       \
            exit(0);                                                          \
    } while (0)
extern void __real_inl3300_(ARGS, F, F);
void
__wrap_inl3300_(ARGS, F ts, F t)
{
    SHOW(inl3300);
    __real_inl3300_(PASS, ts, t);
}
extern void __real_inl1120_(ARGS);
void
__wrap_inl1120_(ARGS)
{
    SHOW(inl1120);
    __real_inl1120_(PASS);
}
extern void __real_inl1130_(ARGS);
void
__wrap_inl1130_(ARGS)
{
    SHOW(inl1130);
    __real_inl1130_(PASS);
}
extern void __real_inl0300_(I, I, I, I, I, F, F, I, F, F, I, I, F, F, F, F);
void
__wrap_inl0300_(I n, I ii, I j, I jj, I sh, F sv, F fs, I gid, F pos, F out,
                I ty, I nt, F nb, F v, F ts, F t)
{
    SHOW(inl0300);
    __real_inl0300_(n, ii, j, jj, sh, sv, fs, gid, pos, out, ty, nt, nb, v, ts,
                    t);
}
