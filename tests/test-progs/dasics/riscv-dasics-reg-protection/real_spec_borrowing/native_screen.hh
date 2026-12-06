// SPDX-License-Identifier: BSD-3-Clause
#ifndef __CPU_O3_NATIVE_SCREEN_HH__
#define __CPU_O3_NATIVE_SCREEN_HH__

#include <cinttypes>
#include <cstdio>
#include <cstdlib>
#include <map>
#include <optional>

#include "cpu/o3/dyn_inst.hh"
#include "sim/cur_tick.hh"

namespace gem5::o3::nativeScreen
{

struct Sample
{
    unsigned need;
    unsigned free;
    RegClassType bank;
};

struct Allocation
{
    std::optional<Sample> rejected;
    std::optional<Sample> nearEmpty;
};

// The screening platform has one hart. Keep speculative samples by SN until
// either Commit confirms their PC or Rename discards the younger records.
inline std::map<InstSeqNum, Allocation> pending;
inline std::map<std::pair<Addr, RegClassType>, unsigned> retiredMinimum;

inline void
emit(const char *event, const DynInstPtr &inst, const Sample &sample)
{
    static FILE *out = [] {
        const char *path = std::getenv("NATIVE_SCREEN_FILE");
        FILE *file = path ? std::fopen(path, "w") : nullptr;
        panic_if(!file, "No output file for native register pressure screen");
        std::setvbuf(file, nullptr, _IOLBF, 0);
        std::fputs("tick,event,sn,pc,bank,dest,need,free,op,opcode\n", file);
        return file;
    }();
    const int dest =
        inst->numDestRegs() == 1 ? int(inst->destRegIdx(0).index()) : -1;
    std::fprintf(out,
                 "%" PRIu64 ",%s,%" PRIu64 ",%#" PRIx64 ",%d,%d,%u,%u,%d,%s\n",
                 uint64_t(curTick()), event, uint64_t(inst->seqNum),
                 uint64_t(inst->pcState().instAddr()), int(sample.bank), dest,
                 sample.need, sample.free, int(inst->opClass()),
                 inst->staticInst->getName().c_str());
}

inline void
reject(const DynInstPtr &inst, RegClassType bank, unsigned need, unsigned free)
{
    const Sample sample{need, free, bank};
    emit("reject", inst, sample);
    pending[inst->seqNum].rejected = sample;
}

inline void
near(const DynInstPtr &inst, RegClassType bank, unsigned free)
{
    if (free > 12) {
        return;
    }
    const auto key = std::make_pair(inst->pcState().instAddr(), bank);
    const auto previous = retiredMinimum.find(key);
    if (previous == retiredMinimum.end() || free < previous->second) {
        pending[inst->seqNum].nearEmpty = Sample{1, free, bank};
    }
}

inline void
retire(const DynInstPtr &inst)
{
    const auto it = pending.find(inst->seqNum);
    if (it == pending.end()) {
        return;
    }
    if (it->second.rejected) {
        emit("retired_reject", inst, *it->second.rejected);
    }
    if (const auto &sample = it->second.nearEmpty) {
        const auto key =
            std::make_pair(inst->pcState().instAddr(), sample->bank);
        const auto previous = retiredMinimum.find(key);
        if (previous == retiredMinimum.end() ||
            sample->free < previous->second) {
            retiredMinimum[key] = sample->free;
            emit("retired_near", inst, *sample);
        }
    }
    pending.erase(it);
}

inline void
squash(InstSeqNum last)
{
    pending.erase(pending.upper_bound(last), pending.end());
}

} // namespace gem5::o3::nativeScreen
#endif // __CPU_O3_NATIVE_SCREEN_HH__
