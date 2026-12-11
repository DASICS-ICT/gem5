// SPDX-License-Identifier: BSD-3-Clause
#include <cinttypes>
#include <cstdio>
#include <functional>

#include "cpu/o3/dyn_inst.hh"
#include "sim/cur_tick.hh"
#include "sim/probe/probe.hh"
#include "sim/sim_object.hh"

namespace
{

using namespace gem5;
FILE *borrowerOutput = nullptr;

void
recordBorrower(const o3::DynInstPtr &inst)
{
    if (!std::invoke(&o3::DynInst::isDasicsSaveBorrower, *inst)) {
        return;
    }
    const auto &reg = inst->flattenedDestIdx(0);
    std::fprintf(borrowerOutput,
                 "%" PRIu64 ",%" PRIu64 ",%#" PRIx64 ",%s,%d\n",
                 uint64_t(curTick()), uint64_t(inst->seqNum),
                 uint64_t(inst->pcState().instAddr()),
                 reg.is(IntRegClass) ? "G" : "F", int(reg.index()));
}

ProbeListenerArgFunc<o3::DynInstPtr> retiredBorrower("borrower-retire",
                                                     recordBorrower);
} // anonymous namespace

extern "C" bool
install_borrower_observer(const char *path)
{
    auto *cpu = gem5::SimObject::find("system.cpu");
    if (!cpu || borrowerOutput) {
        return false;
    }
    borrowerOutput = std::fopen(path, "w");
    if (!borrowerOutput) {
        return false;
    }
    std::setvbuf(borrowerOutput, nullptr, _IOLBF, 0);
    std::fputs("tick,sn,pc,bank,dest\n", borrowerOutput);
    return cpu->getProbeManager()->addListener("Commit", retiredBorrower);
}
