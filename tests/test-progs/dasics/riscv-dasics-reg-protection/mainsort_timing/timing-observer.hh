// SPDX-License-Identifier: BSD-3-Clause
#ifndef __CPU_O3_MAINSORT_TIMING_OBSERVER_HH__
#define __CPU_O3_MAINSORT_TIMING_OBSERVER_HH__

#include <algorithm>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <functional>
#include <map>
#include <sstream>
#include <string>
#include <vector>

#include "cpu/o3/dyn_inst.hh"

namespace gem5::o3::loanTiming
{
// Match the integer format used in the CSV traces.
using U = unsigned long long;
// A shortage follows its dynamic owner through retries until allocation or
// squash.
struct Wait
{
    Tick first, last, free = 0;
    unsigned count = 0;
    RegClassType cls;
};
// Sample the same bank once, on the first Rename tick after SAVE injection.
struct Sample
{
    InstSeqNum save, owner;
    Addr pc;
    Tick inject;
    RegClassType cls;
    bool squashed = false, renamed = false;
};
struct Track
{
    std::map<InstSeqNum, Wait> waits;
    std::vector<Sample> next;
    // An OFF trace keeps this PC only near its measured ON retirement to bound
    // output.
    std::map<Addr, std::vector<Tick>> windows;
    std::map<Addr, U> ordinal;
    U guest = 0, digest = 14695981039346656037ull, previousPC = 0,
      previousTick = 0;
    Addr minpc = MaxAddr, maxpc = 0;
    Tick period = 0;
    bool on = false;
    FILE *stage = nullptr, *alloc = nullptr, *sample = nullptr,
         *saves = nullptr, *meta = nullptr;
    Track()
    {
        const char *dir = std::getenv("TIMING_DIR");
        if (!dir) {
            return;
        }
        auto open = [dir](const char *name, const char *hdr) {
            FILE *f = std::fopen((std::string(dir) + "/" + name).c_str(), "w");
            if (!f) {
                std::abort();
            }
            std::fprintf(f, "%s\n", hdr);
            return f;
        };
        stage = open(
            "stage.csv",
            "guest_ordinal,pc_ordinal,sn,pc,rename_tick,issue_tick,retire_"
            "tick,phys,borrowed,prev_guest_pc,prev_guest_retire_tick");
        alloc = open("alloc.csv",
                     "sn,pc,first_reject_tick,last_reject_tick,rejects,first_"
                     "free_tick,rename_tick,phys,borrowed");
        sample = open("next.csv", "save_sn,owner_sn,pc,inject_tick,sample_"
                                  "tick,bank,free,squashed,renamed,at_head");
        saves = open("saves.csv", "save_sn,owner_sn,pc,retire_tick");
        meta = open("meta.csv", "guest_count,guest_pc_digest,ticks_per_clock");
        const char *input = std::getenv("TIMING_OWNERS");
        if (!input || !std::getenv("TIMING_BORROW")) {
            std::abort();
        }
        on = std::string(std::getenv("TIMING_BORROW")) == "1";
        std::ifstream stream(input);
        std::string row;
        std::getline(stream, row);
        while (std::getline(stream, row)) {
            std::istringstream line(row);
            std::string field;
            std::vector<std::string> values;
            while (std::getline(line, field, ',')) {
                values.push_back(field);
            }
            if (values.size() != 8) {
                std::abort();
            }
            const Addr pc = std::stoull(values[2], nullptr, 0);
            minpc = std::min(minpc, pc);
            maxpc = std::max(maxpc, pc);
            windows[pc].push_back(std::stoull(values[7]));
        }
        if (windows.empty()) {
            std::abort();
        }
    }
    ~Track()
    {
        if (stage) {
            std::fprintf(meta, "%llu,%#llx,%llu\n", guest, digest, U(period));
            for (FILE *f : {stage, alloc, sample, saves, meta}) {
                std::fclose(f);
            }
        }
    }
};
inline Track &
data()
{
    static Track t;
    return t;
}
inline void
reject(const DynInstPtr &inst, RegClassType cls)
{
    auto &t = data();
    if (!t.stage) {
        return;
    }
    auto [it, fresh] =
        t.waits.emplace(inst->seqNum, Wait{curTick(), curTick(), 0, 0, cls});
    ++it->second.count;
    it->second.last = curTick();
}
inline void
inject(const DynInstPtr &owner, const DynInstPtr &save, RegClassType cls)
{
    auto &t = data();
    if (t.stage) {
        t.next.push_back({save->seqNum, owner->seqNum,
                          owner->pcState().instAddr(), curTick(), cls});
    }
}
template <class M>
inline void
before(M &map, InstSeqNum head, Tick period)
{
    auto &t = data();
    if (!t.stage) {
        return;
    }
    t.period = period;
    for (auto &[sn, w] : t.waits) {
        if (!w.free && map.numFreeEntries(w.cls) > 0) {
            w.free = curTick();
        }
    }
    for (const auto &s : t.next) {
        std::fprintf(t.sample, "%llu,%llu,%#llx,%llu,%llu,%u,%u,%d,%d,%d\n",
                     U(s.save), U(s.owner), U(s.pc), U(s.inject), U(curTick()),
                     unsigned(s.cls), map.numFreeEntries(s.cls),
                     int(s.squashed), int(s.renamed), int(s.owner == head));
    }
    t.next.clear();
}
inline void
squash(InstSeqNum boundary)
{
    auto &t = data();
    if (!t.stage) {
        return;
    }
    if (!t.waits.empty()) {
        t.waits.erase(t.waits.upper_bound(boundary), t.waits.end());
    }
    for (auto &s : t.next) {
        if (s.owner > boundary) {
            s.squashed = true;
        }
    }
}
inline void
rename(const DynInstPtr &inst)
{
    auto &t = data();
    if (!t.stage) {
        return;
    }
    for (auto &s : t.next) {
        if (s.owner == inst->seqNum) {
            s.renamed = true;
        }
    }
    if (t.waits.empty()) {
        return;
    }
    auto it = t.waits.find(inst->seqNum);
    if (it == t.waits.end()) {
        return;
    }
    const auto &w = it->second;
    const bool borrowed = std::invoke(&DynInst::isDasicsSaveBorrower, *inst);
    Tick free = w.free;
    if (!borrowed && free == 0) {
        free = curTick();
    }
    const int phys =
        inst->numDestRegs() == 1 ? int(inst->renamedDestIdx(0)->index()) : -1;
    std::fprintf(t.alloc, "%llu,%#llx,%llu,%llu,%u,%llu,%llu,%d,%d\n",
                 U(inst->seqNum), U(inst->pcState().instAddr()), U(w.first),
                 U(w.last), w.count, U(free), U(curTick()), phys,
                 int(borrowed));
    t.waits.erase(it);
}
inline void
retire(const DynInstPtr &inst)
{
    auto &t = data();
    if (!t.stage) {
        return;
    }
    const Addr pc = inst->pcState().instAddr();
    if (inst->isDasicsSave()) {
        std::fprintf(t.saves, "%llu,%llu,%#llx,%llu\n", U(inst->seqNum),
                     U(std::invoke(&DynInst::dasicsPrefixOwner, *inst)), U(pc),
                     U(curTick()));
        return;
    }
    if (inst->isDasicsLoad()) {
        return;
    }
    ++t.guest;
    t.digest = (t.digest ^ U(pc)) * 1099511628211ull;
    if (pc >= t.minpc && pc <= t.maxpc) {
        auto it = t.windows.find(pc);
        if (it != t.windows.end()) {
            auto occurrence = ++t.ordinal[pc];
            const auto near = [&](Tick ref) {
                return curTick() > ref ? curTick() - ref <= 500000000
                                       : ref - curTick() <= 500000000;
            };
            const bool borrowed =
                std::invoke(&DynInst::isDasicsSaveBorrower, *inst);
            if (borrowed || (!t.on && std::any_of(it->second.begin(),
                                                  it->second.end(), near))) {
                if (inst->numDestRegs() != 1 || inst->firstIssue == MaxTick ||
                    inst->renameEndTick < 0) {
                    std::abort();
                }
                std::fprintf(
                    t.stage,
                    "%llu,%llu,%llu,%#llx,%llu,%llu,%llu,%d,%d,%#llx,%llu\n",
                    t.guest, occurrence, U(inst->seqNum), U(pc),
                    U(inst->fetchTick + inst->renameEndTick),
                    U(inst->firstIssue), U(curTick()),
                    int(inst->renamedDestIdx(0)->index()), int(borrowed),
                    t.previousPC, t.previousTick);
            }
        }
    }
    t.previousPC = pc;
    t.previousTick = curTick();
}
} // namespace gem5::o3::loanTiming

#endif // __CPU_O3_MAINSORT_TIMING_OBSERVER_HH__
