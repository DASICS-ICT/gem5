/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

extern void sort_gate(unsigned *, unsigned char *, unsigned short *,
                      unsigned *, int, int, int *);
extern int sort_budget[];
static void
dump_result(const char *name, const void *p, size_t n)
{
    FILE *f = fopen(name, "wb");
    if (!f || fwrite(p, 1, n, f) != n || fclose(f)) {
        exit(11);
    }
}
void
sort_redirect(unsigned *ptr, unsigned char *block, unsigned short *quadrant,
              unsigned *ftab, int n, int verb, int *budget)
{
    if (n < 10000 || n > 900000 || verb != 0 || ((uintptr_t)ptr & 7) ||
        ((uintptr_t)block & 7) || ((uintptr_t)ftab & 7)) {
        abort();
    }
    sort_budget[0] = *budget;
    sort_gate(ptr, block, quadrant, ftab, n, verb, sort_budget);
    *budget = sort_budget[0];
    dump_result("ptr.bin", ptr, (size_t)n * 4);
    dump_result("block.bin", block, (unsigned char *)quadrant - block);
    dump_result("quadrant.bin", quadrant, (size_t)(n + 34) * 2);
    dump_result("ftab.bin", ftab, 65537 * 4);
    dump_result("budget.bin", budget, 4);
    printf("mainSort returned n=%d verb=%d budget=%d\n", n, verb, *budget);
    exit(0);
}
