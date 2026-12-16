/*
 * Copyright (c) 2010-2012, 2014-2019, 2025 Arm Limited
 * Copyright (c) 2013 Advanced Micro Devices, Inc.
 * All rights reserved.
 *
 * The license below extends only to copyright in the software and shall
 * not be construed as granting a license to any other intellectual
 * property including but not limited to intellectual property relating
 * to a hardware implementation of the functionality of the software
 * licensed hereunder.  You may use the software subject to the license
 * terms below provided that you ensure that this notice is replicated
 * unmodified and in its entirety in all distributions of the software,
 * modified or unmodified, in source code or in binary form.
 *
 * Copyright (c) 2004-2006 The Regents of The University of Michigan
 * All rights reserved.
 *
 * Redistribution and use in source and binary forms, with or without
 * modification, are permitted provided that the following conditions are
 * met: redistributions of source code must retain the above copyright
 * notice, this list of conditions and the following disclaimer;
 * redistributions in binary form must reproduce the above copyright
 * notice, this list of conditions and the following disclaimer in the
 * documentation and/or other materials provided with the distribution;
 * neither the name of the copyright holders nor the names of its
 * contributors may be used to endorse or promote products derived from
 * this software without specific prior written permission.
 *
 * THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
 * "AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT
 * LIMITED TO, THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR
 * A PARTICULAR PURPOSE ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT
 * OWNER OR CONTRIBUTORS BE LIABLE FOR ANY DIRECT, INDIRECT, INCIDENTAL,
 * SPECIAL, EXEMPLARY, OR CONSEQUENTIAL DAMAGES (INCLUDING, BUT NOT
 * LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR SERVICES; LOSS OF USE,
 * DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED AND ON ANY
 * THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
 * (INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE
 * OF THIS SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
 */

#include "cpu/o3/rename.hh"

#include <algorithm>
#include <iterator>
#include <list>

#include "base/bitfield.hh"
#include "cpu/o3/cpu.hh"
#include "cpu/o3/dyn_inst.hh"
#include "cpu/o3/limits.hh"
#include "cpu/reg_class.hh"
#include "debug/Activity.hh"
#include "debug/O3RegPressure.hh"
#include "debug/O3RegProgress.hh"
#include "debug/Rename.hh"
#include "params/BaseO3CPU.hh"

