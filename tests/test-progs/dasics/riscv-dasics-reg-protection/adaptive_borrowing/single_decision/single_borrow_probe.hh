// SPDX-License-Identifier: BSD-3-Clause
#ifndef __CPU_O3_SINGLE_BORROW_PROBE_HH__
#define __CPU_O3_SINGLE_BORROW_PROBE_HH__

#include <array>
#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <functional>
#include <sstream>
#include <string>

#include "base/logging.hh"
#include "cpu/o3/dyn_inst.hh"
#include "sim/cur_tick.hh"

namespace gem5::o3
{

class SingleBorrowProbe
{
    struct Watch
    {
        InstSeqNum sn = 0;
        bool seen = false;
        bool terminal = false;
        int dest = -1;
        int source = -1;
        int phys = -1;
    };
    std::array<Watch, 4> watches{};
    size_t count = 0;
    InstSeqNum waitOwner = 0;
    Addr pc = 0;
    uint64_t ordinal = 0;
    bool trackRefetch = false;
    FILE *log = nullptr;

    static uint64_t
    parse(const std::string &value)
    {
        size_t used = 0;
        const auto n = std::stoull(value, &used, 0);
        fatal_if(used != value.size(), "Invalid target value '%s'", value);
        return n;
    }

    Watch *
    match(const DynInstPtr &inst)
    {
        if (!log || inst->pcState().instAddr() != pc) {
            return nullptr;
        }
        for (size_t i = 0; i < count; ++i) {
            if (inst->seqNum == watches[i].sn) {
                return &watches[i];
            }
        }
        return nullptr;
    }

    void
    emit(const char *event, InstSeqNum sn, int arch, int savedArch,
         int savedPhys, int destPhys, int free, int borrowed, Tick issue,
         uint64_t pcIndex) const
    {
        std::fprintf(log,
                     "%" PRIu64 ",%s,%" PRIu64 ",%#" PRIx64
                     ",%d,%d,%d,%d,%d,%d,%" PRIu64 ",%" PRIu64 "\n",
                     uint64_t(curTick()), event, uint64_t(sn), uint64_t(pc),
                     arch, savedArch, savedPhys, destPhys, free, borrowed,
                     uint64_t(issue), pcIndex);
        std::fflush(log);
    }

  public:
    SingleBorrowProbe()
    {
        const char *file = std::getenv("DASICS_TARGET_LOG");
        if (!file) {
            return;
        }
        const char *addr = std::getenv("DASICS_TARGET_PC");
        const char *list = std::getenv("DASICS_TARGET_SNS");
        const char *wait = std::getenv("DASICS_WAIT_SN");
        fatal_if(!addr || !list || !wait, "Missing single-decision controls");
        pc = parse(addr);
        waitOwner = parse(wait);
        std::istringstream stream(list);
        std::string token;
        bool found = false;
        while (std::getline(stream, token, ',')) {
            fatal_if(count >= watches.size(),
                     "Too many single-decision targets");
            const InstSeqNum sn = parse(token);
            fatal_if(!sn, "A target cannot have sequence number zero");
            for (size_t i = 0; i < count; ++i) {
                fatal_if(watches[i].sn == sn,
                         "Duplicate single-decision target");
            }
            found |= sn == waitOwner;
            watches[count++].sn = sn;
        }
        fatal_if(!count || (waitOwner && !found),
                 "Unknown intervention target");
        log = std::fopen(file, "w");
        fatal_if(!log, "Cannot open single-decision output %s", file);
        std::fputs("tick,event,sn,pc,arch,candidate_arch,candidate_phys,"
                   "dest_phys,free,borrowed,issue_tick,pc_retirement_index\n",
                   log);
        std::fflush(log);
    }

    bool
    watchesOwner(const DynInstPtr &inst)
    {
        return match(inst) != nullptr;
    }

    // Called only at the point where ordinary x=0 Rename could allocate SAVE.
    bool
    eligible(const DynInstPtr &inst, int source, int phys, int free)
    {
        auto *w = match(inst);
        if (!w) {
            return false;
        }
        fatal_if(w->terminal, "Terminal owner reached a new opportunity");
        w->dest = inst->destRegIdx(0).index();
        emit(w->seen ? "retry" : "eligible", w->sn, w->dest, source, phys, -1,
             free, -1, 0, 0);
        if (!w->seen) {
            w->source = source;
            w->phys = phys;
            w->seen = true;
        }
        return w->sn == waitOwner;
    }

    void
    renamed(const DynInstPtr &inst, int freeBefore)
    {
        auto *w = match(inst);
        if (!w || !w->seen || w->terminal) {
            return;
        }
        emit("rename", w->sn, w->dest, w->source, w->phys,
             inst->renamedDestIdx(0)->index(), freeBefore,
             int(std::invoke(&DynInst::isDasicsSaveBorrower, *inst)), 0, 0);
    }

    void
    squash(InstSeqNum boundary)
    {
        for (size_t i = 0; i < count; ++i) {
            auto &w = watches[i];
            if (w.seen && !w.terminal && w.sn > boundary) {
                emit("squash", w.sn, w.dest, w.source, w.phys, -1, -1, -1, 0,
                     0);
                w.terminal = true;
                trackRefetch = true;
            }
        }
    }

    void
    retired(const DynInstPtr &inst)
    {
        if (!log || inst->pcState().instAddr() != pc ||
            std::invoke(&DynInst::dasicsPrefixOwner, *inst)) {
            return;
        }
        ++ordinal;
        auto *w = match(inst);
        if ((!w || !w->seen || w->terminal) && !trackRefetch) {
            return;
        }
        const bool targeted = w && w->seen && !w->terminal;
        fatal_if(
            inst->numDestRegs() != 1 || inst->firstIssue == Tick(-1),
            "Observed committed PC must be a single issued ALU destination");
        emit(targeted ? "retire" : "refetch_retire", inst->seqNum,
             inst->flattenedDestIdx(0).index(), targeted ? w->source : -1,
             targeted ? w->phys : -1, inst->renamedDestIdx(0)->index(), -1,
             int(std::invoke(&DynInst::isDasicsSaveBorrower, *inst)),
             inst->firstIssue, ordinal);
        if (targeted) {
            w->terminal = true;
        }
    }
};

inline SingleBorrowProbe &
singleBorrowProbe()
{
    static SingleBorrowProbe probe;
    return probe;
}

} // namespace gem5::o3
#endif
