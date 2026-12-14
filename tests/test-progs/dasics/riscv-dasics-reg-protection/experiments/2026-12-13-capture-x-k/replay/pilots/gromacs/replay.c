// SPDX-License-Identifier: BSD-3-Clause
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

extern void invoke(void **args);
#define REGION(NAME) __attribute__((section(NAME), aligned(64)))
static uint32_t readonly[131072] REGION(".gro_inputs");
static uint32_t outputs[65536] REGION(".gro_outputs");

int
main(void)
{
    const unsigned mutable[] = {6, 9, 12, 16};
    uint32_t dims[17];
    void *args[17];
    unsigned kernelIn = 0, kernelOut = 0;
    FILE *f = fopen("capture.bin", "rb");
    assert(f && fread(dims, sizeof(dims), 1, f) == 1);
    for (unsigned k = 0; k < 17; ++k) {
        assert(dims[k] > 0 && dims[k] <= 65536);
        unsigned words = (dims[k] + 15) & ~15u;
        if (k == 6 || k == 9 || k == 12 || k == 16) {
            assert(kernelOut + words <= 65536);
            args[k] = outputs + kernelOut;
            kernelOut += words;
        } else {
            assert(kernelIn + words <= 131072);
            args[k] = readonly + kernelIn;
            kernelIn += words;
        }
        assert(fread(args[k], 4, dims[k], f) == dims[k]);
    }
    assert(fgetc(f) == EOF);
    assert(!fclose(f));
    invoke(args);
    f = fopen("after.bin", "wb");
    assert(f);
    for (unsigned m = 0; m < 4; ++m) {
        unsigned k = mutable[m];
        assert(fwrite(args[k], 4, dims[k], f) == dims[k]);
    }
    assert(!fclose(f));
    return EXIT_SUCCESS;
}
