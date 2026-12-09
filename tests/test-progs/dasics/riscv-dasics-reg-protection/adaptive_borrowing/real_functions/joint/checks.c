/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdio.h>
#include <stdlib.h>

#include "checks.h"

static FILE *stream;
static unsigned setup_calls, chroma_calls;

_Static_assert(sizeof(int) == 4, "the joint record format uses RV64 int32");

void
joint_words(const int *data, size_t count)
{
    if (fwrite(data, sizeof(*data), count, stream) != count) {
        abort();
    }
}

void
joint_begin(enum JointFunction function, int frame, const int *metadata,
            size_t metadata_words, size_t result_words)
{
    const int header[] = {function, frame, metadata_words, result_words};
    if (!stream) {
        stream = fopen("joint-results.bin", "wb");
        if (!stream) {
            abort();
        }
    }
    joint_words(header, 4);
    joint_words(metadata, metadata_words);
}

void
joint_complete(enum JointFunction function)
{
    if (function == JointSetup) {
        ++setup_calls;
    } else {
        ++chroma_calls;
    }
    /* Retain every completed call until both workloads have been covered. */
    if (setup_calls >= 4 && chroma_calls >= 256) {
        if (fclose(stream)) {
            abort();
        }
        FILE *counts = fopen("joint-counts.txt", "w");
        if (!counts ||
            fprintf(counts, "setup %u\nchroma %u\n", setup_calls,
                    chroma_calls) < 0 ||
            fclose(counts)) {
            abort();
        }
        exit(0);
    }
}
