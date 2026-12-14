// SPDX-License-Identifier: BSD-3-Clause
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "config.h"
#include "funcs.h"
#include "squid.h"
#include "squidconf.h"
#include "structs.h"

enum
{
    Calls = 16,
    MaxLength = 2048,
    Width = 10
};

typedef float Body(char *, int, struct plan7_s *, struct dpmatrix_s *,
                   struct p7trace_s **);
extern Body __real_P7Viterbi, b_P7Viterbi, measured_viterbi;

static void
require(int value)
{
    if (!value) {
        abort();
    }
}

#ifndef GOLD
/* Only the read-only fields reached by the ordinary no-trace call are
 * copied into the input region. The matrix is pre-sized by the caller. */
static struct
{
    struct plan7_s plan;
    struct dpmatrix_s matrix;
    char sequence[MaxLength + 2];
    int *tsc[7], *msc[MAXCODE], *isc[MAXCODE];
    int transitions[7][Width];
    int match[MAXCODE][Width + 1], insert[MAXCODE][Width];
    int begin[Width + 1], end[Width + 1];
    int *x[MaxLength + 1], *m[MaxLength + 1];
    int *i[MaxLength + 1], *d[MaxLength + 1];
} in __attribute__((section(".hmmer.args"), aligned(8)));

static struct
{
    int x[MaxLength + 1][5];
    int m[MaxLength + 1][Width + 2];
    int i[MaxLength + 1][Width + 2];
    int d[MaxLength + 1][Width + 2];
} result __attribute__((section(".hmmer.result"), aligned(8)));

static void
prepare(char *dsq, int length, struct plan7_s *plan)
{
    static int initialized;
    if (!initialized) {
        in.plan.M = Width;
        in.plan.tsc = in.tsc;
        in.plan.msc = in.msc;
        in.plan.isc = in.isc;
        in.plan.bsc = in.begin;
        in.plan.esc = in.end;
        for (int k = 0; k < 7; ++k) {
            in.tsc[k] = in.transitions[k];
            memcpy(in.tsc[k], plan->tsc[k], sizeof(in.transitions[k]));
        }
        for (int k = 0; k < MAXCODE; ++k) {
            in.msc[k] = in.match[k];
            in.isc[k] = in.insert[k];
            memcpy(in.msc[k], plan->msc[k], sizeof(in.match[k]));
            memcpy(in.isc[k], plan->isc[k], sizeof(in.insert[k]));
        }
        memcpy(in.begin, plan->bsc, sizeof(in.begin));
        memcpy(in.end, plan->esc, sizeof(in.end));
        memcpy(in.plan.xsc, plan->xsc, sizeof(in.plan.xsc));
        in.matrix.maxN = MaxLength;
        in.matrix.maxM = Width;
        in.matrix.xmx = in.x;
        in.matrix.mmx = in.m;
        in.matrix.imx = in.i;
        in.matrix.dmx = in.d;
        for (int k = 0; k <= MaxLength; ++k) {
            in.x[k] = result.x[k];
            in.m[k] = result.m[k];
            in.i[k] = result.i[k];
            in.d[k] = result.d[k];
        }
        initialized = 1;
    }
    memcpy(in.sequence, dsq, length + 2);
}
#endif

/* Exclude unused columns and uninitialized padding from the oracle. */
static FILE *stream;
static void
append(const void *data, size_t bytes)
{
    require(fwrite(data, 1, bytes, stream) == bytes);
}

float
__wrap_P7Viterbi(char *dsq, int length, struct plan7_s *plan,
                 struct dpmatrix_s *matrix, struct p7trace_s **trace)
{
    static int calls;
    require(!trace && plan->M == Width && length > 0 && length <= MaxLength);
    if (!calls) {
        stream = fopen("viterbi.bin", "wb");
        require(stream != NULL);
    }
#ifdef GOLD
    float score = __real_P7Viterbi(dsq, length, plan, matrix, trace);
#else
    prepare(dsq, length, plan);
    matrix = &in.matrix;
#ifdef DIRECT
    float score = b_P7Viterbi(in.sequence, length, &in.plan, matrix, NULL);
#else
    float score =
        measured_viterbi(in.sequence, length, &in.plan, matrix, NULL);
#endif
#endif
    append(&length, sizeof(length));
    append(&score, sizeof(score));
    for (int row = 0; row <= length; ++row) {
        append(matrix->xmx[row], 5 * sizeof(int));
        append(matrix->mmx[row], (Width + 1) * sizeof(int));
        append(matrix->dmx[row], (Width + 1) * sizeof(int));
        append(matrix->imx[row], (Width + (row == 0)) * sizeof(int));
    }
    if (++calls == Calls) {
        require(fclose(stream) == 0);
        exit(0);
    }
    return score;
}
