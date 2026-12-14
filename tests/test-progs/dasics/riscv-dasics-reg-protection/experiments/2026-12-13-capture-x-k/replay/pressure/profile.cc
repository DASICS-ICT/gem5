// SPDX-License-Identifier: BSD-3-Clause

#include <algorithm>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <string>
#include <vector>

#include "base/debug.hh"
#include "cpu/o3/cpu.hh"
#include "cpu/o3/dyn_inst.hh"
#include "sim/cur_tick.hh"
#include "sim/probe/probe.hh"
#include "sim/sim_object.hh"

namespace
{
using namespace gem5;
using o3::DynInstPtr;
FILE *output = nullptr;
std::map<Addr, std::vector<std::string>> markers;
Addr firstMarker = MaxAddr;
Addr lastMarker = 0;
#include "observe.inc"
void
record(const DynInstPtr &inst, const char *kind, InstSeqNum owner = 0,
       const char *bank = "", int arch = -1, int phys = -1, Addr addr = 0,
       const char *label = "")
{
    std::fprintf(output,
                 "%" PRIu64 ",%" PRIu64 ",%#" PRIx64 ",%s,%" PRIu64
                 ",%s,%d,%d,%#" PRIx64 ",%s\n",
                 uint64_t(curTick()), uint64_t(inst->seqNum),
                 uint64_t(inst->pcState().instAddr()), kind, uint64_t(owner),
                 bank, arch, phys, uint64_t(addr), label);
}
void
observe(const DynInstPtr &inst)
{
    onRetire(inst);
    const Addr pc = inst->pcState().instAddr();
    const bool save = inst->isDasicsSave();
    if (save || inst->isDasicsLoad()) {
        panic_if(!inst->effAddrValid(),
                 "A retired context access lacks its effective address");
        const RegId reg = save ? inst->srcRegIdx(0) : inst->destRegIdx(0);
        const auto phys =
            save ? inst->renamedSrcIdx(0) : inst->renamedDestIdx(0);
        record(inst, save ? "SAVE" : "LOAD", inst->dasicsPrefixOwner,
               reg.is(IntRegClass) ? "G" : "F", reg.index(), phys->index(),
               inst->effAddr);
        return;
    }
    if (pc >= firstMarker && pc <= lastMarker) {
        auto it = markers.find(pc);
        if (it != markers.end()) {
            for (const auto &label : it->second) {
                record(inst, "marker", 0, "", -1, -1, 0, label.c_str());
            }
        }
    }
    if (inst->isDasicsSaveBorrower()) {
        const auto &reg = inst->flattenedDestIdx(0);
        record(inst, "borrower", 0, reg.is(IntRegClass) ? "G" : "F",
               reg.index(), inst->renamedDestIdx(0)->index());
    }
}
ProbeListenerArgFunc<DynInstPtr> listener("budget-extra-commit", observe);
} // namespace
extern "C" int
install_extra(const char *path, const uint64_t *pcs, const char **names,
              size_t size)
{
    auto *cpu = gem5::SimObject::find("system.cpu");
    if (output || !size || !cpu) {
        return 1;
    }
    for (size_t j = 0; j < size; ++j) {
        markers[pcs[j]].emplace_back(names[j]);
        firstMarker = std::min(firstMarker, pcs[j]);
        lastMarker = std::max(lastMarker, pcs[j]);
    }
    output = std::fopen(path, "w");
    if (!output) {
        return 2;
    }
    std::fputs("tick,sn,pc,kind,owner,bank,arch,phys,ea,label\n", output);
    if (int rc = setupProfile(cpu, path)) {
        return rc;
    }
    return cpu->getProbeManager()->addListener("Commit", listener) ? 0 : 3;
}
extern "C" int
flush_extra()
{
    writeMargins();
    if (!stream || !timeline || std::fflush(stream) || std::fflush(timeline)) {
        return 7;
    }
    return !output || std::fflush(output);
}
