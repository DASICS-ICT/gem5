// SPDX-License-Identifier: BSD-3-Clause
#ifndef __CPU_O3_BUDGET_LOG_HH__
#define __CPU_O3_BUDGET_LOG_HH__

#include <cinttypes>
#include <cstdio>
#include <cstdlib>

#include "base/logging.hh"
#include "sim/cur_tick.hh"

namespace gem5::o3
{

inline FILE *
loanBudgetLog()
{
    static FILE *output = []() -> FILE * {
        const char *path = std::getenv("DASICS_BUDGET_EVENTS");
        if (!path || !*path) {
            return nullptr;
        }
        auto *f = std::fopen(path, "w");
        fatal_if(!f, "Cannot open register loan budget log %s", path);
        std::fputs("tick,event,tid,generation,save_sn,owner_sn,pc,arch,phys,"
                   "charged,limit,slot\n",
                   f);
        return f;
    }();
    return output;
}

inline void
recordLoanBudget(const char *event, unsigned tid, uint64_t gen, uint64_t save,
                 uint64_t owner, uint64_t pc, unsigned arch, unsigned phys,
                 unsigned charged, int limit, uint64_t slot = 0)
{
    if (auto *f = loanBudgetLog()) {
        std::fprintf(f,
                     "%" PRIu64 ",%s,%u,%" PRIu64 ",%" PRIu64 ",%" PRIu64
                     ",%#" PRIx64 ",%u,%u,%u,%d,%#" PRIx64 "\n",
                     uint64_t(curTick()), event, tid, gen, save, owner, pc,
                     arch, phys, charged, limit, slot);
    }
}

} // namespace gem5::o3

#endif
