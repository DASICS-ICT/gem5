/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "global.h"
#include "image.h"
#include "q_matrix.h"
#include "q_offsets.h"

#define SHARED __attribute__((section(".h264.shared"), aligned(8)))
SHARED ImageParameters h_img_view;
SHARED InputParameters h_input_view;
SHARED StorablePicture h_enc_view;
SHARED ImageParameters *h_img;
SHARED InputParameters *h_input;
SHARED StorablePicture *h_enc_picture;
SHARED Macroblock h_mb;
SHARED imgpel **h_imgY_org;
SHARED int h_mb_adaptive;
SHARED unsigned long h___stack_chk_guard;
SHARED int h_LevelScale4x4Luma_Intra[6][4][4],
    h_InvLevelScale4x4Luma_Intra[6][4][4],
    h_LevelOffset4x4Luma_Intra[13][4][4];
SHARED static int ac[4][4][2][65], dc[2][65];
SHARED static int ***ac8[4], **ac4[4][4], *ac2[4][4][2];
SHARED static int **dc0[1], *dc2[2];
uintptr_t h_ranges[8];
static unsigned calls;
static uint64_t hashes[H264_CALLS];
extern int __real_dct_luma_16x16(int);
extern int h264_gate(int);
extern int b_h264_dct(int);

static void
setup(int mode)
{
    if (mode < 0 || mode >= 4 || img->residue_transform_flag != 0 ||
        img->height != 144 || img->width != 176 || img->MbaffFrameFlag != 0) {
        abort();
    }
    h_img = &h_img_view;
    h_input = &h_input_view;
    h_enc_picture = &h_enc_view;
    h_img_view.current_mb_nr = 0;
    h_img_view.mb_data = &h_mb;
    h_mb.qp = img->mb_data[img->current_mb_nr].qp;
    h_input_view.symbol_mode = input->symbol_mode;
#define COPY(field) h_img_view.field = img->field
    COPY(bitdepth_luma_qp_scale);
    COPY(field_mode);
    COPY(field_picture);
    COPY(lossless_qpprime_flag);
    COPY(max_imgpel_value);
    COPY(qp);
    COPY(pix_x);
    COPY(pix_y);
    COPY(opix_x);
    COPY(opix_y);
    COPY(residue_transform_flag);
    memcpy(h_img_view.mprr_2[mode], img->mprr_2[mode],
           sizeof(h_img_view.mprr_2[mode]));
    h_imgY_org = imgY_org;
    h_enc_view.imgY = enc_picture->imgY;
    h_mb_adaptive = mb_adaptive;
    h___stack_chk_guard = 0x19ac325b77100700UL;
    memcpy(h_LevelScale4x4Luma_Intra, LevelScale4x4Luma_Intra,
           sizeof(h_LevelScale4x4Luma_Intra));
    memcpy(h_InvLevelScale4x4Luma_Intra, InvLevelScale4x4Luma_Intra,
           sizeof(h_InvLevelScale4x4Luma_Intra));
    memcpy(h_LevelOffset4x4Luma_Intra, LevelOffset4x4Luma_Intra,
           sizeof(h_LevelOffset4x4Luma_Intra));
    h_img_view.cofAC = ac8;
    h_img_view.cofDC = dc0;
    dc0[0] = dc2;
    for (int k = 0; k < 2; k++) {
        dc2[k] = dc[k];
    }
    for (int b = 0; b < 4; b++) {
        ac8[b] = ac4[b];
        for (int t = 0; t < 4; t++) {
            ac4[b][t] = ac2[b][t];
            for (int k = 0; k < 2; k++) {
                ac2[b][t][k] = ac[b][t][k];
            }
        }
    }
    int w = img->width, h = img->height;
    imgpel **dest = enc_picture->imgY;
    if (imgY_org[h - 1] - imgY_org[0] != (h - 1) * w ||
        dest[h - 1] - dest[0] != (h - 1) * w) {
        abort();
    }
    h_ranges[0] = (uintptr_t)imgY_org;
    h_ranges[1] = (uintptr_t)(imgY_org + h);
    h_ranges[2] = (uintptr_t)imgY_org[0];
    h_ranges[3] = (uintptr_t)(imgY_org[0] + w * h);
    h_ranges[4] = (uintptr_t)dest;
    h_ranges[5] = (uintptr_t)(dest + h);
    h_ranges[6] = (uintptr_t)dest[0];
    h_ranges[7] = (uintptr_t)(dest[0] + w * h);
    for (int k = 0; k < 8; k++) {
        if (h_ranges[k] & 7) {
            abort();
        }
    }
}

static unsigned
append(unsigned v, uint64_t *digest)
{
    *digest = (*digest ^ v) * 1099511628211ULL;
    return v;
}
static void
digest_coeff(int *lev, int *run, int *sourcelev, int *sourcerun,
             uint64_t *digest)
{
    for (int idx = 0; idx < 17; idx++) {
        int level = sourcelev[idx];
        lev[idx] = level;
        append((unsigned)level, digest);
        if (!level) {
            return;
        }
        run[idx] = sourcerun[idx];
        append((unsigned)run[idx], digest);
    }
    abort();
}
__attribute__((noinline)) int
__wrap_dct_luma_16x16(int mode)
{
    setup(mode);
#ifdef GOLD
    int result = __real_dct_luma_16x16(mode);
#elif defined(PLAIN)
    int result = b_h264_dct(mode);
#else
    int result = h264_gate(mode);
#endif
    uint64_t hash = 1469598103934665603ULL;
    append((unsigned)result, &hash);
    append((unsigned)img->current_mb_nr, &hash);
    append((unsigned)mode, &hash);
    for (int k = 0; k < 17; k++) {
        int **p = k == 16 ? img->cofDC[0] : img->cofAC[k / 4][k % 4];
#ifdef GOLD
        int *l = p[0], *r = p[1];
#else
        int *l = k == 16 ? dc[0] : ac[k / 4][k % 4][0];
        int *r = k == 16 ? dc[1] : ac[k / 4][k % 4][1];
#endif
        digest_coeff(p[0], p[1], l, r, &hash);
    }
    for (int y = 0; y < 16; y++) {
        for (int x = 0; x < 16; x++) {
            append(enc_picture->imgY[img->pix_y + y][img->pix_x + x], &hash);
        }
    }
    hashes[calls++] = hash;
    if (calls == H264_CALLS) {
        FILE *out = fopen("protected-dct-checks.csv", "w");
        if (!out) {
            abort();
        }
        for (unsigned j = 0; j < calls; j++) {
            fprintf(out, "%u,%016lx\n", j + 1, (unsigned long)hashes[j]);
        }
        if (fclose(out)) {
            abort();
        }
        exit(0);
    }
    return result;
}
