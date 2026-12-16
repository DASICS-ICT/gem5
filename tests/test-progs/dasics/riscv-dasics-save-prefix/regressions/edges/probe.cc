// SPDX-License-Identifier: BSD-3-Clause
// Seed otherwise unreachable same-cycle decision and squash inputs on an
// initialized core. Decisions, squash handling, and training use gem5 symbols.
#include <algorithm>
#include <cassert>
#include <cstdio>
#include <iterator>
#include <utility>
#include <vector>

#include "arch/riscv/regs/float.hh"
#include "arch/riscv/regs/int.hh"
#include "cpu/nop_static_inst.hh"
#include "cpu/o3/cpu.hh"
#include "cpu/o3/dyn_inst.hh"
#include "sim/cur_tick.hh"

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

// A captured SAVE can still own a reservation after its candidate is gone.
static bool
hasReservation(PhysRegIdPtr phys)
{
    const auto &bank = core->rename.borrowBanks.at(phys->classValue());
    const auto count = std::count_if(
        bank.bySave.begin(), bank.bySave.end(),
        [phys](const auto &entry) { return entry.second.phys == phys; });
    assert(count <= 1);
    return count == 1;
}

// Both probes use live, unconsumed permits with the same bank-local P.
static std::pair<InstSeqNum, InstSeqNum>
liveTwins()
{
    const auto &deps = core->iew.instQueue.dasicsSaveDeps[0];
    const auto pending = InstructionQueue::SavePermit::Pending;
    assert(deps.size() >= 3);
    for (const auto &[sn, dep] : deps) {
        if (!dep.borrower || dep.permit != pending ||
            sn == deps.rbegin()->first) {
            continue;
        }
        const auto p = dep.borrower->renamedDestIdx(0);
        for (const auto &[older, d] : deps) {
            if (older >= sn || !d.borrower || d.permit != pending) {
                continue;
            }
            const auto other = d.borrower->renamedDestIdx(0);
            if (p->classValue() != other->classValue() &&
                p->index() == other->index()) {
                return {sn, older};
            }
        }
    }
    panic("No simultaneous GPR/FPR SAVE reservations at the sampled tick");
}

