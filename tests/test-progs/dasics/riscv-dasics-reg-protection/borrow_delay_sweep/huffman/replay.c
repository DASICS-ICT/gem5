/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdio.h>
#include <string.h>

extern void huff_gate(unsigned char *, int *, int, int);
extern int huff_freq[];
extern unsigned char huff_len[];

int
main(int argc, char **argv)
{
    unsigned char expected[258];
    int n, lim, count = 0;
    FILE *f = argc == 2 ? fopen(argv[1], "rb") : NULL;
    if (!f) {
        return 1;
    }
    while (fread(&n, sizeof(n), 1, f) == 1) {
        if (fread(&lim, sizeof(lim), 1, f) != 1 || n < 1 || n > 258 ||
            fread(huff_freq, sizeof(int), n, f) != n ||
            fread(expected, 1, n, f) != n) {
            return 2;
        }
        /* Check the resulting code lengths and the untouched output tail. */
        memset(huff_len, 0xcc, 264);
        huff_gate(huff_len, huff_freq, n, lim);
        if (memcmp(huff_len, expected, n)) {
            return 3;
        }
        for (int i = n; i < 264; ++i) {
            if (huff_len[i] != 0xcc) {
                return 4;
            }
        }
        ++count;
    }
    if (ferror(f) || !feof(f) || !count) {
        return 5;
    }
    printf("validated %d real BZ2_hbMakeCodeLengths calls\n", count);
    return 0;
}