namespace gem5
{

namespace o3
{

// clang-format off
std::string Rename::RenameStats::statusStrings[ThreadStatusMax] = {
    "Running",
    "Idle",
    "StartSquash",
    "Squashing",
    "Blocked",
    "Unblocking",
    "SerializeStall",
};

std::string Rename::RenameStats::statusDefinitions[ThreadStatusMax] = {
    "Number of cycles rename is running",
    "Number of cycles rename is idle",
    "Not Used",
    "Number of cycles rename is squashing",
    "Number of cycles rename is blocking",
    "Number of cycles rename is unblocking",
    "Number of cycles rename stalled for serializing inst",
};
// clang-format on

Rename::Rename(CPU *_cpu, const BaseO3CPUParams &params)
    :
#if USE_DASICS
      committedCandidates(params.numThreads),
      dasicsSaveProbe(params.dasicsSaveProbe),
      numBorrowCandidates(params.dasicsNumBorrowCandidates),
#endif
      cpu(_cpu),
      iewToRenameDelay(params.iewToRenameDelay),
      decodeToRenameDelay(params.decodeToRenameDelay),
      commitToRenameDelay(params.commitToRenameDelay),
      renameWidth(params.renameWidth),
      numThreads(params.numThreads),
      stats(_cpu)
{
#if USE_DASICS
    fatal_if(dasicsSaveProbe && numThreads != 1,
             "The DASICS SAVE probe requires a single hardware thread");
    fatal_if(numBorrowCandidates > UnifiedRenameMap::NumDasicsIntSaveRegs,
             "DASICS supports at most %zu borrow candidates",
             size_t(UnifiedRenameMap::NumDasicsIntSaveRegs));
    fatal_if(params.dasicsMaxPendingBorrows.size() != borrowBanks.size(),
             "dasicsMaxPendingBorrows requires two limits (GPR, FPR)");
    for (size_t i = 0; i < borrowBanks.size(); ++i) {
        borrowBanks[i].limit = params.dasicsMaxPendingBorrows[i];
    }
#endif
    if (renameWidth > MaxWidth)
        fatal("renameWidth (%d) is larger than compiled limit (%d),\n"
             "\tincrease MaxWidth in src/cpu/o3/limits.hh\n",
             renameWidth, static_cast<int>(MaxWidth));

    // @todo: Make into a parameter.
    skidBufferMax = (decodeToRenameDelay + 1) * params.decodeWidth;
    for (uint32_t tid = 0; tid < MaxThreads; tid++) {
        renameStatus[tid] = Idle;
        renameMap[tid] = nullptr;
        instsInProgress[tid] = 0;
        loadsInProgress[tid] = 0;
        storesInProgress[tid] = 0;
        freeEntries[tid] = {0, 0, 0, 0};
        emptyROB[tid] = true;
        stalls[tid] = {false, false};
        serializeInst[tid] = nullptr;
        serializeOnNextInst[tid] = false;
    }
}

std::string
Rename::name() const
{
    return cpu->name() + ".rename";
}

Rename::RenameStats::RenameStats(statistics::Group *parent)
    : statistics::Group(parent, "rename"),
      ADD_STAT(status, statistics::units::Cycle::get(),
               "Number of cycles spent in each rename state"),
      ADD_STAT(renamedInsts, statistics::units::Count::get(),
               "Number of instructions processed by rename"),
      ADD_STAT(squashedInsts, statistics::units::Count::get(),
               "Number of squashed instructions processed by rename"),
      ADD_STAT(ROBFullEvents, statistics::units::Count::get(),
               "Number of times rename has blocked due to ROB full"),
      ADD_STAT(IQFullEvents, statistics::units::Count::get(),
               "Number of times rename has blocked due to IQ full"),
      ADD_STAT(LQFullEvents, statistics::units::Count::get(),
               "Number of times rename has blocked due to LQ full"),
      ADD_STAT(SQFullEvents, statistics::units::Count::get(),
               "Number of times rename has blocked due to SQ full"),
      ADD_STAT(fullRegistersEvents, statistics::units::Count::get(),
               "Number of times there has been no free registers"),
      ADD_STAT(regShortageInsts, statistics::units::Count::get(),
               "Dynamic instructions encountering insufficient free physical "
               "registers, including recovery prefixes and squashed paths"),
      ADD_STAT(regShortageCycles, statistics::units::Cycle::get(),
               "Rename cycles observing insufficient free physical registers"),
      ADD_STAT(regStallCycles, statistics::units::Cycle::get(),
               "Rename cycles where a register shortage stopped at least one "
               "thread, including policy waits and SAVE queue stalls"),
      ADD_STAT(renamedOperands, statistics::units::Count::get(),
               "Number of destination operands rename has renamed"),
      ADD_STAT(lookups, statistics::units::Count::get(),
               "Number of register rename lookups that rename has made"),
      ADD_STAT(intLookups, statistics::units::Count::get(),
               "Number of integer rename lookups"),
      ADD_STAT(fpLookups, statistics::units::Count::get(),
               "Number of floating rename lookups"),
      ADD_STAT(vecLookups, statistics::units::Count::get(),
               "Number of vector rename lookups"),
      ADD_STAT(vecPredLookups, statistics::units::Count::get(),
               "Number of vector predicate rename lookups"),
      ADD_STAT(matLookups, statistics::units::Count::get(),
               "Number of matrix rename lookups"),
      ADD_STAT(committedMaps, statistics::units::Count::get(),
               "Number of HB maps that are committed"),
      ADD_STAT(undoneMaps, statistics::units::Count::get(),
               "Number of HB maps that are undone due to squashing"),
      ADD_STAT(serializing, statistics::units::Count::get(),
               "count of serializing insts renamed"),
      ADD_STAT(tempSerializing, statistics::units::Count::get(),
               "count of temporary serializing insts renamed"),
      ADD_STAT(skidInsts, statistics::units::Count::get(),
               "count of insts added to the skid buffer"),
      ADD_STAT(
          intReturned, statistics::units::Count::get(),
          "count of registers freed and written back to integer free list"),
      ADD_STAT(fpReturned, statistics::units::Count::get(),
               "count of registers freed and written back to floating point "
               "free list")

{
    status.init(ThreadStatusMax).flags(statistics::pdf | statistics::nozero);
    for (int i = 0; i < ThreadStatusMax; ++i) {
        status.subname(i, statusStrings[i]);
        status.subdesc(i, statusDefinitions[i]);
    }

    renamedInsts.prereq(renamedInsts);
    squashedInsts.prereq(squashedInsts);

    ROBFullEvents.prereq(ROBFullEvents);
    IQFullEvents.prereq(IQFullEvents);
    LQFullEvents.prereq(LQFullEvents);
    SQFullEvents.prereq(SQFullEvents);
    fullRegistersEvents.prereq(fullRegistersEvents);

    renamedOperands.prereq(renamedOperands);
    lookups.prereq(lookups);
    intLookups.prereq(intLookups);
    fpLookups.prereq(fpLookups);
    vecLookups.prereq(vecLookups);
    vecPredLookups.prereq(vecPredLookups);
    matLookups.prereq(matLookups);

    committedMaps.prereq(committedMaps);
    undoneMaps.prereq(undoneMaps);
    serializing.flags(statistics::total);
    tempSerializing.flags(statistics::total);
    skidInsts.flags(statistics::total);

    intReturned.prereq(intReturned);
    fpReturned.prereq(fpReturned);
}

void
Rename::RenameStats::resetStats()
{
    statistics::Group::resetStats();
    lastShortageOwner = {};
    lastShortageTick = lastStallTick = MaxTick;
}

void
Rename::RenameStats::recordRegShortage(ThreadID tid, InstSeqNum owner)
{
    if (lastShortageOwner[tid] != owner) {
        lastShortageOwner[tid] = owner;
        ++regShortageInsts;
    }
    if (lastShortageTick != curTick()) {
        lastShortageTick = curTick();
        ++regShortageCycles;
    }
}

void
Rename::RenameStats::recordRegStall()
{
    assert(lastShortageTick == curTick());
    if (lastStallTick != curTick()) {
        lastStallTick = curTick();
        ++regStallCycles;
    }
}

void
Rename::regProbePoints()
{
    ppRename = new ProbePointArg<DynInstPtr>(
            cpu->getProbeManager(), "Rename");
    ppSquashInRename = new ProbePointArg<SeqNumRegPair>(cpu->getProbeManager(),
                                                        "SquashInRename");
}

void
Rename::setTimeBuffer(TimeBuffer<TimeStruct> *tb_ptr)
{
    timeBuffer = tb_ptr;

    // Setup wire to read information from time buffer, from IEW stage.
    fromIEW = timeBuffer->getWire(-iewToRenameDelay);

    // Setup wire to read infromation from time buffer, from commit stage.
    fromCommit = timeBuffer->getWire(-commitToRenameDelay);

    // Setup wire to write information to previous stages.
    toDecode = timeBuffer->getWire(0);
}

void
Rename::setRenameQueue(TimeBuffer<RenameStruct> *rq_ptr)
{
    renameQueue = rq_ptr;

    // Setup wire to write information to future stages.
    toIEW = renameQueue->getWire(0);
}

void
Rename::setDecodeQueue(TimeBuffer<DecodeStruct> *dq_ptr)
{
    decodeQueue = dq_ptr;

    // Setup wire to get information from decode.
    fromDecode = decodeQueue->getWire(-decodeToRenameDelay);
}

void
Rename::startupStage()
{
    resetStage();
}

void
Rename::clearStates(ThreadID tid)
{
    stats.lastShortageOwner[tid].reset();
#if USE_DASICS
    regLoanPolicies[tid] = {};
    for (const auto &entry : backups[tid]) {
        assert(entry.second.isRecovered());
    }
    backups[tid].clear();
#endif
    renameStatus[tid] = Idle;

    freeEntries[tid].iqEntries = iew_ptr->instQueue.numFreeEntries(tid);
    freeEntries[tid].lqEntries = iew_ptr->ldstQueue.numFreeLoadEntries(tid);
    freeEntries[tid].sqEntries = iew_ptr->ldstQueue.numFreeStoreEntries(tid);
    freeEntries[tid].robEntries = commit_ptr->numROBFreeEntries(tid);
    emptyROB[tid] = true;

    stalls[tid].iew = false;
    serializeInst[tid] = NULL;

    instsInProgress[tid] = 0;
    loadsInProgress[tid] = 0;
    storesInProgress[tid] = 0;

    serializeOnNextInst[tid] = false;

    // Clear out any of this thread's instructions being sent to IEW.
    for (int i = -cpu->renameQueue.getPast();
         i <= cpu->renameQueue.getFuture(); ++i) {
        RenameStruct& rename_struct = cpu->renameQueue[i];
        removeCommThreadInsts(tid, rename_struct);
    }

    // Clear out any of this thread's instructions being sent to decode.
    for (int i = -cpu->timeBuffer.getPast();
         i <= cpu->timeBuffer.getFuture(); ++i) {
        TimeStruct& time_struct = cpu->timeBuffer[i];
        time_struct.renameInfo[tid] = {};
        time_struct.renameBlock[tid] = false;
        time_struct.renameUnblock[tid] = false;
    }
}

void
Rename::resetStage()
{
    _status = Inactive;

    resumeSerialize = false;

    // Grab the number of free entries directly from the stages.
    for (ThreadID tid = 0; tid < numThreads; tid++) {
        stats.lastShortageOwner[tid].reset();
#if USE_DASICS
        regLoanPolicies[tid] = {};
#endif
        renameStatus[tid] = Idle;

        freeEntries[tid].iqEntries = iew_ptr->instQueue.numFreeEntries(tid);
        freeEntries[tid].lqEntries =
            iew_ptr->ldstQueue.numFreeLoadEntries(tid);
        freeEntries[tid].sqEntries =
            iew_ptr->ldstQueue.numFreeStoreEntries(tid);
        freeEntries[tid].robEntries = commit_ptr->numROBFreeEntries(tid);
        emptyROB[tid] = true;

        stalls[tid].iew = false;
        serializeInst[tid] = NULL;

        instsInProgress[tid] = 0;
        loadsInProgress[tid] = 0;
        storesInProgress[tid] = 0;

        serializeOnNextInst[tid] = false;
    }
}

void
Rename::setActiveThreads(std::list<ThreadID> *at_ptr)
{
    activeThreads = at_ptr;
}


void
Rename::setRenameMap(UnifiedRenameMap::PerThreadUnifiedRenameMap& rm_ptr)
{
    for (ThreadID tid = 0; tid < numThreads; tid++)
        renameMap[tid] = &rm_ptr[tid];
}

void
Rename::setFreeList(UnifiedFreeList *fl_ptr)
{
    freeList = fl_ptr;
}

void
Rename::setScoreboard(Scoreboard *_scoreboard)
{
    scoreboard = _scoreboard;
}

bool
Rename::isDrained() const
{
#if USE_DASICS
    if (oldestBorrow(false)) {
        return false;
    }
#endif
    for (ThreadID tid = 0; tid < numThreads; tid++) {
#if USE_DASICS
        if (!regLoanPolicies[tid].history.empty() ||
            regLoanPolicies[tid].waitingOwner ||
            !regLoanPolicies[tid].pendingSamples.empty()) {
            return false;
        }
#endif
        if (instsInProgress[tid] != 0 ||
            !historyBuffer[tid].empty() ||
            !skidBuffer[tid].empty() ||
            !insts[tid].empty() ||
            (renameStatus[tid] != Idle && renameStatus[tid] != Running))
            return false;
    }
    return true;
}

void
Rename::takeOverFrom()
{
    resetStage();
}

void
Rename::drainSanityCheck() const
{
#if USE_DASICS
    assert(!oldestBorrow(false));
#endif
    for (ThreadID tid = 0; tid < numThreads; tid++) {
#if USE_DASICS
        assert(regLoanPolicies[tid].history.empty());
        assert(!regLoanPolicies[tid].waitingOwner);
        assert(regLoanPolicies[tid].pendingSamples.empty());
#endif
        assert(historyBuffer[tid].empty());
        assert(insts[tid].empty());
        assert(skidBuffer[tid].empty());
        assert(instsInProgress[tid] == 0);
    }
}

void
Rename::squash(const InstSeqNum &squash_seq_num, ThreadID tid)
{
    DPRINTF(Rename, "[tid:%i] [squash sn:%llu] Squashing instructions.\n",
        tid,squash_seq_num);

    // Clear the stall signal if rename was blocked or unblocking before.
    // If it still needs to block, the blocking should happen the next
    // cycle and there should be space to hold everything due to the squash.
    if (renameStatus[tid] == Blocked ||
        renameStatus[tid] == Unblocking) {
        toDecode->renameUnblock[tid] = 1;

        resumeSerialize = false;
        serializeInst[tid] = NULL;
    } else if (renameStatus[tid] == SerializeStall) {
        if (serializeInst[tid]->seqNum <= squash_seq_num) {
            DPRINTF(Rename, "[tid:%i] [squash sn:%llu] "
                "Rename will resume serializing after squash\n",
                tid,squash_seq_num);
            resumeSerialize = true;
            assert(serializeInst[tid]);
        } else {
            resumeSerialize = false;
            toDecode->renameUnblock[tid] = 1;

            serializeInst[tid] = NULL;
        }
    } else if (serializeInst[tid] &&
               serializeInst[tid]->seqNum > squash_seq_num) {
        // Handle the case where serializeInst points to an instruction
        // that has been flushed but renameStatus is not SerializeStall.
        // This can happen if the status changed after the serialize
        // instruction was set but before squash occurred.
        DPRINTF(Rename,
                "[tid:%i] [squash sn:%llu] "
                "Clearing flushed serializeInst with seqNum %llu\n",
                tid, squash_seq_num, serializeInst[tid]->seqNum);
        serializeInst[tid] = NULL;
    }

    // Clear serializeOnNextInst to prevent marking flushed instructions
    // as serializing after squash
    serializeOnNextInst[tid] = false;

    // Set the status to Squashing.
    renameStatus[tid] = Squashing;

    // Squash any instructions from decode.
    for (int i=0; i<fromDecode->size; i++) {
        if (fromDecode->insts[i]->threadNumber == tid &&
            fromDecode->insts[i]->seqNum > squash_seq_num) {
            fromDecode->insts[i]->setSquashed();
            wroteToTimeBuffer = true;
        }

    }

    // Clear the instruction list and skid buffer in case they have any
    // insts in them.
    insts[tid].clear();

    // Clear the skid buffer in case it has any data in it.
    skidBuffer[tid].clear();

    doSquash(squash_seq_num, tid);
#if USE_DASICS
    auto &loans = regLoanPolicies[tid];
    // Decisions are appended in program order; squash only the younger tail.
    auto &samples = loans.pendingSamples;
    while (!samples.empty() && samples.back().owner > squash_seq_num) {
        const auto &sample = samples.back();
        DPRINTF(O3RegPressure,
                "%s loan-auto-skip tid=%u sn=%llu "
                "reason=squash boundary=%llu\n",
                sample.bank == IntRegClass ? "PRF" : "FPR", tid, sample.owner,
                squash_seq_num);
        samples.pop_back();
    }
    if (loans.waitingOwner > squash_seq_num) {
        DPRINTF(O3RegPressure,
                "loan-wait-squash tid=%u sn=%llu "
                "boundary=%llu\n",
                tid, loans.waitingOwner, squash_seq_num);
        loans.waitingOwner = 0;
    }
    for (auto &bank : borrowBanks) {
        for (auto it = bank.bySave.begin(); it != bank.bySave.end();) {
            auto &borrow = it->second;
            if (it->first > squash_seq_num) {
                assert(!borrow.saveRetired);
                DPRINTF(O3RegPressure,
                        "%s save-cancel tid=%u sn=%llu owner=%llu phys=%u "
                        "gen=%llu boundary=%llu\n",
                        UnifiedRenameMap::dasicsTraceBank(borrow.archReg()),
                        tid, it->first, borrow.borrowerSeqNum(it->first),
                        borrow.phys->index(), borrowGeneration(borrow),
                        squash_seq_num);
                if (recoveryInSlot(borrow)) {
                    freeAbandonedBorrow(tid, it->first, borrow);
                } else {
                    // Only cancellation of SAVE itself makes P lendable again.
                    auto &candidate =
                        reservedCandidate(tid, it->first, borrow);
                    candidate.state = CandidateState::Held;
                }
                it = bank.bySave.erase(it);
                continue;
            }
            if (borrow.borrowerSeqNum(it->first) > squash_seq_num) {
                // The surviving SAVE still needs a retirement record, even
                // if its SQ value already owns recovery for this generation.
                borrow.borrowerSquashed = true;
                if (borrow.saveRetired) {
                    freeAbandonedBorrow(tid, it->first, borrow);
                    it = bank.bySave.erase(it);
                    continue;
                }
            }
            ++it;
        }
    }
#endif
}

void
Rename::tick()
{
    wroteToTimeBuffer = false;

    blockThisCycle = false;

    bool status_change = false;

    toIEWIndex = 0;

    sortInsts();

    // Check stall and squash signals.
    for (ThreadID tid : *activeThreads) {
        DPRINTF(Rename, "Processing [tid:%i]\n", tid);

#if USE_DASICS
        for (const auto save_sn :
             fromCommit->commitInfo[tid].dasicsRetiredSaves) {
            retireDasicsSave(tid, save_sn);
        }
#endif
        status_change = checkSignalsAndUpdate(tid) || status_change;

#if USE_DASICS
        // Sample after squash/reclaims and before this cycle's allocations.
        auto &loans = regLoanPolicies[tid];
        auto samples = std::exchange(loans.pendingSamples, {});
        std::array<unsigned, 2> free_by_bank{};
        if (!samples.empty()) {
            free_by_bank = {renameMap[tid]->numFreeEntries(IntRegClass),
                            renameMap[tid]->numFreeEntries(FloatRegClass)};
        }
#endif
        rename(status_change, tid);
#if USE_DASICS
        // Publish after Rename so a simultaneous decision reads the old score.
        for (const auto &sample : samples) {
            const bool floating = sample.bank == FloatRegClass;
            const char *bank = floating ? "FPR" : "PRF";
            if (cpu->curCycle() == sample.decisionCycle + Cycles(1)) {
                auto &score = loans.scoreFor(sample.bank);
                const unsigned free = free_by_bank[floating];
                const unsigned before = score;
                if (free) {
                    ++score;
                } else {
                    --score;
                }
                DPRINTF(O3RegPressure,
                        "%s loan-auto-train tid=%u sn=%llu "
                        "free=%u before=%u after=%u\n",
                        bank, tid, sample.owner, free, before,
                        static_cast<unsigned>(score));
            } else {
                // A suspended thread can miss its next-cycle observation.
                DPRINTF(O3RegPressure,
                        "%s loan-auto-skip tid=%u sn=%llu "
                        "reason=missed\n",
                        bank, tid, sample.owner);
            }
        }
#endif
    }

    if (status_change) {
        updateStatus();
    }

    if (wroteToTimeBuffer) {
        DPRINTF(Activity, "Activity this cycle.\n");
        cpu->activityThisCycle();
    }

    for (ThreadID tid : *activeThreads) {
        // If we committed this cycle then doneSeqNum will be > 0
        if (fromCommit->commitInfo[tid].doneSeqNum != 0 &&
            !fromCommit->commitInfo[tid].squash &&
            renameStatus[tid] != Squashing) {

            removeFromHistory(fromCommit->commitInfo[tid].doneSeqNum,
                                  tid);
        }
    }

    // @todo: make into updateProgress function
    for (ThreadID tid = 0; tid < numThreads; tid++) {
        instsInProgress[tid] -= fromIEW->iewInfo[tid].dispatched;
        loadsInProgress[tid] -= fromIEW->iewInfo[tid].dispatchedToLQ;
        storesInProgress[tid] -= fromIEW->iewInfo[tid].dispatchedToSQ;
        assert(loadsInProgress[tid] >= 0);
        assert(storesInProgress[tid] >= 0);
        assert(instsInProgress[tid] >=0);
    }

}

void
Rename::rename(bool &status_change, ThreadID tid)
{
    // If status is Running or idle,
    //     call renameInsts()
    // If status is Unblocking,
    //     buffer any instructions coming from decode
    //     continue trying to empty skid buffer
    //     check if stall conditions have passed

    if (renameStatus[tid] == Blocked) {
        ++stats.status[Blocked];
    } else if (renameStatus[tid] == Squashing) {
        ++stats.status[Squashing];
    } else if (renameStatus[tid] == SerializeStall) {
        ++stats.status[SerializeStall];
        // If we are currently in SerializeStall and resumeSerialize
        // was set, then that means that we are resuming serializing
        // this cycle.  Tell the previous stages to block.
        if (resumeSerialize) {
            resumeSerialize = false;
            block(tid);
            toDecode->renameUnblock[tid] = false;
        }
    }

    if (renameStatus[tid] == Running ||
        renameStatus[tid] == Idle) {
        DPRINTF(Rename,
                "[tid:%i] "
                "Not blocked, so attempting to run stage.\n",
                tid);

        renameInsts(tid);
    } else if (renameStatus[tid] == Unblocking) {
        renameInsts(tid);

        if (validInsts()) {
            // Add the current inputs to the skid buffer so they can be
            // reprocessed when this stage unblocks.
            skidInsert(tid);
        }

        // If we switched over to blocking, then there's a potential for
        // an overall status change.
        status_change = unblock(tid) || status_change || blockThisCycle;
    }
}

void
Rename::renameInsts(ThreadID tid)
{
    // Instructions can be either in the skid buffer or the queue of
    // instructions coming from decode, depending on the status.
    int insts_available = renameStatus[tid] == Unblocking ?
        skidBuffer[tid].size() : insts[tid].size();

    // Check the decode queue to see if instructions are available.
    // If there are no available instructions to rename, then do nothing.
    if (insts_available == 0) {
        DPRINTF(Rename, "[tid:%i] Nothing to do, breaking out early.\n",
                tid);
        // Should I change status to idle?
        ++stats.status[Idle];
        return;
    } else if (renameStatus[tid] == Unblocking) {
        ++stats.status[Unblocking];
    } else if (renameStatus[tid] == Running) {
        ++stats.status[Running];
    }

    // Will have to do a different calculation for the number of free
    // entries.
    int free_rob_entries = calcFreeROBEntries(tid);
    int free_iq_entries  = calcFreeIQEntries(tid);
    int min_free_entries = free_rob_entries;

    FullSource source = ROB;

    if (free_iq_entries < min_free_entries) {
        min_free_entries = free_iq_entries;
        source = IQ;
    }

    // Check if there's any space left.
    if (min_free_entries <= 0) {
        DPRINTF(Rename,
                "[tid:%i] Blocking due to no free ROB/IQ/ entries.\n"
                "ROB has %i free entries.\n"
                "IQ has %i free entries.\n",
                tid, free_rob_entries, free_iq_entries);

        blockThisCycle = true;

        block(tid);

        incrFullStat(source);

        return;
    } else if (min_free_entries < insts_available) {
        DPRINTF(Rename,
                "[tid:%i] "
                "Will have to block this cycle. "
                "%i insts available, "
                "but only %i insts can be renamed due to ROB/IQ/LSQ limits.\n",
                tid, insts_available, min_free_entries);

        insts_available = min_free_entries;

        blockThisCycle = true;

        incrFullStat(source);
    }

    InstQueue &insts_to_rename = renameStatus[tid] == Unblocking ?
        skidBuffer[tid] : insts[tid];

    DPRINTF(Rename,
            "[tid:%i] "
            "%i available instructions to send iew.\n",
            tid, insts_available);

    DPRINTF(Rename,
            "[tid:%i] "
            "%i insts pipelining from Rename | "
            "%i insts dispatched to IQ last cycle.\n",
            tid, instsInProgress[tid], fromIEW->iewInfo[tid].dispatched);

    // Handle serializing the next instruction if necessary.
    if (serializeOnNextInst[tid]) {
        if (emptyROB[tid] && instsInProgress[tid] == 0) {
            // ROB already empty; no need to serialize.
            serializeOnNextInst[tid] = false;
        } else if (!insts_to_rename.empty()) {
            insts_to_rename.front()->setSerializeBefore();
        }
    }

    int renamed_insts = 0;

    while (insts_available > 0 && toIEWIndex < renameWidth &&
           renamed_insts < min_free_entries) {
        DPRINTF(Rename, "[tid:%i] Sending instructions to IEW.\n", tid);

        assert(!insts_to_rename.empty());

        DynInstPtr inst = insts_to_rename.front();

#if USE_DASICS
        if (const auto mask = dasicsLoadSourceMask(inst, tid)) {
            // Recover before checking the owner's destinations or LSQ entry.
            // The prefix can use the last credit and leave the owner queued.
            const auto &classes = inst->tcBase()->getIsaPtr()->regClasses();
            const auto bit = findLsbSet(mask);
            const auto cls = bit < 32 ? IntRegClass : FloatRegClass;
            const auto source = (*classes.at(cls))[bit % 32];
            const auto free = renameMap[tid]->numFreeEntries(cls);
            if (free == 0) {
                stats.recordRegShortage(tid, inst->seqNum);
                stats.recordRegStall();
                if (GEM5_UNLIKELY(TRACING_ON && debug::O3RegProgress)) {
                    traceRegWait(inst, cls, &source);
                }
                DPRINTF(O3RegPressure,
                        "%s load-wait tid=%u sn=%llu pc=0x%x arch=%u "
                        "addr=%#x dests=%u need=1 free=%u\n",
                        UnifiedRenameMap::dasicsTraceBank(source), tid,
                        inst->seqNum, inst->pcState().instAddr(),
                        source.index(),
                        cpu->dasicsContextSlotAddr(tid, source),
                        inst->numDestRegs(cls), free);
                ++stats.fullRegistersEvents;
                break;
            }
            if (calcFreeLQEntries(tid) <= 0) {
                incrFullStat(LQ);
                break;
            }
            // A serialize-after on the preceding instruction also orders the
            // consumer's recovery read. Include older renames in this cycle.
            if (inst->isSerializeBefore() && !inst->isSerializeHandled() &&
                (!emptyROB[tid] || instsInProgress[tid] || renamed_insts)) {
                break;
            }
            const Addr slot = cpu->dasicsContextSlotAddr(tid, source);

            // Rechecking the speculative RAT on retry omits this source once
            // its LOAD has a physical mapping, even while data is pending.
            const auto load =
                cpu->makeDasicsLoad(inst, source, slot, popCount(mask));
            const auto it = backups[tid].find(source);
            if (it != backups[tid].end() && it->second.needsValue()) {
                load->setDasicsRestoreSave(it->second.save);
                DPRINTF(O3RegPressure,
                        "%s load-backup tid=%u sn=%llu save=%llu addr=%#x\n",
                        UnifiedRenameMap::dasicsTraceBank(source), tid,
                        load->seqNum, it->second.save, slot);
            }
            renameDestRegs(load, tid);
            DPRINTF(O3RegPressure,
                    "%s load-inject tid=%u sn=%llu owner=%llu pc=0x%x "
                    "arch=%u new=%u addr=%#x free=%u\n",
                    UnifiedRenameMap::dasicsTraceBank(source), tid,
                    load->seqNum, inst->seqNum, inst->pcState().instAddr(),
                    source.index(), load->renamedDestIdx(0)->index(), slot,
                    renameMap[tid]->numFreeEntries(cls));
            sendToIEW(load, tid);
            ++renamed_insts;
            continue;
        }
#endif
        //For all kind of instructions, check ROB and IQ first For load
        //instruction, check LQ size and take into account the inflight loads
        //For store instruction, check SQ size and take into account the
        //inflight stores

        if (inst->isLoad()) {
            if (calcFreeLQEntries(tid) <= 0) {
                DPRINTF(Rename, "[tid:%i] Cannot rename due to no free LQ\n",
                        tid);
                source = LQ;
                incrFullStat(source);
                break;
            }
        }

        if (inst->isStore() || inst->isAtomic()) {
            if (calcFreeSQEntries(tid) <= 0) {
                DPRINTF(Rename, "[tid:%i] Cannot rename due to no free SQ\n",
                        tid);
                source = SQ;
                incrFullStat(source);
                break;
            }
        }

        insts_to_rename.pop_front();

        if (renameStatus[tid] == Unblocking) {
            DPRINTF(Rename,
                    "[tid:%i] "
                    "Removing [sn:%llu] PC:%s from rename skidBuffer\n",
                    tid, inst->seqNum, inst->pcState());
        }

        if (inst->isSquashed()) {
            DPRINTF(Rename,
                    "[tid:%i] "
                    "instruction %i with PC %s is squashed, skipping.\n",
                    tid, inst->seqNum, inst->pcState());

            ++stats.squashedInsts;

            // Decrement how many instructions are available.
            --insts_available;

            continue;
        }

        DPRINTF(Rename,
                "[tid:%i] "
                "Processing instruction [sn:%llu] with PC %s.\n",
                tid, inst->seqNum, inst->pcState());

        // Check here to make sure there are enough destination registers
        // to rename to.  Otherwise block.
#if USE_DASICS
        if (inst->staticInst->restoresProtectedRegs() && hasReserved(tid)) {
            // Only the trace needs the identity of the oldest blocker.
            if (TRACING_ON && debug::O3RegPressure) {
                const auto *it = oldestBorrow(true);
                panic_if(!it, "DASICS LEAVE blocked without a pending SAVE");
                const auto &borrow = it->second;
                DPRINTF(O3RegPressure,
                        "%s leave-wait tid=%u sn=%llu "
                        "save=%llu owner=%llu gen=%llu\n",
                        UnifiedRenameMap::dasicsTraceBank(borrow.archReg()),
                        tid, inst->seqNum, it->first,
                        borrow.borrowerSeqNum(it->first),
                        borrowGeneration(borrow));
            }
            insts_to_rename.push_front(inst);
            break;
        }
        const bool reserved = inst->isDasicsSaveBorrower();
#endif
        if (!renameMap[tid]->canRename(inst)) {
            stats.recordRegShortage(tid, inst->seqNum);
            if (TRACING_ON && debug::O3RegPressure) {
                for (auto cls : {IntRegClass, FloatRegClass}) {
                    const auto need = inst->numDestRegs(cls);
                    const auto free = renameMap[tid]->numFreeEntries(cls);
                    if (need > free) {
                        DPRINTF(O3RegPressure,
                                "%s reject tid=%u sn=%llu "
                                "pc=0x%x need=%u free=%u\n",
                                cls == IntRegClass ? "PRF" : "FPR", tid,
                                inst->seqNum, inst->pcState().instAddr(), need,
                                free);
                    }
                }
            }
#if USE_DASICS
            constexpr unsigned dest_idx = DynInst::dasicsBorrowDest;
            const auto source = canBorrowDest(inst)
                                    ? dasicsBorrowSource(inst, tid, dest_idx)
                                    : std::nullopt;
            auto *bank =
                source ? &borrowBanks[source->reg.classValue()] : nullptr;
            const auto &policy = regLoanPolicies[tid].current;
            const uint8_t mode =
                source && policy ? policy->forBank(source->reg.classValue())
                                 : 0;
            if (source && mode == StaticInst::RegLoanPolicy::Off) {
                // Keep the candidate held and use the normal PRF stall below.
                DPRINTF(
                    O3RegPressure,
                    "%s loan-off tid=%u sn=%llu pc=0x%x phys=%u "
                    "gen=%llu free=%u sq_free=%d\n",
                    UnifiedRenameMap::dasicsTraceBank(source->reg), tid,
                    inst->seqNum, inst->pcState().instAddr(),
                    source->phys->index(), candidateGeneration(source->reg),
                    renameMap[tid]->numFreeEntries(source->reg.classValue()),
                    calcFreeSQEntries(tid));
            } else if (bank && bank->full()) {
                DPRINTF(O3RegPressure,
                        "%s loan-cap tid=%u sn=%llu pc=%#x pending=%u "
                        "limit=%u\n",
                        UnifiedRenameMap::dasicsTraceBank(source->reg), tid,
                        inst->seqNum, inst->pcState().instAddr(),
                        static_cast<unsigned>(bank->bySave.size()),
                        bank->limit);
            } else if (source) {
                insts_to_rename.push_front(inst);
                if (calcFreeSQEntries(tid) <= 0) {
                    // Only a shortage needs this extra SQ slot for SAVE.
                    stats.recordRegStall();
                    incrFullStat(SQ);
                    break;
                }
                const uint8_t delay =
                    mode == StaticInst::RegLoanPolicy::Auto
                        ? autoRegLoanDelay(inst, tid, source->reg)
                        : mode;
                if (delay && waitForRegLoan(inst, tid, *source, delay)) {
                    stats.recordRegStall();
                    break;
                }
                const auto &reg = source->reg;
                const auto save = cpu->makeDasicsSave(inst, reg, source->phys);
                inst->setDasicsBorrowSave(save->seqNum);
                save->markSrcRegReady(0);
                bank->reserve(save->seqNum, *source, saveCandidate(reg, tid));
                DPRINTF(O3RegPressure,
                        "%s save-inject tid=%u sn=%llu owner=%llu pc=0x%x "
                        "phys=%u gen=%llu need=%u free=%u\n",
                        UnifiedRenameMap::dasicsTraceBank(reg), tid,
                        save->seqNum, inst->seqNum, inst->pcState().instAddr(),
                        source->phys->index(), candidateGeneration(reg),
                        inst->numDestRegs(reg.classValue()),
                        renameMap[tid]->numFreeEntries(reg.classValue()));
                sendToIEW(save, tid);
                ++renamed_insts;
                // Only SAVE consumed an output credit. The same owner remains
                // first in program order for this or the next rename cycle.
                continue;
            }
            if (GEM5_UNLIKELY(TRACING_ON && debug::O3RegProgress)) {
                traceRegWait(inst, IntRegClass);
                traceRegWait(inst, FloatRegClass);
            }
#endif
            DPRINTF(Rename,
                    "Blocking due to "
                    " lack of free physical registers to rename to.\n");
            stats.recordRegStall();
            blockThisCycle = true;
            insts_to_rename.push_front(inst);
            ++stats.fullRegistersEvents;

            break;
        }

        // If we detect a WaW conflict for MiscRegs, we tag
        // the instruction as SerializeBefore to avoid the conflict
        if (!inst->isSerializeAfter() && inst->numDestRegs(MiscRegClass)) {
            handleMiscRegWaW(inst, tid);
        }

        // Handle serializeAfter/serializeBefore instructions.
        // serializeAfter marks the next instruction as serializeBefore.
        // serializeBefore makes the instruction wait in rename until the ROB
        // is empty.

        // In this model, IPR accesses are serialize before
        // instructions, and store conditionals are serialize after
        // instructions.  This is mainly due to lack of support for
        // out-of-order operations of either of those classes of
        // instructions.
        if (inst->isSerializeBefore() && !inst->isSerializeHandled()) {
            DPRINTF(Rename, "Serialize before instruction encountered.\n");

            if (!inst->isTempSerializeBefore()) {
                stats.serializing++;
                inst->setSerializeHandled();
            } else {
                stats.tempSerializing++;
            }

            // Change status over to SerializeStall so that other stages know
            // what this is blocked on.
            renameStatus[tid] = SerializeStall;

            serializeInst[tid] = inst;

            blockThisCycle = true;

            break;
        } else if ((inst->isStoreConditional() || inst->isSerializeAfter()) &&
                   !inst->isSerializeHandled()) {
            DPRINTF(Rename, "Serialize after instruction encountered.\n");

            stats.serializing++;

            inst->setSerializeHandled();

            serializeAfter(insts_to_rename, tid);
        }

#if USE_DASICS
        auto &loans = regLoanPolicies[tid];
        if (loans.waitingOwner == inst->seqNum) {
            assert(!reserved);
            DPRINTF(O3RegPressure,
                    "loan-wait-ordinary tid=%u sn=%llu "
                    "pc=0x%x\n",
                    tid, inst->seqNum, inst->pcState().instAddr());
            loans.waitingOwner = 0;
        }
        if (!handleDasicsRename(inst, tid)) {
            insts_to_rename.push_front(inst);
            break;
        }
        // IQ can receive the matching capture or retirement before dispatch.
        inst->waitingForDasicsSave = reserved;
#endif
        renameSrcRegs(inst, inst->threadNumber);

        renameDestRegs(inst, inst->threadNumber);

        sendToIEW(inst, tid);
        ++renamed_insts;

        // Decrement how many instructions are available.
        --insts_available;
    }

    instsInProgress[tid] += renamed_insts;
    stats.renamedInsts += renamed_insts;

    // If we wrote to the time buffer, record this.
    if (toIEWIndex) {
        wroteToTimeBuffer = true;
    }

    // Check if there's any instructions left that haven't yet been renamed.
    // If so then block.
    if (insts_available) {
        blockThisCycle = true;
    }

    if (blockThisCycle) {
        block(tid);
        toDecode->renameUnblock[tid] = false;
    }
}

void
Rename::sendToIEW(const DynInstPtr &inst, ThreadID tid)
{
    if (inst->isAtomic() || inst->isStore()) {
        ++storesInProgress[tid];
    } else if (inst->isLoad()) {
        ++loadsInProgress[tid];
    }
    ppRename->notify(inst);
    inst->renameEndTick = curTick() - inst->fetchTick;
    toIEW->insts[toIEWIndex++] = inst;
    ++toIEW->size;
}

void
Rename::skidInsert(ThreadID tid)
{
    DynInstPtr inst = NULL;

    while (!insts[tid].empty()) {
        inst = insts[tid].front();

        insts[tid].pop_front();

        assert(tid == inst->threadNumber);

        DPRINTF(Rename, "[tid:%i] Inserting [sn:%llu] PC: %s into Rename "
                "skidBuffer\n", tid, inst->seqNum, inst->pcState());

        ++stats.skidInsts;

        skidBuffer[tid].push_back(inst);
    }

    if (skidBuffer[tid].size() > skidBufferMax) {
        InstQueue::iterator it;
        warn("Skidbuffer contents:\n");
        for (it = skidBuffer[tid].begin(); it != skidBuffer[tid].end(); it++) {
            warn("[tid:%i] %s [sn:%llu].\n", tid,
                    (*it)->staticInst->disassemble(
                        inst->pcState().instAddr()),
                    (*it)->seqNum);
        }
        panic("Skidbuffer Exceeded Max Size");
    }
}

void
Rename::sortInsts()
{
    int insts_from_decode = fromDecode->size;
    for (int i = 0; i < insts_from_decode; ++i) {
        const DynInstPtr &inst = fromDecode->insts[i];
        insts[inst->threadNumber].push_back(inst);
        inst->renameTick = curTick() - inst->fetchTick;
    }
}

bool
Rename::skidsEmpty()
{
    for (ThreadID tid : *activeThreads) {
        if (!skidBuffer[tid].empty())
            return false;
    }

    return true;
}

void
Rename::updateStatus()
{
    bool any_unblocking = false;

    for (ThreadID tid : *activeThreads) {
        if (renameStatus[tid] == Unblocking) {
            any_unblocking = true;
            break;
        }
    }

    // Rename will have activity if it's unblocking.
    if (any_unblocking) {
        if (_status == Inactive) {
            _status = Active;

            DPRINTF(Activity, "Activating stage.\n");

            cpu->activateStage(CPU::RenameIdx);
        }
    } else {
        // If it's not unblocking, then rename will not have any internal
        // activity.  Switch it to inactive.
        if (_status == Active) {
            _status = Inactive;
            DPRINTF(Activity, "Deactivating stage.\n");

            cpu->deactivateStage(CPU::RenameIdx);
        }
    }
}

bool
Rename::block(ThreadID tid)
{
    DPRINTF(Rename, "[tid:%i] Blocking.\n", tid);

    // Add the current inputs onto the skid buffer, so they can be
    // reprocessed when this stage unblocks.
    skidInsert(tid);

    // Only signal backwards to block if the previous stages do not think
    // rename is already blocked. While Unblocking, decode already believes
    // rename is stalled (skid drain); do not re-assert renameBlock.
    if (renameStatus[tid] != Blocked) {
        if (renameStatus[tid] != Unblocking) {
            toDecode->renameBlock[tid] = true;
            toDecode->renameUnblock[tid] = false;
            wroteToTimeBuffer = true;
        }

        // Rename can not go from SerializeStall to Blocked, otherwise
        // it would not know to complete the serialize stall.
        if (renameStatus[tid] != SerializeStall) {
            // Set status to Blocked.
            renameStatus[tid] = Blocked;
            return true;
        }
    }

    return false;
}

bool
Rename::unblock(ThreadID tid)
{
    DPRINTF(Rename, "[tid:%i] Trying to unblock.\n", tid);

    // Rename is done unblocking if the skid buffer is empty.
    if (skidBuffer[tid].empty() && renameStatus[tid] != SerializeStall) {

        DPRINTF(Rename, "[tid:%i] Done unblocking.\n", tid);

        toDecode->renameUnblock[tid] = true;
        wroteToTimeBuffer = true;

        renameStatus[tid] = Running;
        return true;
    }

    return false;
}

#if USE_DASICS
static inline int
traceLoanPolicy(const std::optional<StaticInst::RegLoanPolicy> &policy)
{
    return policy ? (policy->floatingPoint << 4) | policy->integer : -1;
}
#endif

void
Rename::doSquash(const InstSeqNum &squashed_seq_num, ThreadID tid)
{
#if USE_DASICS
    auto &loans = regLoanPolicies[tid];
    while (!loans.history.empty() &&
           loans.history.front().seqNum > squashed_seq_num) {
        const auto &entry = loans.history.front();
        DPRINTF(Rename,
                "[tid:%i] [sn:%llu] regloan policy undo "
                "old=%d new=%d\n",
                tid, entry.seqNum, traceLoanPolicy(loans.current),
                traceLoanPolicy(entry.previous));
        loans.current = entry.previous;
        loans.history.pop_front();
    }
#endif
    auto &history = historyBuffer[tid];
    // Undo changes youngest first, keeping the record at the squash boundary.
    for (auto hb_it = history.begin();
         hb_it != history.end() && hb_it->instSeqNum > squashed_seq_num;
         hb_it = history.erase(hb_it)) {
        DPRINTF(Rename,
                "[tid:%i] Removing history entry with sequence "
                "number %llu (archReg: %d (%s), newPhysReg: %d, "
                "prevPhysReg: %d).\n",
                tid, hb_it->instSeqNum, hb_it->archReg.index(),
                hb_it->archReg.className(),
                hb_it->newPhysReg ? int(hb_it->newPhysReg->index()) : -1,
                hb_it->prevPhysReg ? int(hb_it->prevPhysReg->index()) : -1);

        ++stats.undoneMaps;
#if USE_DASICS
        const bool borrowed = hb_it->renameKind == RenameKind::Borrow;
        if (hb_it->renameKind == RenameKind::Leave ||
            hb_it->renameKind == RenameKind::Proreg ||
            hb_it->renameKind == RenameKind::Clear) {
            auto &state = restoreState[tid];
            auto &map = *renameMap[tid];
            assert(map.savedMapping(hb_it->archReg) == hb_it->newPhysReg);
            if (hb_it->renameKind == RenameKind::Leave) {
                // Younger changes are undone. The RAT holds the caller's
                // mapping and visibility that LEAVE consumed from this slot.
                state.save(hb_it->archReg, hb_it->newPhysReg,
                           map.isRegUnreadable(hb_it->archReg));
                map.setSavedMapping(hb_it->archReg, hb_it->prevPhysReg);
            } else if (hb_it->renameKind == RenameKind::Proreg) {
                assert(hb_it->prevPhysReg == hb_it->newPhysReg);
                state.undoSave(hb_it->archReg, hb_it->prevPhysReg);
            }

            // CLR only changed visibility. These history entries never
            // allocated a physical register or produced a scoreboard value.
            map.setRegUnreadable(hb_it->archReg, hb_it->prevUnreadable);
            continue;
        }
#endif

        // Undo the rename mapping only if it was really a change.
        // Special regs that are not really renamed (like misc regs
        // and the zero reg) can be recognized because the new mapping
        // is the same as the old one.  While it would be merely a
        // waste of time to update the rename table, we definitely
        // don't want to put these on the free list.
        if (hb_it->newPhysReg != hb_it->prevPhysReg) {
            // Tell the rename map to set the architected register to the
            // previous physical register that it was renamed to.
#if USE_DASICS
            renameMap[tid]->setSavedMapping(hb_it->archReg,
                                            hb_it->prevPhysReg);
            if (hb_it->archReg.is(IntRegClass) ||
                hb_it->archReg.is(FloatRegClass)) {
                // Source reads must use the restored mapping's visibility.
                renameMap[tid]->setRegUnreadable(hb_it->archReg,
                                                 hb_it->prevUnreadable);
            }
            if (hb_it->renameKind == RenameKind::Load) {
                DPRINTF(O3RegPressure,
                        "%s load-undo tid=%u sn=%llu arch=%u "
                        "phys=%u addr=%#x\n",
                        UnifiedRenameMap::dasicsTraceBank(hb_it->archReg), tid,
                        hb_it->instSeqNum, hb_it->archReg.index(),
                        hb_it->newPhysReg->index(),
                        cpu->dasicsContextSlotAddr(tid, hb_it->archReg));
            }
#else
            renameMap[tid]->setEntry(hb_it->archReg, hb_it->prevPhysReg);
#endif

            // The phys regs can still be owned by squashing but
            // executing instructions in IEW at this moment. To avoid
            // ownership hazard in SMT CPU, we delay the freelist update
            // until they are indeed squashed in the commit stage.
#if USE_DASICS
            if (borrowed) {
                const auto &bank = borrowBanks[hb_it->archReg.classValue()];
                const auto save_sn = hb_it->borrowSaveSeqNum();
                const auto &borrow = bank.bySave.at(save_sn);
                assert(hb_it->newPhysReg == borrow.phys &&
                       hb_it->instSeqNum == borrow.borrowerSeqNum(save_sn));
                // Squash checks the protected source before disposing of P.
                hb_it->newPhysReg->setNumPinnedWritesToComplete(0);
                DPRINTF(O3RegPressure,
                        "%s borrow-undo tid=%u sn=%llu arch=%u phys=%u "
                        "restored=%u gen=%llu free=%u\n",
                        UnifiedRenameMap::dasicsTraceBank(hb_it->archReg), tid,
                        hb_it->instSeqNum, hb_it->archReg.index(),
                        hb_it->newPhysReg->index(),
                        hb_it->prevPhysReg->index(), borrowGeneration(borrow),
                        renameMap[tid]->numFreeEntries(
                            hb_it->archReg.classValue()));
            } else
#endif
            {
                freeingInProgress[tid].push_back(hb_it->newPhysReg);
            }
        }

        // mark the speculative register as ready in the scoreboard as
        // the producing instruction is being squashed.
        // This is not necessary for renameable register as the physical
        // register is unreachable until it gets recycled as a new destination
        // register (it will be marked as busy anyway next time it gets used).
        // This is instead required for fixed mapping registers which could
        // be rereferenced as a source registers after the squash
        scoreboard->setReg(hb_it->newPhysReg);

        // Notify potential listeners that the register mapping needs to be
        // removed because the instruction it was mapped to got squashed.
        ppSquashInRename->notify(
            std::make_pair(hb_it->instSeqNum, hb_it->newPhysReg));
    }
}

void
Rename::removeFromHistory(InstSeqNum inst_seq_num, ThreadID tid)
{
#if USE_DASICS
    auto &policy_history = regLoanPolicies[tid].history;
    while (!policy_history.empty() &&
           policy_history.back().seqNum <= inst_seq_num) {
        policy_history.pop_back();
    }
#endif
    auto &history = historyBuffer[tid];
    DPRINTF(Rename,
            "[tid:%i] Removing a committed instruction from the "
            "history buffer %u (size=%i), until [sn:%llu].\n",
            tid, tid, history.size(), inst_seq_num);

    if (history.empty()) {
        DPRINTF(Rename, "[tid:%i] History buffer is empty.\n", tid);
        return;
    } else if (history.back().instSeqNum > inst_seq_num) {
        DPRINTF(Rename,
                "[tid:%i] [sn:%llu] "
                "Old sequence number encountered. "
                "Ensure that a syscall happened recently.\n",
                tid, inst_seq_num);
        return;
    }

    // Commit all the renames up until (and including) the committed sequence
    // number. Some or even all of the committed instructions may not have
    // rename histories if they did not have destination registers that were
    // renamed.
    for (; !history.empty() && history.back().instSeqNum <= inst_seq_num;
         history.pop_back()) {
        const auto &entry = history.back();
        PhysRegIdPtr prev_reg = entry.prevPhysReg;
        const bool mapping_changed = entry.newPhysReg != prev_reg;
        DPRINTF(Rename,
                "[tid:%i] Retiring rename of reg %i (%s), "
                "[sn:%llu].\n",
                tid, prev_reg ? int(prev_reg->index()) : -1,
                entry.archReg.className(), entry.instSeqNum);

        ++stats.committedMaps;
#if USE_DASICS
        auto *candidate = UnifiedRenameMap::isDasicsSaveReg(entry.archReg)
                              ? &saveCandidate(entry.archReg, tid)
                              : nullptr;
        if (entry.renameKind == RenameKind::Borrow) {
            auto &bank = borrowBanks[entry.archReg.classValue()];
            const auto it = bank.bySave.find(entry.borrowSaveSeqNum());
            assert(it != bank.bySave.end() && it->second.saveRetired &&
                   it->second.borrowerSeqNum(it->first) == entry.instSeqNum);
            // P is an ordinary destination. The superseded borrower mapping
            // below follows the normal retirement and protection rules.
            bank.bySave.erase(it);
        }
        if (entry.renameKind == RenameKind::Clear) {
            // The hidden physical register is still the current mapping.
            continue;
        }
        if (entry.renameKind == RenameKind::Proreg) {
            assert(entry.newPhysReg == prev_reg);
            if (candidate) {
                // A new round can protect an unconsumed memory-backed value.
                assert(!candidate->isProtected());
                if (dasicsSaveProbe) {
                    auto &bank = borrowBanks[entry.archReg.classValue()];
                    assert(!bank.generation ||
                           bank.generation == entry.instSeqNum);
                    bank.generation = entry.instSeqNum;
                }
                candidate->state = prev_reg ? CandidateState::ProtectedP
                                            : CandidateState::ProtectedSlot;
            }
            if (!prev_reg) {
                continue;
            }
            if (TRACING_ON && debug::O3RegPressure) {
                DPRINTF(O3RegPressure,
                        "%s protect tid=%u sn=%llu "
                        "arch=%u phys=%u\n",
                        UnifiedRenameMap::dasicsTraceBank(entry.archReg), tid,
                        entry.instSeqNum, entry.archReg.index(),
                        prev_reg->index());
            }
            continue;
        }
        if (entry.renameKind == RenameKind::Leave && candidate) {
            const auto cls = entry.archReg.classValue();
            auto &bank = borrowBanks[cls];
            // The speculative slot may already belong to the next call.
            assert(!dasicsSaveProbe || bank.validGeneration(entry.instSeqNum));
            const bool slot =
                candidate->state == CandidateState::ProtectedSlot;
            panic_if(!candidate->isProtected() ||
                         candidate->state == CandidateState::Reserved ||
                         slot != (entry.newPhysReg == nullptr) ||
                         (entry.newPhysReg && !entry.newPhysReg->is(cls)),
                     "Invalid DASICS LEAVE mapping tid=%u sn=%llu arch=%u",
                     tid, entry.instSeqNum, entry.archReg.index());
            *candidate = {};

            // LEAVE emits contiguous history entries per bank. Retire its
            // last member before a same-cycle PROREG can start a new round.
            const auto next = std::next(history.rbegin());
            if (dasicsSaveProbe && (next == history.rend() ||
                                    next->instSeqNum != entry.instSeqNum ||
                                    next->renameKind != RenameKind::Leave ||
                                    !next->archReg.is(cls))) {
                bank.generation = 0;
            }
        }
        if (entry.renameKind == RenameKind::Leave && !entry.newPhysReg) {
            DPRINTF(O3RegPressure,
                    "%s leave-slot-retire tid=%u sn=%llu arch=%u old=%d\n",
                    UnifiedRenameMap::dasicsTraceBank(entry.archReg), tid,
                    entry.instSeqNum, entry.archReg.index(),
                    prev_reg ? int(prev_reg->index()) : -1);
        } else if (entry.renameKind == RenameKind::Leave) {
            // The restored register remains mapped after its protection ends.
            if (TRACING_ON && debug::O3RegPressure) {
                DPRINTF(O3RegPressure,
                        "%s release tid=%u sn=%llu "
                        "arch=%u phys=%u\n",
                        UnifiedRenameMap::dasicsTraceBank(entry.archReg), tid,
                        entry.instSeqNum, entry.archReg.index(),
                        entry.newPhysReg->index());
            }
            if (!mapping_changed) {
                continue;
            }
        }
        if (!prev_reg) {
            // Superseding a memory-backed mapping releases no physical ID.
            auto it = backups[tid].find(entry.archReg);
            if (it != backups[tid].end() && entry.newPhysReg && candidate &&
                !candidate->isProtected()) {
                // A committed LOAD or overwrite consumes the old value.
                // A pending write still owns its slot until its response.
                if (it->second.isRecovered()) {
                    backups[tid].erase(it);
                } else {
                    it->second.consumePending();
                }
            }
            continue;
        }
        if (candidate && candidate->state == CandidateState::ProtectedP) {
            // A guest destination can displace a protected mapping with
            // either an ordinary allocation or a borrowed register.
            const bool overwrite =
                mapping_changed && (entry.renameKind == RenameKind::Normal ||
                                    entry.renameKind == RenameKind::Borrow);
            if (overwrite) {
                // The old mapping is from committed history. A speculative
                // LEAVE may already have consumed the restore slot.
                candidate->state = CandidateState::Held;
            }
            if (TRACING_ON && debug::O3RegPressure && overwrite) {
                DPRINTF(O3RegPressure,
                        "%s hold tid=%u sn=%llu "
                        "arch=%u phys=%u\n",
                        UnifiedRenameMap::dasicsTraceBank(entry.archReg), tid,
                        entry.instSeqNum, entry.archReg.index(),
                        prev_reg->index());
            }
            continue;
        }
#endif
        if (mapping_changed) {
            freeList->addReg(prev_reg);
#if USE_DASICS
            if (GEM5_UNLIKELY(TRACING_ON && debug::O3RegProgress) &&
                dasicsSaveProbe &&
                (prev_reg->is(IntRegClass) || prev_reg->is(FloatRegClass))) {
                DPRINTF(O3RegProgress,
                        "regreturn tid=%u bank=%s phys=%u "
                        "reason=%s sn=%llu\n",
                        tid, prev_reg->is(IntRegClass) ? "int" : "float",
                        prev_reg->index(),
                        entry.renameKind == RenameKind::Leave ? "leave"
                                                              : "commit",
                        entry.instSeqNum);
            }
#endif
        }
        if (prev_reg->is(FloatRegClass)) {
            ++stats.fpReturned;
        }
        if (prev_reg->is(IntRegClass)) {
            ++stats.intReturned;
        }
    }
}

#if USE_DASICS
void
Rename::traceRegWait(const DynInstPtr &head, RegClassType bank,
                     const RegId *restore) const
{
    const ThreadID tid = head->threadNumber;
    const unsigned need = restore ? 1 : head->numDestRegs(bank);
    const unsigned free = renameMap[tid]->numFreeEntries(bank);
    if (!dasicsSaveProbe || need <= free) {
        return;
    }

    // Sample live instructions at the allocation decision, before IEW and
    // Commit tick. A prefix may precede its owner at the same PC.
    unsigned olderRob = 0, olderOutsideRob = 0;
    for (const auto &inst : cpu->instList) {
        if (inst->threadNumber == tid && inst->seqNum < head->seqNum &&
            !inst->isSquashed() && !inst->isCommitted()) {
            if (inst->isInROB()) {
                ++olderRob;
            } else {
                ++olderOutsideRob;
            }
        }
    }

    // A retired history entry can still hold a protected P. Only regreturn
    // records an actual enqueue, after the retirement feedback is applied.
    const auto &msg = fromCommit->commitInfo[tid];
    const InstSeqNum feedback = msg.squash ? 0 : msg.doneSeqNum;
    const auto retired = commit_ptr->lastRetiredSeqNum(tid);
    unsigned history = 0, feedbackHistory = 0, retiredHistory = 0;
    for (const auto &entry : historyBuffer[tid]) {
        if (entry.instSeqNum < head->seqNum) {
            ++history;
            if (entry.archReg.is(bank)) {
                feedbackHistory += entry.instSeqNum <= feedback;
                retiredHistory += entry.instSeqNum <= retired;
            }
        }
    }
    const auto &candidates = committedCandidates.at(tid);
    const auto float_begin =
        candidates.begin() + UnifiedRenameMap::NumDasicsIntSaveRegs;
    const auto held =
        std::count_if(bank == IntRegClass ? candidates.begin() : float_begin,
                      bank == IntRegClass ? float_begin : candidates.end(),
                      [](const auto &c) {
                          return c.state == CandidateState::Held ||
                                 c.state == CandidateState::Reserved;
                      });
    const auto &cleanup = freeingInProgress[tid];
    const auto squashReturns =
        std::count_if(cleanup.begin(), cleanup.end(),
                      [bank](const auto &p) { return p->is(bank); });
    // This is an instantaneous observation; an external redirect or interrupt
    // can still change the state.
    const auto *pending = oldestBorrow(false);
    const bool quiet = !free && !olderRob && !olderOutsideRob && !history &&
                       !squashReturns && !pending && !msg.squash &&
                       !msg.robSquashing && emptyROB[tid];
    int arch = -1;
    if (restore) {
        arch = restore->index();
    } else if (head->numDestRegs() == 1 && head->destRegIdx(0).is(bank)) {
        arch = head->destRegIdx(0).index();
    }
    DPRINTF(O3RegProgress,
            "regwait tid=%u sn=%llu pc=%#x op=%s bank=%s "
            "path=%s need=%u free=%u held=%u older_rob=%u "
            "older_outside_rob=%u older_history=%u feedback_sn=%llu "
            "feedback_history=%u squash_returns=%u save_sn=%llu "
            "no_source_visible=%u arch=%d retired_history=%u "
            "rob_empty_feedback=%u\n",
            tid, head->seqNum, head->pcState().instAddr(),
            head->staticInst->getName(), bank == IntRegClass ? "int" : "float",
            restore ? "restore" : "dest", need, free, held, olderRob,
            olderOutsideRob, history, feedback, feedbackHistory, squashReturns,
            pending ? pending->first : 0, quiet, arch, retiredHistory,
            emptyROB[tid]);
}

InstSeqNum
Rename::PendingBorrow::borrowerSeqNum(InstSeqNum save_sn) const
{
    return borrowerSquashed ? 0 : CPU::dasicsPrefixOwner(save_sn);
}

void
Rename::BorrowBank::reserve(InstSeqNum save_sn, const BorrowSource &source,
                            SaveCandidate &candidate)
{
    assert(!full());
    panic_if(!source.phys || !source.phys->is(source.reg.classValue()) ||
                 candidate.state != CandidateState::Held ||
                 !validGeneration(save_sn),
             "Unavailable candidate for DASICS SAVE %llu", save_sn);
    const auto inserted =
        bySave.try_emplace(save_sn, source.reg, source.phys).second;
    panic_if(!inserted, "Duplicate DASICS SAVE %llu", save_sn);
    candidate.state = CandidateState::Reserved;
}

bool
Rename::recoveryInSlot(const PendingBorrow &borrow) const
{
    // Only a live SAVE identifies the source generation. A later PROREG
    // can inherit the slot after the reservation has been removed.
    assert(dasicsSaveProbe && numThreads == 1);
    const auto index = UnifiedRenameMap::dasicsSaveRegIndex(borrow.archReg());
    const auto state = committedCandidates.at(0)[index].state;
    panic_if(state != CandidateState::Reserved &&
                 state != CandidateState::ProtectedSlot,
             "Invalid DASICS recovery state for source %u", borrow.archId);
    return state == CandidateState::ProtectedSlot;
}

bool
Rename::hasReserved(ThreadID tid) const
{
    // Captured SAVEs can still have live borrowers when LEAVE renames.
    const auto &table = committedCandidates.at(tid);
    return std::any_of(table.begin(), table.end(), [](const auto &candidate) {
        return candidate.state == CandidateState::Reserved;
    });
}

Rename::SaveCandidate &
Rename::reservedCandidate(ThreadID tid, InstSeqNum save_sn,
                          const PendingBorrow &borrow)
{
    const auto reg = borrow.archReg();
    auto &candidate = saveCandidate(reg, tid);
    panic_if(candidate.state != CandidateState::Reserved ||
                 restoreState[tid].readableSavedMapping(reg) != borrow.phys ||
                 !borrowBanks[reg.classValue()].validGeneration(save_sn),
             "Invalid protected mapping for DASICS SAVE %llu", save_sn);
    return candidate;
}

const Rename::BorrowMap::value_type *
Rename::oldestBorrow(bool awaiting_recovery) const
{
    const BorrowMap::value_type *oldest = nullptr;
    for (const auto &bank : borrowBanks) {
        const auto it = std::find_if(
            bank.bySave.begin(), bank.bySave.end(),
            [this, awaiting_recovery](const auto &entry) {
                return !awaiting_recovery || !recoveryInSlot(entry.second);
            });
        if (it != bank.bySave.end() &&
            (!oldest || it->first < oldest->first)) {
            oldest = &*it;
        }
    }
    return oldest;
}

void
Rename::moveBorrowToSlot(ThreadID tid, InstSeqNum save_sn,
                         PendingBorrow &borrow)
{
    const auto reg = borrow.archReg();
    auto &candidate = reservedCandidate(tid, save_sn, borrow);
    restoreState[tid].moveToContextSlot(reg, borrow.phys);
    candidate.state = CandidateState::ProtectedSlot;
    DPRINTF(O3RegPressure,
            "%s save-resident tid=%u sn=%llu owner=%llu arch=%u "
            "phys=%u gen=%llu addr=%#x\n",
            UnifiedRenameMap::dasicsTraceBank(reg), tid, save_sn,
            borrow.borrowerSeqNum(save_sn), reg.index(), borrow.phys->index(),
            candidateGeneration(reg), cpu->dasicsContextSlotAddr(tid, reg));
}

#ifndef NDEBUG
bool
Rename::fixedContextInUse(ThreadID tid) const
{
    if (!dasicsSaveProbe) {
        return false;
    }
    if (!backups[tid].empty() || oldestBorrow(false)) {
        return true;
    }

    // A speculative LEAVE can consume the restore slots early. Start from
    // committed protection and include only retirement feedback that has
    // not reached Rename yet, including earlier commits in the same cycle.
    const auto &table = committedCandidates.at(tid);
    bool active = std::any_of(table.begin(), table.end(),
                              [](const auto &c) { return c.isProtected(); });
    const auto done = commit_ptr->lastRetiredSeqNum(tid);
    const auto &history = historyBuffer[tid];
    for (auto it = history.rbegin();
         it != history.rend() && it->instSeqNum <= done; ++it) {
        if (it->renameKind == RenameKind::Proreg) {
            active = true;
        } else if (it->renameKind == RenameKind::Leave) {
            active = false;
        }
    }
    return active;
}
#endif

bool
Rename::hasDasicsState(ThreadID tid) const
{
    return !backups[tid].empty() || oldestBorrow(false) ||
           restoreState[tid].hasValid(IntRegClass) ||
           restoreState[tid].hasValid(FloatRegClass);
}

bool
Rename::captureDasicsSave(ThreadID tid, InstSeqNum save_sn)
{
    for (auto &bank : borrowBanks) {
        const auto it = bank.bySave.find(save_sn);
        if (it == bank.bySave.end()) {
            continue;
        }
        auto &borrow = it->second;
        const auto reg = borrow.archReg();
        const bool inserted =
            backups[tid].emplace(reg, SaveBackup{save_sn}).second;
        panic_if(!inserted, "DASICS SAVE %llu reuses a live slot", save_sn);
        moveBorrowToSlot(tid, save_sn, borrow);
        return true;
    }
    // A redirect may have reached Rename before capture reached IEW.
    return false;
}

void
Rename::completeDasicsSave(ThreadID tid, const RegId &reg, InstSeqNum save_sn)
{
    auto &slots = backups[tid];
    const auto it = slots.find(reg);
    panic_if(it == slots.end() || it->second.save != save_sn ||
                 it->second.isRecovered(),
             "Unexpected DASICS SAVE response %llu", save_sn);
    slots.erase(it);
}

void
Rename::recoverDasicsSave(ThreadID tid, const RegId &reg, InstSeqNum save_sn,
                          RegVal value, std::optional<Addr> original_pa)
{
    auto it = backups[tid].find(reg);
    panic_if(it == backups[tid].end() || it->second.save != save_sn ||
                 it->second.isRecovered(),
             "Unexpected DASICS SAVE recovery %llu", save_sn);
    auto &backup = it->second;
    if (backup.needsValue()) {
        backup.recover(value, original_pa);
    } else {
        backups[tid].erase(reg);
    }
}

bool
Rename::validDasicsRestore(ThreadID tid, const RegId &reg, InstSeqNum save_sn,
                           std::optional<Addr> load_pa) const
{
    const auto it = backups[tid].find(reg);
    if (it == backups[tid].end()) {
        // A tagged LOAD may have been renamed before the write completed.
        return load_pa.has_value();
    }
    const auto &backup = it->second;
    // The frame and address space stay fixed by contract. The LSQ still
    // checks the request VA, and a recovered word requires its original PA.
    // A consumed pending write must still match its original SAVE tag.
    return backup.save == save_sn &&
           (!load_pa || !backup.isRecovered() ||
            (backup.hasOriginalPA() && backup.originalPA() == *load_pa));
}

std::optional<RegVal>
Rename::readRecoveredDasicsSave(ThreadID tid, const RegId &reg,
                                InstSeqNum save_sn) const
{
    const auto it = backups[tid].find(reg);
    if (it != backups[tid].end() && it->second.save == save_sn &&
        it->second.hasOriginalPA()) {
        return it->second.recoveredValue();
    }
    return std::nullopt;
}

void
Rename::freeAbandonedBorrow(ThreadID tid, InstSeqNum save_sn,
                            const PendingBorrow &borrow)
{
    assert(recoveryInSlot(borrow));
    DPRINTF(O3RegPressure, "%s save-free tid=%u sn=%llu phys=%u gen=%llu\n",
            UnifiedRenameMap::dasicsTraceBank(borrow.archReg()), tid, save_sn,
            borrow.phys->index(), borrowGeneration(borrow));
    freeingInProgress[tid].push_back(borrow.phys);
}

void
Rename::retireDasicsSave(ThreadID tid, InstSeqNum save_sn)
{
    for (auto &bank : borrowBanks) {
        const auto it = bank.bySave.find(save_sn);
        if (it == bank.bySave.end()) {
            continue;
        }
        auto &borrow = it->second;
        panic_if(borrow.saveRetired, "DASICS SAVE %llu retired twice",
                 save_sn);
        panic_if(!recoveryInSlot(borrow),
                 "DASICS SAVE %llu retired without capture", save_sn);
        borrow.saveRetired = true;
        if (borrow.borrowerSquashed) {
            // A squash kept SAVE but discarded its reserved destination.
            freeAbandonedBorrow(tid, save_sn, borrow);
            bank.bySave.erase(it);
        }
        return;
    }
    panic("Unexpected DASICS SAVE retirement notification %llu", save_sn);
}

uint64_t
Rename::dasicsLoadSourceMask(const DynInstPtr &inst, ThreadID tid) const
{
    if (!dasicsSaveProbe || inst->isSquashed()) {
        return 0;
    }
    const auto &map = *renameMap[tid];
    const auto &isa = *inst->tcBase()->getIsaPtr();
    uint64_t mask = 0;
    for (size_t i = 0; i < inst->numSrcRegs(); ++i) {
        const auto reg = inst->srcRegIdx(i).flatten(isa);
        if (map.isContextSlot(reg) && !map.isRegUnreadable(reg)) {
            mask |= uint64_t(1) << UnifiedRenameMap::dasicsMaskBit(reg);
        }
    }
    return mask;
}

bool
Rename::canBorrowDest(const DynInstPtr &inst) const
{
    const auto &op = *inst->staticInst;
    // Ordinary loads follow the same admission protocol as computations.
    // Atomic sequences (including LR micro-ops) and private recovery loads
    // have distinct issue and exception requirements.
    if (op.isMemRef() &&
        (!op.isLoad() || op.isStore() || op.isAtomic() || op.isPrefetch() ||
         op.isStoreConditional() || inst->isDasicsLoad())) {
        return false;
    }
    // Links and scalar vector results (including VL) use the ordinary IQ
    // path. Select the pool by the actual destination in dasicsBorrowSource.
    // Table jumps have no explicit target operand and need a second fetch.
    if (op.isIndirectCtrl() && inst->numSrcRegs() == 0) {
        return false;
    }
    return dasicsSaveProbe && !inst->hasDasicsPrefix() &&
           inst->numDestRegs() == 1 && inst->getFault() == NoFault &&
           !op.isMatrix() && !op.isMicroop() && !op.isNop() &&
           !op.isPseudo() && !op.requiresRenamePermission() &&
           !op.isSerializing() && !inst->isSerializeBefore() &&
           !inst->isSerializeAfter() && !op.isNonSpeculative() &&
           !op.isSquashAfter() && !op.isReadBarrier() && !op.isWriteBarrier();
}

std::optional<Rename::BorrowSource>
Rename::dasicsBorrowSource(const DynInstPtr &inst, ThreadID tid,
                           unsigned idx) const
{
    const auto &map = *renameMap[tid];
    const auto &isa = *inst->tcBase()->getIsaPtr();
    const auto &operand = inst->destRegIdx(idx);
    const auto dest = operand.flatten(isa);
    const auto cls = dest.classValue();
    if (!UnifiedRenameMap::isDasicsSaveReg(dest) || !dest.isRenameable() ||
        map.numFreeEntries(cls) != 0 || inst->numDestRegs(cls) != 1 ||
        operand.getNumPinnedWrites() || map.isContextSlot(dest) ||
        map.lookup(dest)->getNumPinnedWrites()) {
        return std::nullopt;
    }

    // A speculative LEAVE followed by another PROREG may save the same P
    // under a different generation. Only the retired generation can lend it.
    const auto &history = historyBuffer[tid];
    const auto &regs = *isa.regClasses().at(cls);
    // Keep the one- and two-candidate policies: s0, then s1. The other
    // writable registers follow in architectural order.
    static constexpr std::array<RegIndex,
                                UnifiedRenameMap::NumDasicsIntSaveRegs>
        borrowOrder = {8,  9,  1,  2,  3,  4,  5,  6,  7,  10, 11,
                       12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22,
                       23, 24, 25, 26, 27, 28, 29, 30, 31};
    const auto count = cls == IntRegClass
                           ? numBorrowCandidates
                           : UnifiedRenameMap::NumDasicsFloatSaveRegs;
    for (size_t i = 0; i < count; ++i) {
        const auto reg = regs[cls == IntRegClass ? borrowOrder[i] : i];
        if (backups[tid].count(reg)) {
            continue;
        }
        const auto index = UnifiedRenameMap::dasicsSaveRegIndex(reg);
        const auto &candidate = committedCandidates.at(tid)[index];
        if (candidate.state != CandidateState::Held) {
            continue;
        }
        const auto phys = restoreState[tid].readableSavedMapping(reg);
        if (!phys || map.savedMapping(dest) == phys ||
            map.savedMapping(reg) == phys || phys->isPinned() ||
            phys->getNumPinnedWritesToComplete() ||
            !scoreboard->getReg(phys)) {
            continue;
        }
        if (std::none_of(history.begin(), history.end(),
                         [&reg](const auto &entry) {
                             return entry.renameKind == RenameKind::Proreg &&
                                    entry.archReg == reg;
                         })) {
            return BorrowSource{reg, phys};
        }
    }
    return std::nullopt;
}

uint8_t
Rename::autoRegLoanDelay(const DynInstPtr &inst, ThreadID tid,
                         const RegId &source)
{
    auto &loans = regLoanPolicies[tid];
    if (loans.waitingOwner) {
        // Only a previous one-cycle choice leaves this AUTO owner waiting.
        assert(loans.waitingOwner == inst->seqNum);
        return 1;
    }

    const auto bank = source.classValue();
    const unsigned score = loans.scoreFor(bank);
    const uint8_t delay = score >= 2;
    loans.pendingSamples.push_back({inst->seqNum, bank, cpu->curCycle()});
    DPRINTF(O3RegPressure,
            "%s loan-auto-decision tid=%u sn=%llu pc=0x%x "
            "score=%u delay=%u\n",
            UnifiedRenameMap::dasicsTraceBank(source), tid, inst->seqNum,
            inst->pcState().instAddr(), score, delay);
    // An immediate choice needs its next CPU tick just as a waiting one does.
    cpu->activityThisCycle();
    return delay;
}

bool
Rename::waitForRegLoan(const DynInstPtr &inst, ThreadID tid,
                       const BorrowSource &source, uint8_t delay)
{
    auto &loans = regLoanPolicies[tid];
    const Cycles now = cpu->curCycle();
    if (!loans.waitingOwner) {
        loans.waitingOwner = inst->seqNum;
        loans.deadline = now + Cycles(delay);
        DPRINTF(O3RegPressure,
                "%s loan-wait-start tid=%u sn=%llu pc=0x%x delay=%u phys=%u\n",
                UnifiedRenameMap::dasicsTraceBank(source.reg), tid,
                inst->seqNum, inst->pcState().instAddr(), delay,
                source.phys->index());
    }
    assert(loans.waitingOwner == inst->seqNum);
    if (now < loans.deadline) {
        // The timer itself can make the head eligible on a later CPU tick.
        cpu->activityThisCycle();
        return true;
    }
    loans.waitingOwner = 0;
    return false;
}

bool
Rename::handleDasicsRename(const DynInstPtr &inst, ThreadID tid)
{
    const auto &static_inst = inst->staticInst;
    if (!static_inst->requiresRenamePermission() ||
        inst->getFault() != NoFault) {
        return true;
    }

    // Carry a denial on this dynamic instruction for precise delivery at
    // commit.
    auto &fault = inst->getFault();
    fault = static_inst->checkRenameAccess(inst.get());
    if (fault == NoFault) {
        const auto request = static_inst->regProtectionRequest(inst.get());
        if (request.has_value()) {
            // A new physical value must wait for an outstanding write to
            // that slot. An inherited slot keeps its original SAVE identity.
            if (request->action == StaticInst::RegProtectionAction::Protect &&
                !restoreState[tid].hasValid(request->regClass)) {
                for (const auto &[reg, backup] : backups[tid]) {
                    if (reg.is(request->regClass) &&
                        bits(request->mask, reg.index()) &&
                        !renameMap[tid]->isContextSlot(reg)) {
                        return false;
                    }
                }
            }
            fault = applyRegRequest(inst, tid, *request);
        } else if (static_inst->restoresProtectedRegs()) {
            restoreProtectedRegs(inst, tid);
            setRegLoanPolicy(tid, inst->seqNum, std::nullopt);
        } else if (const auto policy = static_inst->regLoanPolicy()) {
            setRegLoanPolicy(tid, inst->seqNum, policy);
        }
    }
    DPRINTF(Rename, "[tid:%i] [sn:%llu] %s rename access: %s\n", tid,
            inst->seqNum, static_inst->getName(),
            fault == NoFault ? "allowed" : "denied");
    return true;
}

void
Rename::setRegLoanPolicy(ThreadID tid, InstSeqNum seq_num,
                         std::optional<StaticInst::RegLoanPolicy> policy)
{
    auto &state = regLoanPolicies[tid];
    DPRINTF(Rename, "[tid:%i] [sn:%llu] regloan policy set old=%d new=%d\n",
            tid, seq_num, traceLoanPolicy(state.current),
            traceLoanPolicy(policy));
    if (state.current != policy) {
        state.history.push_front({seq_num, state.current});
        state.current = policy;
    }
}

Fault
Rename::applyRegRequest(const DynInstPtr &inst, ThreadID tid,
                        const StaticInst::RegProtectionRequest &request)
{
    const auto reg_class = request.regClass;
    assert(reg_class == IntRegClass || reg_class == FloatRegClass);
    const bool protect =
        request.action == StaticInst::RegProtectionAction::Protect;
    const auto kind = protect ? RenameKind::Proreg : RenameKind::Clear;
    auto &state = restoreState[tid];
    // Only PROREG requires empty slots, including when its mask is zero.
    if (protect && state.hasValid(reg_class)) {
        return inst->staticInst->regProtectionConflictFault();
    }

    auto &map = *renameMap[tid];
    const auto &classes = inst->tcBase()->getIsaPtr()->regClasses();
    const auto &regs = *classes.at(reg_class);
    uint32_t mask = request.mask;
    while (mask != 0) {
        const RegIndex reg_idx = findLsbSet(mask);
        replaceBits(mask, reg_idx, 0);
        const RegId arch_reg = regs[reg_idx];
        const bool unreadable = map.isRegUnreadable(arch_reg);
        if (!protect && unreadable) {
            continue;
        }
        PhysRegIdPtr phys_reg = map.savedMapping(arch_reg);
        historyBuffer[tid].emplace_front(kind, inst->seqNum, arch_reg,
                                         phys_reg, phys_reg, unreadable);
        if (protect) {
            state.save(arch_reg, phys_reg, unreadable);
        }
        if (!unreadable) {
            map.setRegUnreadable(arch_reg, true);
            inst->addRegMappingUpdate(arch_reg, phys_reg, true);
        }
    }
    return NoFault;
}

void
Rename::restoreProtectedRegs(const DynInstPtr &inst, ThreadID tid)
{
    auto &state = restoreState[tid];
    auto &map = *renameMap[tid];
    const auto &classes = inst->tcBase()->getIsaPtr()->regClasses();
    auto restore = [&](RegClassType cls, RegIndex index, PhysRegIdPtr saved,
                       bool saved_unreadable) {
        const RegId arch_reg = (*classes.at(cls))[index];
        const auto previous = map.savedMapping(arch_reg);
        // The caller's saved view may itself be a logical zero.
        historyBuffer[tid].emplace_front(RenameKind::Leave, inst->seqNum,
                                         arch_reg, saved, previous,
                                         map.isRegUnreadable(arch_reg));
        inst->addRegMappingUpdate(arch_reg, saved, saved_unreadable);

        map.setSavedMapping(arch_reg, saved);
        map.setRegUnreadable(arch_reg, saved_unreadable);
        if (!saved) {
            DPRINTF(O3RegPressure,
                    "%s leave-slot tid=%u sn=%llu arch=%u old=%d addr=%#x\n",
                    UnifiedRenameMap::dasicsTraceBank(arch_reg), tid,
                    inst->seqNum, arch_reg.index(),
                    previous ? int(previous->index()) : -1,
                    cpu->dasicsContextSlotAddr(tid, arch_reg));
        }
    };
    state.consumeAll(restore);
}
#endif

void
Rename::renameSrcRegs(const DynInstPtr &inst, ThreadID tid)
{
    gem5::ThreadContext *tc = inst->tcBase();
    UnifiedRenameMap *map = renameMap[tid];
    unsigned num_src_regs = inst->numSrcRegs();
    auto *isa = tc->getIsaPtr();

    // Get the architectual register numbers from the source and
    // operands, and redirect them to the right physical register.
    for (int src_idx = 0; src_idx < num_src_regs; src_idx++) {
        const RegId& src_reg = inst->srcRegIdx(src_idx);
        const RegId flat_reg = src_reg.flatten(*isa);
        PhysRegIdPtr renamed_reg;

#if USE_DASICS
        renamed_reg = map->lookupSource(flat_reg);
#else
        renamed_reg = map->lookup(flat_reg);
#endif
        switch (flat_reg.classValue()) {
          case InvalidRegClass:
            break;
          case IntRegClass:
            stats.intLookups++;
            break;
          case FloatRegClass:
            stats.fpLookups++;
            break;
          case VecRegClass:
          case VecElemClass:
            stats.vecLookups++;
            break;
          case VecPredRegClass:
            stats.vecPredLookups++;
            break;
          case MatRegClass:
            stats.matLookups++;
            break;
          case CCRegClass:
          case MiscRegClass:
            break;

          default:
            panic("Invalid register class: %d.", flat_reg.classValue());
        }

        DPRINTF(Rename,
                "[tid:%i] "
                "Looking up %s arch reg %i, got phys reg %i (%s)\n",
                tid, flat_reg.className(),
                src_reg.index(), renamed_reg->index(),
                renamed_reg->className());

        inst->renameSrcReg(src_idx, renamed_reg);

        // See if the register is ready or not.
        if (scoreboard->getReg(renamed_reg)) {
            DPRINTF(Rename,
                    "[tid:%i] "
                    "Register %d (flat: %d) (%s) is ready.\n",
                    tid, renamed_reg->index(), renamed_reg->flatIndex(),
                    renamed_reg->className());

            inst->markSrcRegReady(src_idx);
        } else {
            DPRINTF(Rename,
                    "[tid:%i] "
                    "Register %d (flat: %d) (%s) is not ready.\n",
                    tid, renamed_reg->index(), renamed_reg->flatIndex(),
                    renamed_reg->className());
        }

#if USE_DASICS
        if (GEM5_UNLIKELY(TRACING_ON && debug::O3RegPressure) &&
            UnifiedRenameMap::isDasicsSaveReg(flat_reg) &&
            inst->hasDasicsLoadFor(
                UnifiedRenameMap::dasicsMaskBit(flat_reg))) {
            DPRINTF(O3RegPressure,
                    "%s load-consumer tid=%u sn=%llu src=%u "
                    "phys=%u ready=%u\n",
                    UnifiedRenameMap::dasicsTraceBank(flat_reg), tid,
                    inst->seqNum, src_idx, renamed_reg->index(),
                    inst->readySrcIdx(src_idx));
        }
#endif
        ++stats.lookups;
    }
}

void
Rename::renameDestRegs(const DynInstPtr &inst, ThreadID tid)
{
    gem5::ThreadContext *tc = inst->tcBase();
    UnifiedRenameMap *map = renameMap[tid];
    unsigned num_dest_regs = inst->numDestRegs();
    auto *isa = tc->getIsaPtr();

    // Rename the destination registers.
    for (int dest_idx = 0; dest_idx < num_dest_regs; dest_idx++) {
        const RegId &dest_reg = inst->destRegIdx(dest_idx);
        RegId flat_dest_regid = dest_reg.flatten(*isa);
        flat_dest_regid.setNumPinnedWrites(dest_reg.getNumPinnedWrites());

#if USE_DASICS
        const auto *borrow =
            inst->borrowsDest(dest_idx)
                ? &borrowBanks[flat_dest_regid.classValue()].bySave.at(
                      inst->dasicsBorrowSave())
                : nullptr;
        assert(!borrow || borrow->borrowerSeqNum(inst->dasicsBorrowSave()) ==
                              inst->seqNum);
        const auto rename_result =
            borrow ? map->borrowReg(flat_dest_regid, borrow->phys)
                   : map->rename(flat_dest_regid);
#else
        const auto rename_result = map->rename(flat_dest_regid);
#endif

        inst->flattenedDestIdx(dest_idx, flat_dest_regid);

        scoreboard->unsetReg(rename_result.newPhysReg);

        DPRINTF(Rename,
                "[tid:%i] "
                "Renaming arch reg %i (%s) to physical reg %i (%i).\n",
                tid, dest_reg.index(), dest_reg.className(),
                rename_result.newPhysReg->index(),
                rename_result.newPhysReg->flatIndex());

        // Record the rename information so that a history can be kept.
        historyBuffer[tid].emplace_front(inst->seqNum, flat_dest_regid,
                                         rename_result);
#if USE_DASICS
        if (borrow) {
            auto &entry = historyBuffer[tid].front();
            entry.renameKind = RenameKind::Borrow;
            assert(entry.borrowSaveSeqNum() == inst->dasicsBorrowSave());
            DPRINTF(
                O3RegPressure,
                "%s borrow tid=%u sn=%llu pc=0x%x arch=%u old=%u "
                "new=%u gen=%llu free=%u\n",
                UnifiedRenameMap::dasicsTraceBank(flat_dest_regid), tid,
                inst->seqNum, inst->pcState().instAddr(),
                flat_dest_regid.index(), rename_result.prevPhysReg->index(),
                rename_result.newPhysReg->index(), borrowGeneration(*borrow),
                map->numFreeEntries(flat_dest_regid.classValue()));
        } else if (inst->isDasicsLoad()) {
            assert(!rename_result.prevPhysReg &&
                   UnifiedRenameMap::isDasicsSaveReg(flat_dest_regid) &&
                   !rename_result.prevUnreadable);
            historyBuffer[tid].front().renameKind = RenameKind::Load;
        } else if (!rename_result.prevPhysReg) {
            DPRINTF(O3RegPressure,
                    "%s slot-write tid=%u sn=%llu arch=%u new=%u addr=%#x\n",
                    UnifiedRenameMap::dasicsTraceBank(flat_dest_regid), tid,
                    inst->seqNum, flat_dest_regid.index(),
                    rename_result.newPhysReg->index(),
                    cpu->dasicsContextSlotAddr(tid, flat_dest_regid));
        }
#endif

        DPRINTF(Rename, "[tid:%i] [sn:%llu] "
                "Adding instruction to history buffer (size=%i).\n",
                tid,(*historyBuffer[tid].begin()).instSeqNum,
                historyBuffer[tid].size());

        // Bind this destination and record its previous physical mapping.
        inst->renameDestReg(dest_idx, rename_result.newPhysReg,
                            rename_result.prevPhysReg);
        if (TRACING_ON && debug::O3RegPressure &&
            (flat_dest_regid.is(IntRegClass) ||
             flat_dest_regid.is(FloatRegClass)) &&
            rename_result.newPhysReg != rename_result.prevPhysReg) {
            DPRINTF(O3RegPressure,
                    "%s rename tid=%u sn=%llu pc=0x%x "
                    "arch=%u old=%d new=%u free=%u\n",
                    flat_dest_regid.is(FloatRegClass) ? "FPR" : "PRF", tid,
                    inst->seqNum, inst->pcState().instAddr(),
                    flat_dest_regid.index(),
                    rename_result.prevPhysReg
                        ? int(rename_result.prevPhysReg->index())
                        : -1,
                    rename_result.newPhysReg->index(),
                    map->numFreeEntries(flat_dest_regid.classValue()));
        }

        ++stats.renamedOperands;
    }
}

void
Rename::handleMiscRegWaW(DynInstPtr &inst, ThreadID tid)
{
    // If the destination register is already being produced, we mark the
    // instruction as serialize before, stalling it at rename until
    // the ROB is empty. This is an expensive way to deal with a WAW
    // conflict. Even if the instruction is marked as non speculative
    // and will only execute at commit time, the dependency logic
    // (called at dispatch time)
    // is not capable of handling two producers of the same register
    // at the same time.
    unsigned num_dest_regs = inst->numDestRegs();
    for (int dest_idx = 0; dest_idx < num_dest_regs; dest_idx++) {

        gem5::ThreadContext *tc = inst->tcBase();
        UnifiedRenameMap *map = renameMap[tid];
        auto *isa = tc->getIsaPtr();

        const RegId &dest_reg = inst->destRegIdx(dest_idx);
        const RegId flat_reg = dest_reg.flatten(*isa);
        if (!flat_reg.is(MiscRegClass)) {
            continue;
        }
        PhysRegIdPtr phys_reg = map->lookup(flat_reg);

        if (!phys_reg->isAlwaysReady() && !scoreboard->getReg(phys_reg)) {

            inst->setSerializeBefore();
            return;
        }
    }
}

int
Rename::calcFreeROBEntries(ThreadID tid)
{
    int num_free = freeEntries[tid].robEntries -
                  (instsInProgress[tid] - fromIEW->iewInfo[tid].dispatched);

    //DPRINTF(Rename,"[tid:%i] %i rob free\n",tid,num_free);

    return num_free;
}

int
Rename::calcFreeIQEntries(ThreadID tid)
{
    int num_free = freeEntries[tid].iqEntries -
                  (instsInProgress[tid] - fromIEW->iewInfo[tid].dispatched);

    //DPRINTF(Rename,"[tid:%i] %i iq free\n",tid,num_free);

    return num_free;
}

int
Rename::calcFreeLQEntries(ThreadID tid)
{
        int num_free = freeEntries[tid].lqEntries -
            (loadsInProgress[tid] - fromIEW->iewInfo[tid].dispatchedToLQ);
        DPRINTF(Rename,
                "calcFreeLQEntries: free lqEntries: %d, loadsInProgress: %d, "
                "loads dispatchedToLQ: %d\n",
                freeEntries[tid].lqEntries, loadsInProgress[tid],
                fromIEW->iewInfo[tid].dispatchedToLQ);
        return num_free;
}

int
Rename::calcFreeSQEntries(ThreadID tid)
{
        int num_free = freeEntries[tid].sqEntries -
            (storesInProgress[tid] - fromIEW->iewInfo[tid].dispatchedToSQ);
        DPRINTF(Rename, "calcFreeSQEntries: free sqEntries: %d, "
                "storesInProgress: %d, stores dispatchedToSQ: %d\n",
                freeEntries[tid].sqEntries, storesInProgress[tid],
                fromIEW->iewInfo[tid].dispatchedToSQ);
        return num_free;
}

unsigned
Rename::validInsts()
{
    unsigned inst_count = 0;

    for (int i=0; i<fromDecode->size; i++) {
        if (!fromDecode->insts[i]->isSquashed())
            inst_count++;
    }

    return inst_count;
}

void
Rename::readStallSignals(ThreadID tid)
{
    if (fromIEW->iewBlock[tid]) {
        stalls[tid].iew = true;
    }

    if (fromIEW->iewUnblock[tid]) {
        assert(stalls[tid].iew);
        stalls[tid].iew = false;
    }
}

bool
Rename::checkStall(ThreadID tid)
{
    bool ret_val = false;

    if (stalls[tid].iew) {
        DPRINTF(Rename,"[tid:%i] Stall from IEW stage detected.\n", tid);
        ret_val = true;
    } else if (calcFreeROBEntries(tid) <= 0) {
        DPRINTF(Rename,"[tid:%i] Stall: ROB has 0 free entries.\n", tid);
        ret_val = true;
    } else if (calcFreeIQEntries(tid) <= 0) {
        DPRINTF(Rename,"[tid:%i] Stall: IQ has 0 free entries.\n", tid);
        ret_val = true;
    } else if (calcFreeLQEntries(tid) <= 0 && calcFreeSQEntries(tid) <= 0) {
        DPRINTF(Rename,"[tid:%i] Stall: LSQ has 0 free entries.\n", tid);
        ret_val = true;
    } else if (renameStatus[tid] == SerializeStall &&
               (!emptyROB[tid] || instsInProgress[tid])) {
        DPRINTF(Rename,"[tid:%i] Stall: Serialize stall and ROB is not "
                "empty.\n",
                tid);
        ret_val = true;
    }

    return ret_val;
}

void
Rename::readFreeEntries(ThreadID tid)
{
    if (fromIEW->iewInfo[tid].usedIQ)
        freeEntries[tid].iqEntries = fromIEW->iewInfo[tid].freeIQEntries;

    if (fromIEW->iewInfo[tid].usedLSQ) {
        freeEntries[tid].lqEntries = fromIEW->iewInfo[tid].freeLQEntries;
        freeEntries[tid].sqEntries = fromIEW->iewInfo[tid].freeSQEntries;
    }

    if (fromCommit->commitInfo[tid].usedROB) {
        freeEntries[tid].robEntries =
            fromCommit->commitInfo[tid].freeROBEntries;
        emptyROB[tid] = fromCommit->commitInfo[tid].emptyROB;
    }

    DPRINTF(Rename, "[tid:%i] Free IQ: %i, Free ROB: %i, "
                    "Free LQ: %i, Free SQ: %i, FreeRM %i(%i %i %i %i %i %i %i)\n",
            tid,
            freeEntries[tid].iqEntries,
            freeEntries[tid].robEntries,
            freeEntries[tid].lqEntries,
            freeEntries[tid].sqEntries,
            renameMap[tid]->minFreeEntries(),
            renameMap[tid]->numFreeEntries(IntRegClass),
            renameMap[tid]->numFreeEntries(FloatRegClass),
            renameMap[tid]->numFreeEntries(VecRegClass),
            renameMap[tid]->numFreeEntries(VecElemClass),
            renameMap[tid]->numFreeEntries(VecPredRegClass),
            renameMap[tid]->numFreeEntries(MatRegClass),
            renameMap[tid]->numFreeEntries(CCRegClass));

    DPRINTF(Rename, "[tid:%i] %i instructions not yet in ROB\n",
            tid, instsInProgress[tid]);
}

bool
Rename::checkSignalsAndUpdate(ThreadID tid)
{
    // Check if there's a squash signal, squash if there is
    // Check stall signals, block if necessary.
    // If status was blocked
    //     check if stall conditions have passed
    //         if so then go to unblocking
    // If status was Squashing
    //     check if squashing is not high.  Switch to running this cycle.
    // If status was serialize stall
    //     check if ROB is empty and no insts are in flight to the ROB

    readFreeEntries(tid);
    readStallSignals(tid);

    if (fromCommit->commitInfo[tid].squash) {
        DPRINTF(Rename, "[tid:%i] Squashing instructions due to squash from "
                "commit.\n", tid);

        squash(fromCommit->commitInfo[tid].doneSeqNum, tid);

        return true;
    } else if (!fromCommit->commitInfo[tid].robSquashing &&
            !freeingInProgress[tid].empty()) {
        DPRINTF(Rename, "[tid:%i] Freeing phys regs of misspeculated "
                "instructions.\n", tid);

        auto reg_it = freeingInProgress[tid].cbegin();
        while ( reg_it != freeingInProgress[tid].cend()){
            // Put the renamed physical register back on the free list.
            freeList->addReg(*reg_it);
            ++reg_it;
        }
#if USE_DASICS
        // Keep the actual FIFO enqueues together in the FreeList trace.
        if (GEM5_UNLIKELY(TRACING_ON && debug::O3RegProgress) &&
            dasicsSaveProbe) {
            for (const auto &p : freeingInProgress[tid]) {
                if (p->is(IntRegClass) || p->is(FloatRegClass)) {
                    DPRINTF(O3RegProgress,
                            "regreturn tid=%u bank=%s "
                            "phys=%u reason=squash\n",
                            tid, p->is(IntRegClass) ? "int" : "float",
                            p->index());
                }
            }
        }
#endif
        freeingInProgress[tid].clear();
    }

    if (checkStall(tid)) {
        return block(tid);
    }

    if (renameStatus[tid] == Blocked) {
        DPRINTF(Rename, "[tid:%i] Done blocking, switching to unblocking.\n",
                tid);

        renameStatus[tid] = Unblocking;

        unblock(tid);

        return true;
    }

    if (renameStatus[tid] == Squashing) {
        // Switch status to running if rename isn't being told to block or
        // squash this cycle. Squash clears the skid buffer, so there is
        // nothing to resume-unblock afterwards (unlike SerializeStall,
        // which may still need resumeSerialize).
        if (resumeSerialize) {
            DPRINTF(Rename,
                    "[tid:%i] Done squashing, switching to serialize.\n", tid);

            renameStatus[tid] = SerializeStall;
            return true;
        } else {
            DPRINTF(Rename, "[tid:%i] Done squashing, switching to running.\n",
                    tid);
            renameStatus[tid] = Running;
            return false;
        }
    }

    if (renameStatus[tid] == SerializeStall) {
        // Stall ends once the ROB is free.
        DPRINTF(Rename, "[tid:%i] Done with serialize stall, switching to "
                "unblocking.\n", tid);

        DynInstPtr serial_inst = serializeInst[tid];

        renameStatus[tid] = Unblocking;

        unblock(tid);

        DPRINTF(Rename, "[tid:%i] Processing instruction [%lli] with "
                "PC %s.\n", tid, serial_inst->seqNum, serial_inst->pcState());

        // Put instruction into queue here.
        serial_inst->clearSerializeBefore();

        if (!skidBuffer[tid].empty()) {
            skidBuffer[tid].push_front(serial_inst);
        } else {
            insts[tid].push_front(serial_inst);
        }

        DPRINTF(Rename, "[tid:%i] Instruction must be processed by rename."
                " Adding to front of list.\n", tid);

        serializeInst[tid] = NULL;

        return true;
    }

    // If we've reached this point, we have not gotten any signals that
    // cause rename to change its status.  Rename remains the same as before.
    return false;
}

void
Rename::serializeAfter(InstQueue &inst_list, ThreadID tid)
{
    if (inst_list.empty()) {
        // Mark a bit to say that I must serialize on the next instruction.
        serializeOnNextInst[tid] = true;
        return;
    }

    // Set the next instruction as serializing.
    inst_list.front()->setSerializeBefore();
}

void
Rename::incrFullStat(const FullSource &source)
{
    switch (source) {
      case ROB:
        ++stats.ROBFullEvents;
        break;
      case IQ:
        ++stats.IQFullEvents;
        break;
      case LQ:
        ++stats.LQFullEvents;
        break;
      case SQ:
        ++stats.SQFullEvents;
        break;
      default:
        panic("Rename full stall stat should be incremented for a reason!");
        break;
    }
}

void
Rename::dumpHistory()
{
    std::list<RenameHistory>::iterator buf_it;

    for (ThreadID tid = 0; tid < numThreads; tid++) {

        buf_it = historyBuffer[tid].begin();

        while (buf_it != historyBuffer[tid].end()) {
            const auto next = buf_it->newPhysReg;
            const auto prev = buf_it->prevPhysReg;
            cprintf("Seq num: %i\nArch reg[%s]: %i New phys reg: %i "
                    "Old phys reg: %i\n",
                    buf_it->instSeqNum, buf_it->archReg.className(),
                    buf_it->archReg.index(), next ? int(next->index()) : -1,
                    prev ? int(prev->index()) : -1);

            buf_it++;
        }
    }
}

} // namespace o3
} // namespace gem5
