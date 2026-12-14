/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

#include "su3.hdr"

extern int milc_gate(su3_matrix *);

static Su3State inputs[Su3Calls];
static Su3Result outputs[Su3Calls];

int
main(void)
{
    FILE *in = fopen("su3.calls", "rb");
    if (!in || fread(inputs, sizeof(*inputs), Su3Calls, in) != Su3Calls ||
        fgetc(in) != EOF || ferror(in) || fclose(in)) {
        return 10;
    }
    for (unsigned i = 0; i < Su3Calls; ++i) {
        max_deviation = inputs[i].maximum;
        av_deviation = inputs[i].accumulated;
#ifdef PLAIN
        int errors = reunit_su3(&inputs[i].mat);
#else
        int errors = milc_gate(&inputs[i].mat);
#endif
        outputs[i].final =
            (Su3State){inputs[i].mat, max_deviation, av_deviation};
        outputs[i].errors = errors;
    }
    FILE *out = fopen("su3.results", "wb");
    if (!out || fwrite(outputs, sizeof(*outputs), Su3Calls, out) != Su3Calls ||
        fclose(out)) {
        return 11;
    }
    return 0;
}
