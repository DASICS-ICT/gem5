/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "global.h"
#include "image.h"
#include "mb_access.h"
#include "refbuf.h"

#ifdef DASICS_JOINT_CHECKS
#include "checks.h"

#endif

#define SHARED __attribute__((section(".h264.shared"), aligned(8)))
/* Stable diagnostic IDs keep layout and retired PCs comparable across builds.
 */
#define REQUIRE(id, c)                                                        \
    do {                                                                      \
        if (!(c)) {                                                           \
            fprintf(stderr, "invalid setup view line %d\n", (id));            \
            abort();                                                          \
        }                                                                     \
    } while (0)
#define CALLS 4
enum
{
    W = 176,
    H = 144,
    NX = 44,
    NY = 36,
    MAX_REFS = 17,
    NPOS = 1089
};
typedef pel_t *(*Row)(pel_t *, int, int, int, int);
extern int *****src_BlockSAD;
extern int **src_search_setup_done, **src_search_center_x,
    **src_search_center_y, **src_pos_00, **src_max_search_range;
extern Row src_PelYline_11;
extern int *spiral_search_x, *spiral_search_y, *byte_abs;
extern void SetupFastFullPelSearch(short, int),
    b_SetupFastFullPelSearch(short, int), measured_setup(short, int);
extern pel_t *b_FastLine16Y_11(pel_t *, int, int, int, int),
    *b_UMVLine16Y_11(pel_t *, int, int, int, int);

SHARED struct
{
    int *****sad;
    int **done, **cx, **cy, **pos00, **range;
    Row line;
    int *sx, *sy, *abs;
} b_mv_anchor;
_Static_assert(sizeof(b_mv_anchor) == 80, "private anchor ABI");
SHARED pel_t b_line[16];
SHARED ImageParameters b_img_view, *b_img;
SHARED InputParameters b_input_view, *b_input;
SHARED pic_parameter_set_rbsp_t b_pps, *b_active_pps;
SHARED StorablePicture b_enc_view, b_ref_view, *b_enc_picture;
SHARED StorablePicture **b_listX[6], *b_refs[MAX_REFS];
SHARED Macroblock b_mbs[(W / 16) * (H / 16)];
SHARED pel_t **b_imgY_org;
SHARED unsigned long b___stack_chk_guard;
SHARED uintptr_t b_all_mincost, b_all_bwmincost;
SHARED int b_FME_blocktype, b_pred_SAD_space;
SHARED static int sad[8][16][NPOS];
SHARED static int *leaf[8][16], **kind[8], ***refrow[MAX_REFS], ****lists[2];
SHARED static int *vars[5][2], values[5][2][MAX_REFS], spiral[2][NPOS],
    absolute[512];
SHARED static short indices[NX][NY], *indexrow[NX], **indexlist[2];
SHARED static short vectors[NX][NY][2], *vectorcell[NX][NY], **vectorrow[NX],
    ***vectorlist[2];
