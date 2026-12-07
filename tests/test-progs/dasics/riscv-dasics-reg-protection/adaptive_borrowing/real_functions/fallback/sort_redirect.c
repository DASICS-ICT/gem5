/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

extern void sort_gate(unsigned *, unsigned *, unsigned *, int, int);

static void
check_output(const char *reference, const char *output, const void *data,
             size_t n)
{
    unsigned char chunk[4096];
    const unsigned char *bytes = data;
    FILE *expected = fopen(reference, "rb");
    FILE *result = fopen(output, "wb");
    if (!expected || !result) {
        exit(11);
    }

    while (n) {
        size_t part = n < sizeof(chunk) ? n : sizeof(chunk);
        if (fread(chunk, 1, part, expected) != part ||
            memcmp(chunk, bytes, part) != 0 ||
            fwrite(bytes, 1, part, result) != part) {
            exit(12);
        }
        n -= part;
        bytes += part;
    }
    if (fgetc(expected) != EOF || ferror(expected) || fclose(expected) ||
        fclose(result)) {
        exit(13);
    }
}

void
sort_redirect(unsigned *fmap, unsigned *eclass, unsigned *bhtab, int n,
              int verb)
{
    if (n < 10000 || n > 900000 || verb != 0 ||
        ((uintptr_t)fmap | (uintptr_t)eclass | (uintptr_t)bhtab) % 8) {
        abort();
    }

    sort_gate(fmap, eclass, bhtab, n, verb);
    check_output("ref-fmap.bin", "fmap.bin", fmap, (size_t)n * 4);
    check_output("ref-eclass.bin", "eclass.bin", eclass, (size_t)n * 4);
    check_output("ref-bhtab.bin", "bhtab.bin", bhtab,
                 (size_t)((n + 63) / 32 + 1) * 4);
    printf("fallbackSort verified n=%d verb=%d\n", n, verb);
    exit(0);
}
