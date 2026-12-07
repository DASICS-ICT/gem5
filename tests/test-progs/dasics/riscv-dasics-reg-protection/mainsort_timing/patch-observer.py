# SPDX-License-Identifier: BSD-3-Clause
import shutil
import sys
from pathlib import Path

src = Path(sys.argv[1]) / "src/cpu/o3"
shutil.copy2(
    Path(__file__).with_name("timing-observer.hh"), src / "timing_observer.hh"
)


def edit(file, changes):
    path = src / file
    s = path.read_text()
    for anchor, replace in changes:
        if s.count(anchor) != 1:
            raise ValueError((file, anchor, s.count(anchor)))
        s = s.replace(anchor, replace)
    path.write_text(s)


inc = '#include "debug/O3RegPressure.hh"'
extra = inc + '\n#include "cpu/o3/timing_observer.hh"'
edit(
    "rename.cc",
    [
        (inc, extra),
        (
            "        rename(status_change, tid);",
            """        const auto &q = renameStatus[tid] == Unblocking ? skidBuffer[tid] : insts[tid];
        loanTiming::before(*renameMap[tid], q.empty() ? 0 : q.front()->seqNum, cpu->clockPeriod());
        rename(status_change, tid);""",
        ),
        (
            "Rename::squash(const InstSeqNum &squash_seq_num, ThreadID tid)\n{",
            "Rename::squash(const InstSeqNum &squash_seq_num, ThreadID tid)\n{\n    loanTiming::squash(squash_seq_num);",
        ),
        (
            "        if (!reserved && !renameMap[tid]->canRename(inst)) {",
            """        if (!reserved && !renameMap[tid]->canRename(inst)) {
            if(inst->numDestRegs()==1) {
                for(auto cls : {IntRegClass, FloatRegClass})
                    if(inst->numDestRegs(cls)>renameMap[tid]->numFreeEntries(cls)) loanTiming::reject(inst,cls);
            }""",
        ),
        (
            "                sendToIEW(save, tid);",
            "                loanTiming::inject(inst,save,source->classValue());\n                sendToIEW(save, tid);",
        ),
        (
            "    ppRename->notify(inst);",
            "    loanTiming::rename(inst);\n    ppRename->notify(inst);",
        ),
    ],
)
edit(
    "commit.cc",
    [
        (inc, extra),
        (
            "                ppCommit->notify(head_inst);",
            "                ppCommit->notify(head_inst);\n                loanTiming::retire(head_inst);",
        ),
    ],
)
