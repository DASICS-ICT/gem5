/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

/* Snapshot frequencies before executing the unmodified reference body. */
extern void __real_BZ2_hbMakeCodeLengths(unsigned char *, int *, int, int);

void
__wrap_BZ2_hbMakeCodeLengths(unsigned char *out, int *freq, int n, int lim)
{
    static unsigned calls;
    static FILE *records;
    int copy[258];
    if (n < 1 || n > 258) {
        abort();
    }
    if (!records) {
        records = fopen("huffman.calls", "wb");
        if (!records) {
            abort();
        }
    }
    if (calls < 256) {
        memcpy(copy, freq, n * sizeof(*freq));
    }
    __real_BZ2_hbMakeCodeLengths(out, freq, n, lim);
    if (calls++ < 256) {
        if (fwrite(&n, sizeof(n), 1, records) != 1 ||
            fwrite(&lim, sizeof(lim), 1, records) != 1 ||
            fwrite(copy, sizeof(*copy), n, records) != n ||
            fwrite(out, 1, n, records) != n) {
            abort();
        }
    }
}
