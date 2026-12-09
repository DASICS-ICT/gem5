// SPDX-License-Identifier: BSD-3-Clause
#ifndef __CPU_O3_INT_LOAN_BUDGET_HH__
#define __CPU_O3_INT_LOAN_BUDGET_HH__

#include <cassert>
#include <cstdint>

namespace gem5::o3
{

// One integer PROREG retires one generation. A speculative CFG or LEAVE
// cannot replace it. The existing pendingBorrow holds the sole reservation.
struct IntLoanBudget
{
    uint64_t generation = 0;
    unsigned charged = 0;
    bool reportedBlocked = false;

    void
    enter(uint64_t gen)
    {
        assert(gen);
        if (gen != generation) {
            generation = gen;
            charged = 0;
            reportedBlocked = false;
        }
    }

    bool
    allows(uint64_t gen, int limit) const
    {
        assert(gen && gen == generation);
        return limit < 0 || charged < static_cast<unsigned>(limit);
    }

    void
    charge(uint64_t gen, int limit)
    {
        assert(allows(gen, limit));
        ++charged;
    }
};

} // namespace gem5::o3

#endif
