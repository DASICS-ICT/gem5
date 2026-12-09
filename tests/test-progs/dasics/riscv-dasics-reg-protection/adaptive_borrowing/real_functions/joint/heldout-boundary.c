/* SPDX-License-Identifier: BSD-3-Clause */
#include <stdio.h>
#include <stdlib.h>

#include "global.h"
#include "image.h"

enum
{
    RoiFrame = 2,
    FirstMb = 0,
    NextMb = 7,
    Width = 176,
    Height = 144,
    MbCount = Width / 16 * (Height / 16),
};

static unsigned visits;
static unsigned first_visit;
static int header_bits;

static void
require(int condition)
{
    if (!condition) {
        fprintf(stderr, "Unexpected Foreman state at frame %d, visit %u\n",
                img->number, visits);
        abort();
    }
}

static int
written_bits(const Bitstream *stream)
{
    require(stream && stream->byte_pos >= 0 && stream->bits_to_go >= 1 &&
            stream->bits_to_go <= 8);
    return stream->byte_pos * 8 + (8 - stream->bits_to_go);
}

static void
write_plane(FILE *file, imgpel **plane, int width, int height)
{
    unsigned char row[NextMb * 16];
    require(width <= (int)sizeof(row));
    for (int y = 0; y < height; ++y) {
        for (int x = 0; x < width; ++x) {
            require(plane[y][x] <= 255);
            row[x] = (unsigned char)plane[y][x];
        }
        require(fwrite(row, 1, width, file) == (size_t)width);
    }
}

/* MB7 has not started. The encoder's reconstructed first row of macroblocks
 * and the open CAVLC slice still belong to frame 2. */
static __attribute__((noinline, cold, noreturn)) void
write_result(void)
{
    const Slice *slice = img->currentSlice;
    const Bitstream *stream = slice->partArr[0].bitstream;
    const int bits = written_bits(stream);
    const int bytes = (bits + 7) / 8;
    require(first_visit == RoiFrame * MbCount + 1 &&
            visits == first_visit + NextMb &&
            img->current_mb_nr == NextMb - 1);
    require(slice->start_mb_nr == FirstMb && slice->num_mb == NextMb &&
            slice->max_part_nr == 1 && bits > header_bits);
    require(input->symbol_mode == UVLC && input->partition_mode == PAR_DP_1 &&
            input->slice_mode == NO_SLICES &&
            !active_pps->num_slice_groups_minus1);
    require(img->type == P_SLICE && !img->MbaffFrameFlag &&
            img->bitdepth_luma == 8 && img->bitdepth_chroma == 8 &&
            img->mb_cr_size_x == 8 && img->mb_cr_size_y == 8 &&
            enc_picture->size_x == Width && enc_picture->size_y == Height &&
            enc_picture->size_x_cr == Width / 2 &&
            enc_picture->size_y_cr == Height / 2);

    FILE *raw = fopen("heldout-output.bin", "wb");
    require(raw != NULL);
    write_plane(raw, enc_picture->imgY, NextMb * 16, 16);
    for (int uv = 0; uv < 2; ++uv) {
        write_plane(raw, enc_picture->imgUV[uv], NextMb * 8, 8);
    }
    require(fwrite(stream->streamBuffer, 1, stream->byte_pos, raw) ==
            (size_t)stream->byte_pos);
    if (stream->bits_to_go < 8) {
        unsigned char tail =
            (unsigned char)(stream->byte_buf << stream->bits_to_go);
        require(fwrite(&tail, 1, 1, raw) == 1);
    }
    require(!fclose(raw));

    FILE *meta = fopen("heldout-meta.txt", "w");
    require(meta != NULL);
    require(fprintf(meta,
                    "frame %d\nfirst_mb %d\nnext_mb %d\n"
                    "begin_visit %u\nend_visit %u\nwidth %d\nheight %d\n"
                    "luma_bytes %d\nchroma_bytes %d\n"
                    "header_bits %d\nbitstream_bits %d\nbitstream_bytes %d\n"
                    "pending_skips %d\n",
                    img->number, FirstMb, NextMb, first_visit, visits, Width,
                    Height, NextMb * 16 * 16, 2 * NextMb * 8 * 8, header_bits,
                    bits, bytes, img->cod_counter) > 0 &&
            !fclose(meta));
    exit(0);
}

/* Both endpoints retire the first instruction of this same function.
 * Capture byte/bit counts in memory and defer all output until the end. */
__attribute__((noinline)) void
heldout_mb_boundary(int mb_addr, int mb_field)
{
    ++visits;
    if (img->number == RoiFrame) {
        if (mb_addr == FirstMb) {
            require(!mb_field && !first_visit);
            first_visit = visits;
            header_bits =
                written_bits(img->currentSlice->partArr[0].bitstream);
        }
        require(first_visit && visits - first_visit == (unsigned)mb_addr);
        if (mb_addr == NextMb) {
            write_result();
        }
    }
    start_macroblock(mb_addr, mb_field);
}