uintptr_t h_ranges[6];
static const int masks[8] = {0, 1, 0x101, 5, 0x505, 0x5555, 0xf0f, 0xffff};
#if !defined(DASICS_JOINT_CHECKS) && !defined(DASICS_HELDOUT)
static int snapshots[CALLS][41 * NPOS], sizes[CALLS];
static int metadata[CALLS][8];
#endif
static unsigned calls;
static void
setup(short ref, int list)
{
    REQUIRE(54, img->width == W && img->height == H &&
                    img->PicWidthInMbs == W / 16 && !img->MbaffFrameFlag &&
                    !img->DeblockCall && !input->FMEnable &&
                    !input->UseWeightedReferenceME && input->rdopt &&
                    input->search_range == 16 && ref >= 0 && ref < MAX_REFS &&
                    list >= 0 && list < 2);
    REQUIRE(57, img->current_mb_nr >= 0 &&
                    img->current_mb_nr < (W / 16) * (H / 16));
    int mb = img->current_mb_nr, range = src_max_search_range[list][ref],
        n = (2 * range + 1) * (2 * range + 1);
    REQUIRE(59, range > 0 && n <= NPOS && !src_search_setup_done[list][ref]);
    b_img = &b_img_view;
    b_input = &b_input_view;
    b_active_pps = &b_pps;
    b_enc_picture = &b_enc_view;
    b_img_view.mb_data = b_mbs;
#define IMG(f) b_img_view.f = img->f
    IMG(PicWidthInMbs);
    IMG(current_mb_nr);
    IMG(DeblockCall);
    IMG(type);
    IMG(MbaffFrameFlag);
    IMG(opix_x);
    IMG(opix_y);
#define MB(f) b_mbs[mb].f = img->mb_data[mb].f
    MB(mbAddrA);
    MB(mbAddrB);
    MB(mbAddrC);
    MB(mbAddrD);
    MB(mbAvailA);
    MB(mbAvailB);
    MB(mbAvailC);
    MB(mbAvailD);
    MB(mb_field);
    b_input_view.rdopt = input->rdopt;
    b_pps.weighted_pred_flag = active_pps->weighted_pred_flag;
    b_pps.weighted_bipred_idc = active_pps->weighted_bipred_idc;
    b_ref_view.size_x = listX[list][ref]->size_x;
    b_ref_view.size_y = listX[list][ref]->size_y;
    REQUIRE(72, b_ref_view.size_x == W && b_ref_view.size_y == H);
    b_ref_view.imgY_11 = listX[list][ref]->imgY_11;
    b_listX[list] = b_refs;
    b_refs[ref] = &b_ref_view;
    b_imgY_org = imgY_org;
    for (int y = 0; y < H; y++) {
        REQUIRE(76, imgY_org[y] == imgY_org[0] + W * y);
    }
    h_ranges[0] = (uintptr_t)imgY_org;
    h_ranges[1] = (uintptr_t)(imgY_org + H);
    h_ranges[2] = (uintptr_t)imgY_org[0];
    h_ranges[3] = (uintptr_t)(imgY_org[0] + W * H);
    h_ranges[4] = (uintptr_t)b_ref_view.imgY_11;
    h_ranges[5] = (uintptr_t)(b_ref_view.imgY_11 + W * H);
    for (int i = 0; i < 6; i++) {
        REQUIRE(80, (h_ranges[i] & 7) == 0);
    }
    b_enc_view.ref_idx = indexlist;
    b_enc_view.mv = vectorlist;
    indexlist[list] = indexrow;
    vectorlist[list] = vectorrow;
    const int coord[4][2] = {{-1, 0}, {0, -1}, {16, -1}, {-1, -1}};
    for (int j = 0; j < 4; j++) {
        PixelPos p;
        getLuma4x4Neighbour(mb, 0, 0, coord[j][0], coord[j][1], &p);
        if (!p.available) {
            continue;
        }
        int x = p.pos_x, y = p.pos_y;
        REQUIRE(89, x >= 0 && x < NX && y >= 0 && y < NY);
        indexrow[x] = indices[x];
        indices[x][y] = enc_picture->ref_idx[list][x][y];
        vectorrow[x] = vectorcell[x];
        vectorcell[x][y] = vectors[x][y];
        for (int k = 0; k < 2; k++) {
            vectors[x][y][k] = enc_picture->mv[list][x][y][k];
        }
    }
    b_mv_anchor.sad = lists;
    lists[list] = refrow;
    refrow[ref] = kind;
    for (int j = 1; j < 8; j++) {
        kind[j] = leaf[j];
        for (int k = 0; k < 16; k++) {
            leaf[j][k] = sad[j][k];
        }
    }
    for (int i = 0; i < 5; i++) {
        vars[i][list] = values[i][list];
    }
    b_mv_anchor.done = vars[0];
    b_mv_anchor.cx = vars[1];
    b_mv_anchor.cy = vars[2];
    b_mv_anchor.pos00 = vars[3];
    b_mv_anchor.range = vars[4];
    values[0][list][ref] = 0;
    values[4][list][ref] = range;
    if (!calls) {
        memcpy(spiral[0], spiral_search_x, NPOS * sizeof(int));
        memcpy(spiral[1], spiral_search_y, NPOS * sizeof(int));
        memcpy(absolute, byte_abs - 256, sizeof(absolute));
    }
    b_mv_anchor.sx = spiral[0];
    b_mv_anchor.sy = spiral[1];
    b_mv_anchor.abs = absolute + 256;
    b___stack_chk_guard = 0x284712347700UL;
}

