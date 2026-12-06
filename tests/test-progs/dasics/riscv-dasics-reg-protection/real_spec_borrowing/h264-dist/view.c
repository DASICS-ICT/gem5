/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "global.h"
#include "image.h"

#define SHARED __attribute__((section(".h264.shared"), aligned(8)))
SHARED ImageParameters h_image;
SHARED InputParameters h_inputs;
SHARED SNRParameters h_snr_view;
SHARED StorablePicture h_picture;
SHARED ImageParameters *h_img;
SHARED InputParameters *h_input;
SHARED SNRParameters *h_snr;
SHARED StorablePicture *h_enc_picture;
SHARED imgpel **h_imgY_org, **h_imgY_com, **h_imgY_org_frm;
SHARED imgpel ***h_imgUV_org, ***h_imgUV_com, ***h_imgUV_org_frm;
SHARED imgpel **h_org_uv_rows[2], **h_rec_uv_rows[2];
SHARED int h_quad[256];
uintptr_t h_ranges[24];
static unsigned calls;
static uint32_t saved[H264_CALLS][3];
extern void official_dist(void), b_h264_dist(void), h264_gate(void);
static void
grant_plane(int index, imgpel **table, int width, int height)
{
    if (table[height - 1] - table[0] != (height - 1) * width) {
        abort();
    }
    h_ranges[index * 4] = (uintptr_t)table;
    h_ranges[index * 4 + 1] = (uintptr_t)(table + height);
    h_ranges[index * 4 + 2] = (uintptr_t)table[0];
    h_ranges[index * 4 + 3] = (uintptr_t)(table[0] + width * height);
}
__attribute__((noinline)) void
h264_wrapper(void)
{
    if (img->structure != FRAME || img->yuv_format == YUV400 ||
        input->img_width != 176 || input->img_height != 144 ||
        input->img_width_cr != 88 || input->img_height_cr != 72) {
        abort();
    }
    h_img = &h_image;
    h_input = &h_inputs;
    h_snr = &h_snr_view;
    h_enc_picture = &h_picture;
    h_image.structure = img->structure;
    h_image.quad = h_quad;
    h_image.yuv_format = img->yuv_format;
    h_inputs.img_width = input->img_width;
    h_inputs.img_height = input->img_height;
    h_inputs.img_width_cr = input->img_width_cr;
    h_inputs.img_height_cr = input->img_height_cr;
    memcpy(h_quad, img->quad, sizeof(h_quad));
    h_imgY_org_frm = imgY_org_frm;
    h_imgUV_org_frm = h_org_uv_rows;
    h_picture.imgY = enc_picture->imgY;
    h_picture.imgUV = h_rec_uv_rows;
    grant_plane(0, imgY_org_frm, 176, 144);
    grant_plane(1, enc_picture->imgY, 176, 144);
    for (int i = 0; i < 2; i++) {
        h_org_uv_rows[i] = imgUV_org_frm[i];
        h_rec_uv_rows[i] = enc_picture->imgUV[i];
        grant_plane(2 + 2 * i, h_org_uv_rows[i], 88, 72);
        grant_plane(3 + 2 * i, h_rec_uv_rows[i], 88, 72);
    }
    for (int i = 0; i < 24; i++) {
        if (h_ranges[i] & 7) {
            abort();
        }
    }
#ifdef GOLD
    official_dist();
#else
#ifdef PLAIN
    b_h264_dist();
#else
    h264_gate();
#endif
    if (h_imgY_org != imgY_org_frm || h_imgUV_org != h_org_uv_rows) {
        abort();
    }
    imgY_org = imgY_org_frm;
    imgUV_org = imgUV_org_frm;
    snr->snr_y = h_snr_view.snr_y;
    snr->snr_u = h_snr_view.snr_u;
    snr->snr_v = h_snr_view.snr_v;
#endif
    float fields[] = {snr->snr_y, snr->snr_u, snr->snr_v};
    memcpy(saved[calls++], fields, sizeof(fields));
    if (calls == H264_CALLS) {
        FILE *f = fopen("protected-dist-checks.csv", "w");
        if (!f) {
            abort();
        }
        for (int i = 0; i < H264_CALLS; i++) {
            fprintf(f, "%d,%08x,%08x,%08x\n", i + 1, saved[i][0], saved[i][1],
                    saved[i][2]);
        }
        if (fclose(f)) {
            abort();
        }
        exit(0);
    }
}
