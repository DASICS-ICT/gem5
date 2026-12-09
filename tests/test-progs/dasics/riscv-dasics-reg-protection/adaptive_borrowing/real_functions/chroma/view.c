/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "global.h"
#include "mbuffer.h"

#ifdef DASICS_JOINT_CHECKS
#include "checks.h"

#endif

#define VIEW __attribute__((section(".chroma.view"), aligned(8)))
#define RESULT __attribute__((section(".chroma.result"), aligned(8)))
#define N 256
#define REF_LIMIT 32
#define TYPE_LIMIT 8
VIEW ImageParameters h_img_view;
VIEW ImageParameters *h_img;
VIEW StorablePicture **h_listX[6];
VIEW static StorablePicture picture;
VIEW static StorablePicture *pictures[REF_LIMIT];
VIEW static imgpel **planes[2];
VIEW static short *****xptr[4], ****yptr[4][4], ***lptr[4][4][2];
VIEW static short **rptr[4][4][2][REF_LIMIT], *mptr[4][4][TYPE_LIMIT];
VIEW static short pairs[4][4][2];
RESULT int prediction[16];
uintptr_t h_ranges[4];
#if !defined(DASICS_JOINT_CHECKS) && !defined(DASICS_HELDOUT)
static unsigned calls;
static int predictions[N][16];
#endif
extern void official_chroma(int *, int, int, short ******, int, short, int,
                            int);
extern void b_chroma(int *, int, int, short ******, int, short, int, int);
extern void h264_gate(int *, int, int, short ******, int, short, int, int);

static void
prepare(int bx, int by, short ******mv, int list, int ref, int mode, int uv)
{
    if (img->MbaffFrameFlag || img->mb_cr_size_x != 8 ||
        img->mb_cr_size_y != 8 || bx < 0 || bx > 4 || by < 0 || by > 4 ||
        (unsigned)list >= 2 || (unsigned)ref >= REF_LIMIT ||
        (unsigned)mode >= TYPE_LIMIT || (unsigned)uv >= 2) {
        abort();
    }
    h_img = &h_img_view;
    h_img_view.mb_cr_size_x = img->mb_cr_size_x;
    h_img_view.mb_cr_size_y = img->mb_cr_size_y;
    h_img_view.opix_c_x = img->opix_c_x;
    h_img_view.opix_c_y = img->opix_c_y;
    h_img_view.width_cr = img->width_cr;
    h_img_view.height_cr = img->height_cr;
    h_img_view.MbaffFrameFlag = 0;
    h_listX[list] = pictures;
    pictures[ref] = &picture;
    picture.imgUV = planes;
    StorablePicture *source = listX[list][ref];
    picture.chroma_vector_adjustment = source->chroma_vector_adjustment;
    imgpel **row = source->imgUV[uv];
    planes[uv] = row;
    int w = img->width_cr, h = img->height_cr;
    if (w <= 0 || h <= 0 || w != source->size_x_cr || h != source->size_y_cr) {
        abort();
    }
    for (int y = 1; y < h; y++) {
        if (row[y] != row[0] + y * w) {
            abort();
        }
    }
    h_ranges[0] = (uintptr_t)row;
    h_ranges[1] = (uintptr_t)(row + h);
    h_ranges[2] = (uintptr_t)row[0];
    h_ranges[3] = (uintptr_t)(row[0] + w * h);
    for (int i = 0; i < 4; i++) {
        if (h_ranges[i] & 7) {
            abort();
        }
    }
    for (int x = bx / 2; x <= (bx + 3) / 2; x++) {
        xptr[x] = yptr[x];
        for (int y = by / 2; y <= (by + 3) / 2; y++) {
            yptr[x][y] = lptr[x][y];
            lptr[x][y][list] = rptr[x][y][list];
            rptr[x][y][list][ref] = mptr[x][y];
            mptr[x][y][mode] = pairs[x][y];
            short *pair = mv[x][y][list][ref][mode];
            pairs[x][y][0] = pair[0];
            pairs[x][y][1] = pair[1];
        }
    }
}
__attribute__((noinline)) void
chroma_wrapper(int *dest, int bx, int by, short ******mv, int list, short ref,
               int mode, int uv)
{
    prepare(bx, by, mv, list, ref, mode, uv);
#ifdef GOLD
    official_chroma(dest, bx, by, mv, list, ref, mode, uv);
#elif defined(PLAIN)
    b_chroma(prediction, bx, by, xptr, list, ref, mode, uv);
    memcpy(dest, prediction, sizeof(prediction));
#else
    h264_gate(prediction, bx, by, xptr, list, ref, mode, uv);
    memcpy(dest, prediction, sizeof(prediction));
#endif
#ifdef DASICS_JOINT_CHECKS
    /* Record the native caller's inputs without comparing virtual addresses.
     */
    /* Odd block coordinates can span three MV cells along an axis. */
    int meta[8 + 2 * 3 * 3] = {
        img->current_mb_nr, bx, by, list, ref, mode, uv};
    if (mv == img->all_mv) {
        meta[7] = 0;
#if BI_PREDICTION
    } else if (mv == img->bipred_mv1) {
        meta[7] = 1;
    } else if (mv == img->bipred_mv2) {
        meta[7] = 2;
#endif
    } else {
        abort();
    }
    int next = 8;
    for (int x = bx / 2; x <= (bx + 3) / 2; x++) {
        for (int y = by / 2; y <= (by + 3) / 2; y++) {
            const short *pair = mv[x][y][list][ref][mode];
            meta[next++] = pair[0];
            meta[next++] = pair[1];
        }
    }
    joint_begin(JointChroma, img->number, meta, next, 16);
    joint_words(dest, 16);
    joint_complete(JointChroma);
#elif !defined(DASICS_HELDOUT)
    memcpy(predictions[calls++], dest, sizeof(prediction));
    if (calls == N) {
        FILE *f = fopen("chroma-outputs.bin", "wb");
        if (!f || fwrite(predictions, sizeof(predictions), 1, f) != 1 ||
            fclose(f)) {
            abort();
        }
        exit(0);
    }
#endif
}
