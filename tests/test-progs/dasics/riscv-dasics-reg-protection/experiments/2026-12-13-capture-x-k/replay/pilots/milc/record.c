/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdio.h>
#include <stdlib.h>

#include "su3.hdr"

static Su3State inputs[Su3Calls];
static Su3Result outputs[Su3Calls];
static unsigned long count;
static unsigned long hwvec;

extern void __real_mult_su3_mat_hwvec(su3_matrix *, half_wilson_vector *,
                                      half_wilson_vector *);

void
__wrap_mult_su3_mat_hwvec(su3_matrix *mat, half_wilson_vector *src,
                          half_wilson_vector *dest)
{
    ++hwvec;
    __real_mult_su3_mat_hwvec(mat, src, dest);
}

static void
dump(const char *path, const void *data, size_t size)
{
    FILE *f = fopen(path, "wbx");
    if (!f || fwrite(data, 1, size, f) != size || fclose(f)) {
        abort();
    }
}

__attribute__((destructor)) static void
report_counts(void)
{
    FILE *f = fopen("visits.txt", "wx");
    if (!f ||
        fprintf(f, "reunit_su3 %lu\nmult_su3_mat_hwvec %lu\n", count, hwvec) <
            0 ||
        fclose(f)) {
        abort();
    }
}

int
record_su3(su3_matrix *matrix)
{
    unsigned long i = count++;
    if (i >= Su3Calls) {
        return reunit_su3(matrix);
    }
    inputs[i] = (Su3State){*matrix, max_deviation, av_deviation};
    int errors = reunit_su3(matrix);
    outputs[i].final = (Su3State){*matrix, max_deviation, av_deviation};
    outputs[i].errors = errors;
    if (count == Su3Calls) {
        dump("su3.calls", inputs, sizeof(inputs));
        dump("su3.results", outputs, sizeof(outputs));
        if (getenv("MILC_PREFIX_ONLY")) {
            exit(0);
        }
    }
    return errors;
}
