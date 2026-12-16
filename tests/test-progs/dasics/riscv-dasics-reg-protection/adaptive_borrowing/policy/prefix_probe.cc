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
using o3::DynInstPtr;
FILE *output = nullptr;
FILE *borrowers = nullptr;
ProbeManager *manager = nullptr;
uint64_t events = 0;

template <bool retired>
void
record(const DynInstPtr &inst)
{
    if (retired && std::invoke(&o3::DynInst::isDasicsSaveBorrower, *inst)) {
        const auto &reg = inst->flattenedDestIdx(0);
        constexpr char format[] =
            "%" PRIu64 ",%" PRIu64 ",%#" PRIx64 ",%s,%d\n";
        std::fprintf(borrowers, format, uint64_t(curTick()),
                     uint64_t(inst->seqNum),
                     uint64_t(inst->pcState().instAddr()),
                     reg.is(IntRegClass) ? "G" : "F", int(reg.index()));
    }
    const bool save = inst->isDasicsSave();
    if (!save && !inst->isDasicsLoad()) {
        return;
    }
    const auto &reg = save ? inst->srcRegIdx(0) : inst->destRegIdx(0);
    std::fprintf(output,
                 "%" PRIu64 ",%s,%s,%s,%d,%" PRIu64 ",%" PRIu64 ",%#" PRIx64
                 "\n",
                 uint64_t(curTick()), retired ? "retire" : "inject",
                 save ? "SAVE" : "LOAD", reg.is(IntRegClass) ? "G" : "F",
                 int(reg.index()), uint64_t(inst->seqNum),
                 uint64_t(std::invoke(&o3::DynInst::dasicsPrefixOwner, *inst)),
                 uint64_t(inst->pcState().instAddr()));
    ++events;
}
ProbeListenerArgFunc<DynInstPtr> renameListener("prefix-events-rename",
                                                record<false>);
ProbeListenerArgFunc<DynInstPtr> commitListener("prefix-events-commit",
                                                record<true>);
} // namespace

extern "C" int
install_prefix(const char *path, const char *owner_path)
{
    if (manager) {
        return 1;
    }
    auto *cpu = gem5::SimObject::find("system.cpu");
    if (!cpu) {
        return 2;
    }
    output = std::fopen(path, "w");
    borrowers = std::fopen(owner_path, "w");
    if (!output || !borrowers) {
        return 3;
    }
    manager = cpu->getProbeManager();
    if (!manager->addListener("Rename", renameListener) ||
        !manager->addListener("Commit", commitListener)) {
        return 4;
    }
    std::fprintf(borrowers, "tick,sn,pc,bank,dest\n");
    std::fprintf(output, "tick,stage,kind,bank,arch,sn,owner,pc\n");
    return 0;
}

extern "C" uint64_t
snapshot_prefix()
{
    std::fflush(output);
    std::fflush(borrowers);
    return events;
}