// Inject two captures between CPU ticks. No instruction is scheduled
// between them, and this independent simulation exits before the next tick.
extern "C" void
capture_live_twins()
{
    core = findCore();
    auto &iq = core->iew.instQueue;
    auto &deps = iq.dasicsSaveDeps[0];
    auto &sq = core->iew.ldstQueue.thread.at(0)->storeQueue;
    auto &rename = core->rename;
    const auto [young, old] = liveTwins();
    const auto now = curTick();
    const auto before = deps.size();
    const auto olderOwner = deps.at(old).borrower;
    const auto youngerOwner = deps.at(young).borrower;
    const auto pending = InstructionQueue::SavePermit::Pending;

    auto lookup = [&](InstSeqNum sn) -> SQEntry & {
        auto it =
            std::find_if(sq.begin(), sq.end(), [sn](const SQEntry &entry) {
                return entry.valid() && entry.instruction()->seqNum == sn;
            });
        assert(it != sq.end());
        auto &entry = *it;
        const auto &inst = entry.instruction();
        const auto &owner = deps.at(sn).borrower;
        assert(inst->isDasicsSave() && !inst->isSquashed() &&
               inst->sqIt.dereferenceable() && &*inst->sqIt == &entry &&
               inst->dasicsPrefixOwner() == owner->seqNum &&
               owner->dasicsPrefixOwner() == 0 &&
               owner->dasicsBorrowSave() == sn &&
               !owner->dasicsRestoreSave() && owner->waitingForDasicsSave &&
               owner->readyToIssue() && !entry.hasCapturedData() &&
               !entry.holdsBackup());
        const auto p = inst->renamedSrcIdx(0);
        const auto &bank = rename.borrowBanks[p->classValue()];
        const auto &borrow = bank.bySave.at(sn);
        const auto reg = borrow.archReg();
        const auto &candidate = rename.saveCandidate(reg);
        const auto gen = rename.candidateGeneration(reg);
        assert(candidate.state == Rename::CandidateState::Reserved &&
               rename.restoreState[0].readableSavedMapping(reg) == p && gen &&
               gen < sn);
        assert(owner->renamedDestIdx(0) == p && borrow.phys == p &&
               reg == inst->srcRegIdx(0) && reg.getNumPinnedWrites() == 0 &&
               !rename.recoveryInSlot(borrow) && hasReservation(p));
        const RegVal expected =
            (p->is(IntRegClass) ? 0x400 : 0x500) + reg.index();
        assert(core->getReg(p, 0) == expected);
        return entry;
    };
    auto &younger = lookup(young);
    auto &older = lookup(old);
    assert(&younger != &older);
    // Snapshot each SAVE source before either capture detaches its P.
    auto generation = [&](const SQEntry &entry) {
        const auto &reg = entry.instruction()->srcRegIdx(0);
        return rename.candidateGeneration(reg);
    };
    const auto young_gen = generation(younger);
    const auto old_gen = generation(older);
    auto capture = [&](SQEntry &entry, const DynInstPtr &owner,
                       InstSeqNum expected_gen) {
        const auto &save = entry.instruction();
        const auto p = save->renamedSrcIdx(0);
        const auto sn = save->seqNum;
        const auto &bank = rename.borrowBanks[p->classValue()];
        const auto reg = bank.bySave.at(sn).archReg();
        const RegVal bits =
            (reg.is(IntRegClass) ? 0x400 : 0x500) + reg.index();
        const auto &ready = iq.readyInsts[owner->opClass()];
        const auto size = ready.size();
        const auto word = entry.dasicsSaveOperand();
        assert(word == bits && entry.hasCapturedData() &&
               entry.holdsBackup() && entry.capturedDasicsWord() == bits);
        assert(!deps.count(sn) && !owner->waitingForDasicsSave &&
               rename.recoveryInSlot(bank.bySave.at(sn)) &&
               rename.backups[0].at(reg).save == sn && hasReservation(p) &&
               ready.size() == size + 1 && !iq.regScoreboard[p->flatIndex()]);
        const auto &candidate = rename.saveCandidate(reg);
        assert(candidate.state == Rename::CandidateState::ProtectedSlot &&
               !rename.restoreState[0].readableSavedMapping(reg) &&
               rename.candidateGeneration(reg) == expected_gen);
    };
    capture(younger, youngerOwner, young_gen);
    const auto &older_reg = older.instruction()->srcRegIdx(0);
    assert(deps.size() == before - 1 && deps.at(old).permit == pending &&
           olderOwner->waitingForDasicsSave && !older.hasCapturedData() &&
           rename.saveCandidate(older_reg).state ==
               Rename::CandidateState::Reserved &&
           rename.restoreState[0].readableSavedMapping(older_reg) ==
               olderOwner->renamedDestIdx(0));
    capture(older, olderOwner, old_gen);
    assert(generation(younger) == young_gen);

    // Overwrite the reserved destinations in the probe only. A translation
    // retry must still return the original bits without a second wakeup.
    for (auto *entry : {&younger, &older}) {
        const auto &inst = entry->instruction();
        const auto p = inst->renamedSrcIdx(0);
        const auto bits = entry->capturedDasicsWord();
        const auto &owner = entry == &younger ? youngerOwner : olderOwner;
        const auto &ready = iq.readyInsts[owner->opClass()];
        const auto size = ready.size();
        core->setReg(p, ~bits, 0);
        const auto retry = entry->dasicsSaveOperand();
        assert(retry == bits && ready.size() == size && entry->holdsBackup());
    }
    assert(curTick() == now && deps.size() == before - 2);
    std::printf("PASS reverse same-tick captures young=%llu old=%llu "
                "phys_index=%u tick=%llu\n",
                (unsigned long long)young, (unsigned long long)old,
                unsigned(olderOwner->renamedDestIdx(0)->index()),
                (unsigned long long)now);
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
    const auto pending = InstructionQueue::SavePermit::Pending;
    const auto [selected, twin] = liveTwins();
    const auto bank_id =
        deps.at(selected).borrower->renamedDestIdx(0)->classValue();
    const auto owner = deps.at(selected).borrower->seqNum;
    assert(owner == selected + 1);
    assert(CPU::dasicsPrefixOwner(selected) == owner);
    auto &bank = rename.borrowBanks[bank_id];
    assert(bank.bySave.at(selected).borrowerSeqNum(selected) == owner);
    const auto p = bank.bySave.at(selected).phys;
    const auto twin_p = deps.at(twin).borrower->renamedDestIdx(0);
    auto &twin_bank = rename.borrowBanks[twin_p->classValue()];
    const auto source = bank.bySave.at(selected).archReg();
    const auto twin_source = twin_bank.bySave.at(twin).archReg();
    const auto generation = rename.candidateGeneration(source);
    const auto twin_gen = rename.candidateGeneration(twin_source);
    assert(generation && generation < selected && twin_gen && twin_gen < twin);
    assert(generation != twin_gen);
    const auto surviving_owner = deps.at(twin).borrower;
    auto &cleanup = rename.freeingInProgress[0];
    auto count_p = [&]() {
        return std::count(cleanup.begin(), cleanup.end(), p);
    };
    const auto &candidate = rename.saveCandidate(source);
    assert(count_p() == 0 &&
           candidate.state == Rename::CandidateState::Reserved &&
           rename.restoreState[0].readableSavedMapping(source) == p &&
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
    assert(orphan.archReg() == source);
    assert(orphan.borrowerSquashed && !orphan.borrowerSeqNum(selected) &&
           !orphan.saveRetired && hasReservation(p));
    assert(candidate.state == Rename::CandidateState::Reserved &&
           rename.restoreState[0].readableSavedMapping(source) == p &&
           rename.candidateGeneration(source) == generation);
    assert(iq.regScoreboard[p->flatIndex()] && count_p() == 0);

    // The surviving SAVE still transfers recovery even though its owner
    // has been killed. Capture alone must not free its reservation.
    const bool moved = rename.captureDasicsSave(0, selected);
    iq.captureDasicsSave(0, selected);
    assert(moved && rename.recoveryInSlot(orphan));
    assert(candidate.state == Rename::CandidateState::ProtectedSlot &&
           !rename.restoreState[0].readableSavedMapping(source) &&
           rename.candidateGeneration(source) == generation &&
           hasReservation(p) && count_p() == 0);
    assert(!deps.count(selected) && deps.at(twin).permit == pending);
    rename.retireDasicsSave(0, selected);
    iq.retireDasicsSave(0, selected);
    assert(!bank.bySave.count(selected) && !hasReservation(p) &&
           candidate.state == Rename::CandidateState::ProtectedSlot &&
           count_p() == 1);
    assert(rename.candidateGeneration(source) == generation &&
           rename.candidateGeneration(twin_source) == twin_gen);
    assert(
        hasReservation(twin_p) && twin_bank.bySave.at(twin).phys == twin_p &&
        twin_bank.bySave.at(twin).borrowerSeqNum(twin) ==
            surviving_owner->seqNum &&
        rename.saveCandidate(twin_source).state ==
            Rename::CandidateState::Reserved &&
        rename.restoreState[0].readableSavedMapping(twin_source) == twin_p &&
        !iq.regScoreboard[twin_p->flatIndex()]);
    assert(deps.at(twin).borrower == surviving_owner &&
           surviving_owner->waitingForDasicsSave &&
           deps.at(twin).permit == pending);
    std::printf("PASS injected pre-retirement boundary save=%llu owner=%llu "
                "retained_cross_bank_save=%llu phys_index=%u older_iq=%zu\n",
                (unsigned long long)selected, (unsigned long long)owner,
                (unsigned long long)twin, unsigned(p->index()), deps.size());
}
