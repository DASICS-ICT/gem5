// SPDX-License-Identifier: BSD-3-Clause
#include <array>
#include <cassert>
#include <cstdio>

#include "int_loan_budget.hh"

int
main()
{
    constexpr uint64_t g1 = 101, g2 = 163;
    for (int limit : std::array{-1, 0, 1, 2, 4}) {
        gem5::o3::IntLoanBudget budget;
        budget.enter(g1);
        const int to_charge = limit < 0 ? 31 : limit;
        for (int i = 0; i < to_charge; ++i) {
            assert(budget.allows(g1, limit));
            // Eligibility/retry has no charge. A canceled reservation never
            // calls charge(); the owning prefix is checked by the guest test.
            assert(budget.allows(g1, limit));
            assert(budget.charged == static_cast<unsigned>(i));
            budget.charge(g1, limit);
            budget.enter(g1); // Further mappings from the same PROREG.
            assert(budget.charged == static_cast<unsigned>(i + 1));
        }
        assert(budget.allows(g1, limit) == (limit < 0));
        budget.reportedBlocked = true;
        budget.enter(g1);
        assert(budget.reportedBlocked &&
               budget.charged == static_cast<unsigned>(to_charge));
        budget.enter(g2);
        assert(!budget.reportedBlocked && budget.charged == 0);
        assert(budget.allows(g2, limit) == (limit != 0));
        if (limit != 0) {
            budget.charge(g2, limit);
            assert(budget.charged == 1);
        }
        std::printf("PASS K=%d: eligibility probes, commit count, generation "
                    "rollover\n",
                    limit);
    }
}
