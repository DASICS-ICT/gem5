// SPDX-License-Identifier: BSD-3-Clause
/* Commit-only observer for the single-hart H.264 budget experiment. */
#include <array>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <string>

#include "cpu/o3/cpu.hh"
#include "cpu/o3/dyn_inst.hh"
#include "gem5/asm/riscv/dasics_frame.h"
#include "sim/cur_tick.hh"
#include "sim/probe/probe.hh"
#include "sim/sim_object.hh"

namespace
{
using namespace gem5;
using o3::DynInstPtr;

struct Backup
{
    InstSeqNum sn = 0;
    InstSeqNum generation = 0;
    uint64_t call = 0;
    int function = -1;
    bool inRoi = false;
    Addr slot = 0;
    unsigned savedPhys = 0;
};
struct Gate
{
    Addr entry, protect, leave, ret;
};
constexpr const char *Functions[] = {"setup", "chroma"};
std::array<Gate, 2> gates;
uint64_t occurrences[2]{};
int current = -1;
InstSeqNum generation = 0;
constexpr uint32_t SavedMask = (3u << 8) | (0x3ffu << 18);
uint32_t protectedMask = 0;
uint32_t liveMask = 0;
std::array<int, 32> originalPhys{};
std::array<Backup, 32> versions{};
Addr context, boundary;
uint64_t visits, firstVisit, lastVisit;
bool measuring = false, finished = false;
FILE *stream;

void
need(bool ok, const DynInstPtr &inst, const char *reason)
{
    if (!ok) {
        std::fprintf(stderr,
                     "provenance error sn=%" PRIu64 " pc=%#" PRIx64 ": %s\n",
                     uint64_t(inst->seqNum),
                     uint64_t(inst->pcState().instAddr()), reason);
        std::fflush(stream);
        std::abort();
    }
}

void
row(const DynInstPtr &inst, const char *name, const Backup *version = nullptr,
    int arch = -1, int phys = -1, InstSeqNum owner = 0)
{
    const int f = version ? version->function : current;
    const uint64_t call = version   ? version->call
                          : f == -1 ? 0
                                    : occurrences[f];
    std::fprintf(stream,
                 "%" PRIu64 ",%" PRIu64 ",%#" PRIx64 ",%s,%u,%s,%s,"
                 "%" PRIu64 ",%" PRIu64 ",%s,%d,%#" PRIx64 ",%" PRIu64
                 ",%s,%" PRIu64 ",%d\n",
                 uint64_t(curTick()), uint64_t(inst->seqNum),
                 uint64_t(inst->pcState().instAddr()), name,
                 unsigned(inst->threadNumber), measuring ? "roi" : "warmup",
                 f < 0 ? "" : Functions[f], call,
                 uint64_t(version ? version->generation : generation),
                 version ? "G" : "", arch,
                 uint64_t(version ? version->slot : 0),
                 uint64_t(version ? version->sn : 0),
                 version ? (version->inRoi ? "roi" : "warmup") : "",
                 uint64_t(owner), phys);
}

void
snapshot(const DynInstPtr &inst, const char *event)
{
    for (unsigned a = 0; a < versions.size(); ++a) {
        if (liveMask & (uint32_t(1) << a)) {
            row(inst, event, &versions[a], a, versions[a].savedPhys);
        }
    }
}

// Older budget models stored the address in each mapping. Fixed-frame
// models derive the same address from the current thread and register.
Addr
mappingSlot(const auto &inst, const auto &mapping)
{
    if constexpr (requires { mapping.slotAddr; }) {
        return mapping.slotAddr;
    } else {
        return inst->cpu->dasicsContextSlotAddr(inst->threadNumber,
                                                mapping.archReg);
    }
}

void
retire(const DynInstPtr &inst)
{
    if (finished) {
        return;
    }
    const Addr pc = inst->pcState().instAddr();

    const auto owner = std::invoke(&o3::DynInst::dasicsPrefixOwner, *inst);
    if (owner) {
        const bool saving = inst->isDasicsSave();
        need(saving || inst->isDasicsLoad(), inst, "unknown generated prefix");
        const RegId &reg =
            saving ? inst->srcRegIdx(0) : inst->flattenedDestIdx(0);
        need(inst->threadNumber == 0 && reg.is(IntRegClass) &&
                 reg.index() < 32 && inst->effAddrValid() &&
                 inst->effAddr == context + DASICS_CTX_GPR(reg.index()),
             inst, "unexpected retired prefix bank/architecture/slot address");
        const unsigned a = reg.index();
        const uint32_t bit = uint32_t(1) << a;
        auto &v = versions[a];
        if (saving) {
            const int p = inst->renamedSrcIdx(0)->index();
            need(current >= 0 && generation && (protectedMask & bit) &&
                     !(liveMask & bit) && originalPhys[a] == p,
                 inst, "SAVE did not capture the current PROREG version");
            v = {inst->seqNum, generation,    occurrences[current], current,
                 measuring,    inst->effAddr, unsigned(p)};
            liveMask |= bit;
            row(inst, "save", &v, a, p, owner);
        } else {
            need((liveMask & bit) && !(protectedMask & bit) &&
                     v.slot == inst->effAddr,
                 inst, "LOAD without matching backing version");
            row(inst, "load", &v, a, inst->renamedDestIdx(0)->index(), owner);
            liveMask &= ~bit;
        }
        return;
    }

    if (pc == boundary) {
        ++visits;
        if (visits == firstVisit || visits == lastVisit) {
            need(current == -1 && !generation && !protectedMask, inst,
                 "macroblock boundary split a protected call");
            if (visits == firstVisit) {
                measuring = true;
                row(inst, "begin");
                snapshot(inst, "live_begin");
            } else {
                snapshot(inst, "live_end");
                row(inst, "end");
                finished = true;
                return;
            }
        }
    }

    for (int i = 0; i < 2; ++i) {
        const auto &g = gates[i];
        if (pc == g.entry) {
            need(current == -1 && !generation, inst,
                 "overlapping gate entries");
            current = i;
            ++occurrences[i];
            row(inst, "gate");
        } else if (pc == g.protect) {
            need(current == i && !generation, inst, "unpaired integer PROREG");
            generation = inst->seqNum;
            originalPhys.fill(-1);
            // All s0..s11 belong to this call. A memory-backed mapping carried
            // across a second protection remains the same saved version.
            for (const auto &m : inst->getRegMappingUpdates()) {
                if (!m.archReg.is(IntRegClass)) {
                    continue;
                }
                const unsigned a = m.archReg.index();
                const uint32_t bit = uint32_t(1) << a;
                need((SavedMask & bit) && m.unreadable, inst,
                     "unexpected PROREG mask");
                if (!m.physReg) {
                    need((liveMask & bit) &&
                             versions[a].slot == mappingSlot(inst, m),
                         inst, "unmatched reprotected memory mapping");
                } else {
                    need(!(liveMask & bit), inst,
                         "live slot differs from PROREG physical mapping");
                    originalPhys[a] = m.physReg->index();
                }
            }
            protectedMask = SavedMask;
            row(inst, "protect");
        } else if (pc == g.leave) {
            need(current == i && generation, inst,
                 "LEAVE without active generation");
            uint32_t memoryMask = 0;
            for (const auto &m : inst->getRegMappingUpdates()) {
                if (!m.archReg.is(IntRegClass)) {
                    continue;
                }
                const unsigned a = m.archReg.index();
                if (!m.physReg) {
                    const uint32_t bit = uint32_t(1) << a;
                    need((liveMask & bit) &&
                             versions[a].slot == mappingSlot(inst, m),
                         inst, "LEAVE restored unexpected memory mapping");
                    memoryMask |= bit;
                }
            }
            need(memoryMask == (liveMask & protectedMask), inst,
                 "LEAVE slot mask mismatch");
            row(inst, "leave");
            protectedMask = 0;
            generation = 0;
        } else if (pc == g.ret) {
            need(current == i && !generation && !protectedMask, inst,
                 "unmatched gate return");
            row(inst, "gate_ret");
            current = -1;
        }
    }

    if (!liveMask || protectedMask) {
        return;
    }
    // Only an unprotected architectural write discards A's pending backup.
    // B may write the same register many times while its old value is held.
    for (int i = 0; i < inst->numDestRegs(); ++i) {
        const auto &dest = inst->flattenedDestIdx(i);
        if (!dest.is(IntRegClass) || dest.index() >= 32) {
            continue;
        }
        const unsigned a = dest.index();
        const uint32_t bit = uint32_t(1) << a;
        if (liveMask & bit) {
            need(!inst->prevDestIdx(i), inst,
                 "ordinary overwrite did not replace memory mapping");
            row(inst, "overwrite", &versions[a], a,
                inst->renamedDestIdx(i)->index());
            liveMask &= ~bit;
        }
    }
}

ProbeListenerArgFunc<DynInstPtr> listener("budget-provenance", retire);
} // namespace

extern "C" int
install_provenance(const char *path, const uint64_t *markers, uint64_t frame,
                   uint64_t boundary_pc, uint64_t begin, uint64_t end)
{
    using namespace gem5;
    auto *cpu = SimObject::find("system.cpu");
    if (!cpu || !frame || !boundary_pc || !begin || end <= begin || stream) {
        return 1;
    }
    context = frame;
    boundary = boundary_pc;
    firstVisit = begin;
    lastVisit = end;
    for (unsigned i = 0; i < 2; ++i) {
        gates[i] = {markers[4 * i], markers[4 * i + 1], markers[4 * i + 2],
                    markers[4 * i + 3]};
    }
    stream = std::fopen(path, "w");
    if (!stream) {
        return 2;
    }
    std::fputs("tick,sn,pc,event,tid,phase,function,call,generation,bank,arch,"
               "slot,origin_sn,origin_phase,owner,phys\n",
               stream);
    return cpu->getProbeManager()->addListener("Commit", listener) ? 0 : 3;
}

extern "C" int
flush_provenance()
{
    return !stream || std::fflush(stream) || !finished;
}
