// SPDX-License-Identifier: BSD-3-Clause
// Seed otherwise unreachable same-cycle decision and squash inputs on an
// initialized core. Decisions, squash handling, and training use gem5 symbols.
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <iterator>
#include <vector>

#include "arch/riscv/regs/float.hh"
#include "arch/riscv/regs/int.hh"
#include "cpu/nop_static_inst.hh"
#include "cpu/o3/cpu.hh"
#include "cpu/o3/dyn_inst.hh"

namespace
{
using namespace gem5;
using namespace gem5::o3;

CPU *core;
std::vector<PhysRegIdPtr> held;
Cycles decisionCycle;

CPU *
findCore()
{
    auto *cpu = dynamic_cast<CPU *>(SimObject::find("system.cpu"));
    assert(cpu);
    return cpu;
}
} // anonymous namespace

extern "C" uint64_t
cpu_period()
{
    return findCore()->clockPeriod();
}

extern "C" void
seed_decisions()
{
    core = findCore();
    assert(core->instList.empty());
    auto &rename = core->rename;
    auto &loans = rename.regLoanPolicies[0];
    assert(loans.pendingSamples.empty() && !loans.waitingOwner);
    assert(loans.integerScore == 2 && loans.floatingScore == 2);
    --loans.integerScore;
    --loans.floatingScore;
    decisionCycle = core->curCycle();
    const auto &pc = core->pcState(0);
    const auto g = RiscvISA::intRegClass[8];
    const auto f = RiscvISA::floatRegClass[8];
    const RegId banks[] = {g, f, f, g, f};
    for (unsigned i = 0; i < 5; ++i) {
        DynInst::Arrays arrays{};
        DynInstPtr owner = new (arrays) DynInst(
            arrays, nopStaticInstPtr, nullptr, pc, pc, 400 + 4 * i, core);
        const auto delay = rename.autoRegLoanDelay(owner, 0, banks[i]);
        assert(delay == 0);
    }
    assert(loans.pendingSamples.size() == 5);
    for (unsigned i = 0; i < 5; ++i) {
        const auto &s = loans.pendingSamples[i];
        assert(s.owner == 400 + 4 * i && s.decisionCycle == decisionCycle &&
               s.bank == banks[i].classValue());
    }
    while (core->freeList.hasFreeRegs(IntRegClass)) {
        held.push_back(core->freeList.getReg(IntRegClass));
    }
    assert(!held.empty() && core->freeList.hasFreeRegs(FloatRegClass));
}

extern "C" void
apply_boundary()
{
    assert(core->curCycle() == decisionCycle + Cycles(1));
    auto &rename = core->rename;
    rename.squash(408, 0);
    const auto &loans = rename.regLoanPolicies[0];
    const auto &samples = loans.pendingSamples;
    assert(samples.size() == 3 && samples[0].owner == 400 &&
           samples[1].owner == 404 && samples[2].owner == 408);
    assert(loans.integerScore == 1 && loans.floatingScore == 1);
}

extern "C" void
check_training()
{
    auto &loans = core->rename.regLoanPolicies[0];
    assert(loans.pendingSamples.empty());
    assert(loans.integerScore == 0 && loans.floatingScore == 3);
    for (auto reg : held) {
        core->freeList.addReg(reg);
    }
    held.clear();
}

// Use a real guest's live reservations for an injected, otherwise artificial
// boundary immediately after a SAVE and before that SAVE's owner.
extern "C" void
split_live_reservations()
{
    core = findCore();
    auto &rename = core->rename;
    auto &iq = core->iew.instQueue;
    auto &deps = iq.dasicsSaveDeps[0];
    assert(deps.size() >= 3);
    InstSeqNum selected = 0, twin = 0;
    RegClassType bank_id = InvalidRegClass;
    for (const auto &[sn, dep] : deps) {
        if (!dep.borrower || dep.retired || sn == deps.rbegin()->first) {
            continue;
        }
        const auto p = dep.borrower->renamedDestIdx(0);
        for (const auto &[older, d] : deps) {
            if (older >= sn || !d.borrower || d.retired) {
                continue;
            }
            const auto other = d.borrower->renamedDestIdx(0);
            if (p->classValue() != other->classValue() &&
                p->index() == other->index()) {
                selected = sn;
                twin = older;
                bank_id = p->classValue();
                break;
            }
        }
        if (selected) {
            break;
        }
    }
    assert(selected && twin);
    const auto owner = deps.at(selected).owner;
    assert(owner == selected + 1);
    auto &bank = rename.borrowBanks[bank_id];
    const auto p = bank.bySave.at(selected).phys;
    const auto twin_p = deps.at(twin).borrower->renamedDestIdx(0);
    auto &twin_bank = rename.borrowBanks[twin_p->classValue()];
    const auto surviving_owner = deps.at(twin).borrower;
    auto &cleanup = rename.freeingInProgress[0];
    auto count_p = [&]() {
        return std::count(cleanup.begin(), cleanup.end(), p);
    };
    assert(count_p() == 0 && p->isReclaimBlocked() &&
           !iq.regScoreboard[p->flatIndex()]);
    const auto older_count = std::distance(deps.begin(), deps.find(selected));

    rename.squash(selected, 0);
    iq.fromCommit->commitInfo[0].squash = true;
    iq.fromCommit->commitInfo[0].doneSeqNum = selected;
    iq.squash(0);
    assert(deps.size() == size_t(older_count) && !deps.count(selected));
    for (const auto &[sn, dep] : deps) {
        assert(sn < selected);
    }
    for (const auto &b : rename.borrowBanks) {
        assert(b.bySave.empty() || b.bySave.rbegin()->first <= selected);
    }
    const auto &orphan = bank.bySave.at(selected);
    assert(!orphan.borrowerSeqNum && !orphan.saveRetired &&
           bank.reserved.at(p->index()) && p->isReclaimBlocked());
    assert(iq.regScoreboard[p->flatIndex()] && count_p() == 0);

    rename.retireDasicsSave(0, selected);
    iq.retireDasicsSave(0, selected);
    assert(!bank.bySave.count(selected) && !bank.reserved.at(p->index()) &&
           !p->isReclaimBlocked() && count_p() == 1);
    assert(twin_bank.reserved.at(twin_p->index()) &&
           twin_bank.bySave.at(twin).phys == twin_p &&
           twin_p->isReclaimBlocked() &&
           !iq.regScoreboard[twin_p->flatIndex()]);
    assert(deps.at(twin).borrower == surviving_owner &&
           surviving_owner->waitingForDasicsSave && !deps.at(twin).retired);
    std::printf("PASS injected pre-retirement boundary save=%llu owner=%llu "
                "retained_cross_bank_save=%llu phys_index=%u older_iq=%zu\n",
                (unsigned long long)selected, (unsigned long long)owner,
                (unsigned long long)twin, unsigned(p->index()), deps.size());
}