__attribute__((noinline)) void
setup_wrapper(short ref, int list)
{
    setup(ref, list);
#ifdef GOLD
    SetupFastFullPelSearch(ref, list);
#elif defined(PLAIN)
    b_SetupFastFullPelSearch(ref, list);
#else
    measured_setup(ref, list);
#endif
    int range = src_max_search_range[list][ref],
        n = (2 * range + 1) * (2 * range + 1), count = 0;
#ifdef GOLD
    int done = src_search_setup_done[list][ref],
        cx = src_search_center_x[list][ref],
        cy = src_search_center_y[list][ref];
    Row row = src_PelYline_11;
#else
    int done = values[0][list][ref], cx = values[1][list][ref],
        cy = values[2][list][ref];
    REQUIRE(129, b_mv_anchor.line == b_FastLine16Y_11 ||
                     b_mv_anchor.line == b_UMVLine16Y_11);
    Row row =
        b_mv_anchor.line == b_FastLine16Y_11 ? FastLine16Y_11 : UMVLine16Y_11;
    src_PelYline_11 = row;
    src_search_center_x[list][ref] = cx;
    src_search_center_y[list][ref] = cy;
    src_search_setup_done[list][ref] = done;
#endif
    REQUIRE(135, done == 1 && (row == FastLine16Y_11 || row == UMVLine16Y_11));
#ifndef DASICS_HELDOUT
    int meta[8] = {img->current_mb_nr,   list, ref, n, cx, cy, done,
                   row == FastLine16Y_11};
#ifdef DASICS_JOINT_CHECKS
    joint_begin(JointSetup, img->number, meta, 8, 41 * n);
#else
    memcpy(metadata[calls], meta, sizeof(meta));
#endif
#endif
    for (int t = 1; t <= 7; t++) {
        for (int k = 0; k < 16; k++) {
            if (masks[t] & (1 << k)) {
                int *original = src_BlockSAD[list][ref][t][k];
#ifdef GOLD
                int *out = original;
#else
                int *out = sad[t][k];
                memcpy(original, out, n * sizeof(int));
#endif
#ifdef DASICS_JOINT_CHECKS
                joint_words(out, n);
#elif !defined(DASICS_HELDOUT)
                memcpy(&snapshots[calls][count], out, n * sizeof(int));
#endif
                count += n;
            }
        }
    }
    REQUIRE(148, count == 41 * n);
#ifdef DASICS_HELDOUT
    calls = 1;
#elif defined(DASICS_JOINT_CHECKS)
    ++calls;
    joint_complete(JointSetup);
#else
    sizes[calls] = count;
    if (++calls == CALLS) {
        FILE *f = fopen("setup-check.bin", "wb");
        REQUIRE(151, f != NULL);
        for (int i = 0; i < CALLS; i++) {
            REQUIRE(153, fwrite(metadata[i], sizeof(int), 8, f) == 8);
            REQUIRE(154, fwrite(snapshots[i], sizeof(int), sizes[i], f) ==
                             (unsigned)sizes[i]);
        }
        REQUIRE(156, fclose(f) == 0);
        exit(0);
    }
#endif
}
