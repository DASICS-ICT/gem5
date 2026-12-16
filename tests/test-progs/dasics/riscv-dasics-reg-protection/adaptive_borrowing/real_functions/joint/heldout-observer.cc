// SPDX-License-Identifier: BSD-3-Clause
#include <algorithm>
#include <cinttypes>
#include <cstdio>
#include <functional>
#include <unordered_set>

#include "cpu/o3/dyn_inst.hh"
#include "sim/cur_tick.hh"
#include "sim/probe/probe.hh"
#include "sim/sim_object.hh"

namespace
{

using namespace gem5;
using o3::DynInstPtr;
FILE *output;
Addr boundary;
uint64_t visits, beginVisit, endVisit;
bool measuring;
std::unordered_set<Addr> markers;
Addr low, high;

void
event(const DynInstPtr &inst, const char *kind, InstSeqNum owner = 0,
      const char *bank = "")
{
    std::fprintf(
        output, "%" PRIu64 ",%" PRIu64 ",%#" PRIx64 ",%s,%" PRIu64 ",%s\n",
        uint64_t(curTick()), uint64_t(inst->seqNum),
        uint64_t(inst->pcState().instAddr()), kind, uint64_t(owner), bank);
}

void
retire(const DynInstPtr &inst)
{
    const Addr pc = inst->pcState().instAddr();
    if (pc == boundary &&
        !std::invoke(&o3::DynInst::dasicsPrefixOwner, *inst)) {
        ++visits;
        if (visits == beginVisit) {
            measuring = true;
            event(inst, "begin");
        } else if (visits == endVisit) {
            event(inst, "end");
            measuring = false;
        } else if (measuring) {
            event(inst, "mb");
        }
        return;
    }
    if (!measuring) {
        return;
    }

    const bool saving = inst->isDasicsSave();
    if (saving || inst->isDasicsLoad()) {
        const auto &reg = saving ? inst->srcRegIdx(0) : inst->destRegIdx(0);
        event(inst, saving ? "SAVE" : "LOAD",
              std::invoke(&o3::DynInst::dasicsPrefixOwner, *inst),
              reg.is(IntRegClass) ? "G" : "F");
        return;
    }
    // Some linker labels share an instruction; emit just one marker per PC.
    if (pc >= low && pc <= high && markers.count(pc)) {
        event(inst, "marker");
    }
    if (std::invoke(&o3::DynInst::isDasicsSaveBorrower, *inst)) {
        const auto &reg = inst->flattenedDestIdx(0);
        event(inst, "borrower", 0, reg.is(IntRegClass) ? "G" : "F");
    }
}

ProbeListenerArgFunc<DynInstPtr> committed("heldout-commit", retire);

} // namespace

extern "C" int
install_heldout_observer(const char *path, const uint64_t *pcs, size_t count,
                         uint64_t atBoundary, uint64_t first, uint64_t last)
{
    using namespace gem5;
    auto *cpu = SimObject::find("system.cpu");
    if (!cpu || output || !count || !atBoundary || !first || last <= first) {
        return 1;
    }
    boundary = atBoundary;
    beginVisit = first;
    endVisit = last;
    markers.insert(pcs, pcs + count);
    low = *std::min_element(pcs, pcs + count);
    high = *std::max_element(pcs, pcs + count);
    output = std::fopen(path, "w");
    if (!output) {
        return 2;
    }
    std::fputs("tick,sn,pc,kind,owner,bank\n", output);
    return cpu->getProbeManager()->addListener("Commit", committed) ? 0 : 3;
}

extern "C" int
flush_heldout_observer()
{
    return !output || std::fflush(output) || visits != endVisit || measuring;
}
