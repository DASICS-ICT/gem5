# SPDX-License-Identifier: BSD-3-Clause
"""Install observation points only in the batch-local simulator source copy."""

import shutil
from pathlib import Path

batch = Path(__file__).resolve().parent
src = batch / "screen-source/src/cpu/o3"
shutil.copyfile(batch / "native_screen.hh", src / "native_screen.hh")


def insert(name, anchor, text, *, before=False):
    path = src / name
    code = path.read_text()
    if code.count(anchor) != 1:
        raise ValueError(f"Missing unique screen anchor in {path}: {anchor}")
    path.write_text(
        code.replace(anchor, text + anchor if before else anchor + text)
    )


for unit in ["rename.cc", "commit.cc"]:
    insert(
        unit,
        '#include "debug/O3RegPressure.hh"\n',
        '#include "cpu/o3/native_screen.hh"\n',
    )
insert(
    "rename.cc",
    "        if (!reserved && !renameMap[tid]->canRename(inst)) {\n",
    """            for (int i = 0; i <= CCRegClass; ++i) {
                const auto bank = static_cast<RegClassType>(i);
                const unsigned need = inst->numDestRegs(bank);
                const auto free = renameMap[tid]->numFreeEntries(bank);
                if (need > free)
                    nativeScreen::reject(inst, bank, need, free);
            }
""",
)
insert(
    "rename.cc",
    "        if (TRACING_ON && debug::O3RegPressure &&\n            (flat_dest_regid.is(IntRegClass)",
    """        if ((flat_dest_regid.is(IntRegClass) ||
             flat_dest_regid.is(FloatRegClass)) &&
            rename_result.newPhysReg != rename_result.prevPhysReg) {
            const auto bank = flat_dest_regid.classValue();
            nativeScreen::near(inst, bank, map->numFreeEntries(bank));
        }
""",
    before=True,
)
insert(
    "rename.cc",
    "Rename::squash(const InstSeqNum &squash_seq_num, ThreadID tid)\n{\n",
    "    nativeScreen::squash(squash_seq_num);\n",
)
insert(
    "commit.cc",
    "                ppCommit->notify(head_inst);\n",
    "                nativeScreen::retire(head_inst);\n",
)
