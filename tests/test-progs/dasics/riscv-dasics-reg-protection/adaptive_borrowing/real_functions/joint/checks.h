/* SPDX-License-Identifier: BSD-3-Clause */
#ifndef DASICS_H264_JOINT_CHECKS_H
#define DASICS_H264_JOINT_CHECKS_H

#include <stddef.h>

enum JointFunction
{
    JointSetup = 1,
    JointChroma = 2
};

void joint_begin(enum JointFunction, int frame, const int *metadata,
                 size_t metadata_words, size_t result_words);
void joint_words(const int *data, size_t count);
void joint_complete(enum JointFunction);

#endif
