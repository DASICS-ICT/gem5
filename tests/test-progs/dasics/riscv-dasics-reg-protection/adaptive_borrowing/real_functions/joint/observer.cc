// SPDX-License-Identifier: BSD-3-Clause

#include <algorithm>
#include <array>
#include <cinttypes>
#include <cstdio>
#include <functional>
#include <unordered_set>

#include "base/debug.hh"
#include "cpu/o3/dyn_inst.hh"
#include "sim/cur_tick.hh"
#include "sim/probe/probe.hh"
#include "sim/sim_object.hh"

namespace
{

using namespace gem5;
using o3::DynInstPtr;
FILE *events = nullptr;
debug::Flag *renameFlag = nullptr;
InstSeqNum traceThrough = 0;
std::array<Addr, 4> policyPCs{};
std::unordered_set<Addr> markerPCs;
Addr firstMarker = MaxAddr;
Addr lastMarker = 0;

void
record(const DynInstPtr &inst, const char *stage, const char *kind,
       InstSeqNum owner = 0, const char *bank = "")
{
    std::fprintf(
        events, "%" PRIu64 ",%s,%" PRIu64 ",%#" PRIx64 ",%s,%" PRIu64 ",%s\n",
        uint64_t(curTick()), stage, uint64_t(inst->seqNum),
        uint64_t(inst->pcState().instAddr()), kind, uint64_t(owner), bank);
}

void
fetch(const DynInstPtr &inst)
{
    const Addr pc = inst->pcState().instAddr();
    if (std::find(policyPCs.begin(), policyPCs.end(), pc) != policyPCs.end()) {
        // Capture the permission and actual state transitions printed inside
        // Rename. Squashed fetches expire as newer sequence numbers reach it.
        renameFlag->enable();
        traceThrough = inst->seqNum;
    }
}

template <bool committed>
void
observe(const DynInstPtr &inst)
{
    const char *stage = committed ? "retire" : "rename";
    const bool save = inst->isDasicsSave();
    if (save || inst->isDasicsLoad()) {
        const auto &reg = save ? inst->srcRegIdx(0) : inst->destRegIdx(0);
        record(inst, stage, save ? "SAVE" : "LOAD",
               std::invoke(&o3::DynInst::dasicsPrefixOwner, *inst),
               reg.is(IntRegClass) ? "G" : "F");
        return;
    }

    const Addr pc = inst->pcState().instAddr();
    if (pc >= firstMarker && pc <= lastMarker && markerPCs.count(pc)) {
        record(inst, stage, "marker");
    }
    if (committed && std::invoke(&o3::DynInst::isDasicsSaveBorrower, *inst)) {
        const auto &reg = inst->flattenedDestIdx(0);
        record(inst, stage, "borrower", 0, reg.is(IntRegClass) ? "G" : "F");
    }
    if (!committed && traceThrough && inst->seqNum >= traceThrough) {
        renameFlag->disable();
        traceThrough = 0;
    }
}

ProbeListenerArgFunc<DynInstPtr> fetched("joint-fetched", fetch);
ProbeListenerArgFunc<DynInstPtr> renamed("joint-renamed", observe<false>);
ProbeListenerArgFunc<DynInstPtr> retired("joint-retired", observe<true>);

} // anonymous namespace

extern "C" int
install_joint_observer(const char *path, const uint64_t *markers, size_t count,
                       const uint64_t *policy)
{
    using namespace gem5;
    auto *cpu = SimObject::find("system.cpu");
    renameFlag = debug::findFlag("Rename");
    if (!cpu || !renameFlag || events || !count) {
        return 1;
    }
    std::copy_n(policy, policyPCs.size(), policyPCs.begin());
    markerPCs.insert(markers, markers + count);
    firstMarker = *std::min_element(markers, markers + count);
    lastMarker = *std::max_element(markers, markers + count);
    events = std::fopen(path, "w");
    if (!events) {
        return 2;
    }
    std::fputs("tick,stage,sn,pc,kind,owner,bank\n", events);
    auto *manager = cpu->getProbeManager();
    if (!manager->addListener("Fetch", fetched) ||
        !manager->addListener("Rename", renamed) ||
        !manager->addListener("Commit", retired)) {
        return 3;
    }
    return 0;
}

extern "C" int
flush_joint_observer()
{
    return std::fflush(events);
}
