/*
 * Copyright (c) 2012, 2017, 2025 Arm Limited
 * All rights reserved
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
 * Copyright (c) 2013 Advanced Micro Devices, Inc.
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

#ifndef __CPU_O3_RENAME_HH__
#define __CPU_O3_RENAME_HH__

#include <array>
#include <bitset>
#include <cstdint>
#include <list>
#include <map>
#include <optional>
#include <utility>
#include <vector>

#include "base/bitfield.hh"
#include "base/sat_counter.hh"
#include "base/statistics.hh"
#include "config/use_dasics.hh"
#include "cpu/o3/comm.hh"
#include "cpu/o3/commit.hh"
#include "cpu/o3/dyn_inst_ptr.hh"
#include "cpu/o3/free_list.hh"
#include "cpu/o3/iew.hh"
#include "cpu/o3/limits.hh"
#include "cpu/static_inst.hh"
#include "cpu/timebuf.hh"
#include "sim/probe/probe.hh"

namespace gem5
{

struct BaseO3CPUParams;

namespace o3
{

/**
 * Rename handles both single threaded and SMT rename. Its
 * width is specified by the parameters; each cycle it tries to rename
 * that many instructions. It holds onto the rename history of all
 * instructions with destination registers, storing the
 * arch. register, the new physical register, and the old physical
 * register, to allow for undoing of mappings if squashing happens, or
 * freeing up registers upon commit. Rename handles blocking if the
 * ROB, IQ, or LSQ is going to be full. Rename also handles barriers,
 * and does so by stalling on the instruction until the ROB is empty
 * and there are no instructions in flight to the ROB.
 */
class Rename
{
  public:
    // A deque is used to queue the instructions. Barrier insts must
    // be added to the front of the queue, which is the only reason for
    // using a deque instead of a queue. (Most other stages use a
    // queue)
    typedef std::deque<DynInstPtr> InstQueue;

  public:
    /** Overall rename status. Used to determine if the CPU can
     * deschedule itself due to a lack of activity.
     */
    enum RenameStatus
    {
        Active,
        Inactive
    };

    /** Individual thread status. */
    enum ThreadStatus
    {
        Running,
        Idle,
        StartSquash,
        Squashing,
        Blocked,
        Unblocking,
        SerializeStall,
        ThreadStatusMax
    };

  private:
    /** Rename status. */
    RenameStatus _status;

    /** Per-thread status. */
    ThreadStatus renameStatus[MaxThreads];

    /** Probe points. */
    typedef std::pair<InstSeqNum, PhysRegIdPtr> SeqNumRegPair;
    /** To probe when register renaming for an instruction is complete */
    ProbePointArg<DynInstPtr> *ppRename;
    /**
     * To probe when an instruction is squashed and the register mapping
     * for it needs to be undone
     */
    ProbePointArg<SeqNumRegPair> *ppSquashInRename;

  public:
    /** Rename constructor. */
    Rename(CPU *_cpu, const BaseO3CPUParams &params);

    /** Returns the name of rename. */
    std::string name() const;

    /** Registers probes. */
    void regProbePoints();

    /** Sets the main backwards communication time buffer pointer. */
    void setTimeBuffer(TimeBuffer<TimeStruct> *tb_ptr);

    /** Sets pointer to time buffer used to communicate to the next stage. */
    void setRenameQueue(TimeBuffer<RenameStruct> *rq_ptr);

    /** Sets pointer to time buffer coming from decode. */
    void setDecodeQueue(TimeBuffer<DecodeStruct> *dq_ptr);

    /** Sets pointer to IEW stage. Used only for initialization. */
    void setIEWStage(IEW *iew_stage) { iew_ptr = iew_stage; }

    /** Sets pointer to commit stage. Used only for initialization. */
    void
    setCommitStage(Commit *commit_stage)
    {
        commit_ptr = commit_stage;
    }

  private:
    /** Pointer to IEW stage. Used only for initialization. */
    IEW *iew_ptr;

    /** Pointer to commit stage. Used only for initialization. */
    Commit *commit_ptr;

  public:
    /** Initializes variables for the stage. */
    void startupStage();

    /** Clear all thread-specific states */
    void clearStates(ThreadID tid);

    /** Sets pointer to list of active threads. */
    void setActiveThreads(std::list<ThreadID> *at_ptr);

    /** Sets pointer to rename maps (per-thread structures). */
    void setRenameMap(UnifiedRenameMap::PerThreadUnifiedRenameMap& rm_ptr);

    /** Sets pointer to the free list. */
    void setFreeList(UnifiedFreeList *fl_ptr);

    /** Sets pointer to the scoreboard. */
    void setScoreboard(Scoreboard *_scoreboard);

    /** Perform sanity checks after a drain. */
    void drainSanityCheck() const;

    /** Has the stage drained? */
    bool isDrained() const;

    /** Takes over from another CPU's thread. */
    void takeOverFrom();

    /** Squashes all instructions in a thread. */
    void squash(const InstSeqNum &squash_seq_num, ThreadID tid);

#if USE_DASICS
    bool hasDasicsState(ThreadID tid) const;
#ifndef NDEBUG
    bool fixedContextInUse(ThreadID tid) const;
#endif
    bool captureDasicsSave(ThreadID tid, InstSeqNum save_sn);
    void completeDasicsSave(ThreadID tid, const RegId &reg,
                            InstSeqNum save_sn);
    void recoverDasicsSave(ThreadID tid, const RegId &reg, InstSeqNum save_sn,
                           RegVal value, std::optional<Addr> original_pa);
    bool validDasicsRestore(ThreadID tid, const RegId &reg, InstSeqNum save_sn,
                            std::optional<Addr> load_pa = std::nullopt) const;
    bool
    hasPendingDasicsSaves(ThreadID tid) const
    {
        return !backups[tid].empty();
    }
    std::optional<RegVal> readRecoveredDasicsSave(ThreadID tid,
                                                  const RegId &reg,
                                                  InstSeqNum save_sn) const;
#endif

    /** Ticks rename, which processes all input signals and attempts to rename
     * as many instructions as possible.
     */
    void tick();

    /** Debugging function used to dump history buffer of renamings. */
    void dumpHistory();

  private:
    /** Reset this pipeline stage */
    void resetStage();

    /** Determines what to do based on rename's current status.
     * @param status_change rename() sets this variable if there was a status
     * change (ie switching from blocking to unblocking).
     * @param tid Thread id to rename instructions from.
     */
    void rename(bool &status_change, ThreadID tid);

    /** Renames instructions for the given thread. Also handles serializing
     * instructions.
     */
    void renameInsts(ThreadID tid);
    /** Send one renamed operation through the normal IEW/ROB output. */
    void sendToIEW(const DynInstPtr &inst, ThreadID tid);

#if USE_DASICS
    /** Distinct readable context-backed sources, in DASICS CSR mask order. */
    uint64_t dasicsLoadSourceMask(const DynInstPtr &inst, ThreadID tid) const;
    /** Exclude owners requiring a different dispatch or replay protocol. */
    bool canBorrowDest(const DynInstPtr &inst) const;
    // Valid only for this Rename attempt. A stalled owner selects again.
    struct BorrowSource
    {
        RegId reg;
        PhysRegIdPtr phys;
    };
    /** Select a committed hold and its currently readable restore mapping. */
    std::optional<BorrowSource> dasicsBorrowSource(const DynInstPtr &inst,
                                                   ThreadID tid,
                                                   unsigned idx) const;
    /** Time a loan from the first eligible cycle without reserving it. */
    bool waitForRegLoan(const DynInstPtr &inst, ThreadID tid,
                        const BorrowSource &source, uint8_t delay);
    /** Arm next-cycle feedback on the first AUTO decision for this owner. */
    uint8_t autoRegLoanDelay(const DynInstPtr &inst, ThreadID tid,
                             const RegId &source);
    /** Retire this SAVE independently of any earlier SQ capture. */
    void retireDasicsSave(ThreadID tid, InstSeqNum save_sn);
    /** Observe a failed allocation for a destination or a restored source. */
    void traceRegWait(const DynInstPtr &head, RegClassType bank,
                      const RegId *restore = nullptr) const;
    /** Apply an authorized request, or stall until the slots are reusable. */
    bool handleDasicsRename(const DynInstPtr &inst, ThreadID tid);
    void setRegLoanPolicy(ThreadID tid, InstSeqNum seq_num,
                          std::optional<StaticInst::RegLoanPolicy> policy);
    /** Apply a trusted protect or clear request to this thread's mappings. */
    Fault applyRegRequest(const DynInstPtr &inst, ThreadID tid,
                          const StaticInst::RegProtectionRequest &request);
    /** Restore the thread's saved GPR and FPR mappings for a trusted LEAVE. */
    void restoreProtectedRegs(const DynInstPtr &inst, ThreadID tid);
#endif

    /** Inserts unused instructions from a given thread into the skid buffer,
     * to be renamed once rename unblocks.
     */
    void skidInsert(ThreadID tid);

    /** Separates instructions from decode into individual lists of instructions
     * sorted by thread.
     */
    void sortInsts();

    /** Returns if all of the skid buffers are empty. */
    bool skidsEmpty();

    /** Updates overall rename status based on all of the threads' statuses. */
    void updateStatus();

    /** Switches rename to blocking, and signals back that rename has become
     * blocked.
     * @return Returns true if there is a status change.
     */
    bool block(ThreadID tid);

    /** Switches rename to unblocking if the skid buffer is empty, and signals
     * back that rename has unblocked.
     * @return Returns true if there is a status change.
     */
    bool unblock(ThreadID tid);

    /** Executes actual squash, removing squashed instructions. */
    void doSquash(const InstSeqNum &squash_seq_num, ThreadID tid);

    /** Removes a committed instruction's rename history. */
    void removeFromHistory(InstSeqNum inst_seq_num, ThreadID tid);

    /** Renames the source registers of an instruction. */
    void renameSrcRegs(const DynInstPtr &inst, ThreadID tid);

    /** Renames the destination registers of an instruction. */
    void renameDestRegs(const DynInstPtr &inst, ThreadID tid);

    /** Should we SerializeBefore the current instruction */
    void handleMiscRegWaW(DynInstPtr &inst, ThreadID tid);

    /** Calculates the number of free ROB entries for a specific thread. */
    int calcFreeROBEntries(ThreadID tid);

    /** Calculates the number of free IQ entries for a specific thread. */
    int calcFreeIQEntries(ThreadID tid);

    /** Calculates the number of free LQ entries for a specific thread. */
    int calcFreeLQEntries(ThreadID tid);

    /** Calculates the number of free SQ entries for a specific thread. */
    int calcFreeSQEntries(ThreadID tid);

    /** Returns the number of valid instructions coming from decode. */
    unsigned validInsts();

    /** Reads signals telling rename to block/unblock. */
    void readStallSignals(ThreadID tid);

    /** Checks if any stages are telling rename to block. */
    bool checkStall(ThreadID tid);

    /** Gets the number of free entries for a specific thread. */
    void readFreeEntries(ThreadID tid);

    /** Checks the signals and updates the status. */
    bool checkSignalsAndUpdate(ThreadID tid);

    /** Either serializes on the next instruction available in the InstQueue,
     * or records that it must serialize on the next instruction to enter
     * rename.
     * @param inst_list The list of younger, unprocessed instructions for the
     * thread that has the serializeAfter instruction.
     * @param tid The thread id.
     */
    void serializeAfter(InstQueue &inst_list, ThreadID tid);

#if USE_DASICS
    /** The operation whose mapping change is recorded in history. */
    enum class RenameKind : uint8_t
    {
        Normal,
        Load,
        Borrow,
        Proreg,
        Clear,
        Leave
    };
#endif

    /** One register's mapping change, used for squash and retirement. */
    struct RenameHistory
    {
#if USE_DASICS
        RenameHistory(RenameKind kind, InstSeqNum seq_num, const RegId &reg,
                      PhysRegIdPtr new_phys_reg, PhysRegIdPtr prev_phys_reg,
                      bool prev_unreadable)
            : instSeqNum(seq_num),
              archReg(reg),
              newPhysReg(new_phys_reg),
              prevPhysReg(prev_phys_reg),
              renameKind(kind),
              prevUnreadable(prev_unreadable)
        {}
#endif

        RenameHistory(InstSeqNum seq_num, const RegId &reg,
                      const UnifiedRenameMap::RenameInfo &mapping)
#if USE_DASICS
            : RenameHistory(RenameKind::Normal, seq_num, reg,
                            mapping.newPhysReg, mapping.prevPhysReg,
                            mapping.prevUnreadable)
#else
            : instSeqNum(seq_num),
              archReg(reg),
              newPhysReg(mapping.newPhysReg),
              prevPhysReg(mapping.prevPhysReg)
#endif
        {}

        /** The sequence number of the instruction that renamed. */
        InstSeqNum instSeqNum;
        /** The architectural register index that was renamed. */
        RegId archReg;
        /** New mapping; null denotes this register's DASICS context slot. */
        PhysRegIdPtr newPhysReg;
        /** Previous mapping, with the same context-slot encoding. */
        PhysRegIdPtr prevPhysReg;

#if USE_DASICS
        RenameKind renameKind;
        /** Whether the old RAT entry supplied zero for source reads. */
        bool prevUnreadable : 1;

        /** CPU::makeDasicsSave reserves the slot just before its borrower. */
        InstSeqNum
        borrowSaveSeqNum() const
        {
            assert(renameKind == RenameKind::Borrow && instSeqNum > 1);
            return instSeqNum - 1;
        }
#endif
    };

    /** Per-thread mapping history, youngest changes first. */
    std::list<RenameHistory> historyBuffer[MaxThreads];

#if USE_DASICS
    struct RegLoanPolicyState
    {
        // An absent override inherits the CPU policy, including after LEAVE.
        std::optional<StaticInst::RegLoanPolicy> current;
        struct Change
        {
            InstSeqNum seqNum;
            std::optional<StaticInst::RegLoanPolicy> previous;
        };
        // Only changes awaiting commit need an undo record, youngest first.
        std::list<Change> history;
        // Only the current head can wait; the deadline is valid for this SN.
        InstSeqNum waitingOwner = 0;
        Cycles deadline;

        // Predictor learning survives CFG/LEAVE and is private to each pool.
        SatCounter8 integerScore{2, 2};
        SatCounter8 floatingScore{2, 2};
        SatCounter8 &
        scoreFor(RegClassType bank)
        {
            assert(bank == IntRegClass || bank == FloatRegClass);
            return bank == IntRegClass ? integerScore : floatingScore;
        }

        struct Sample
        {
            InstSeqNum owner;
            RegClassType bank;
            Cycles decisionCycle;
        };
        // Each eligible AUTO owner observes its bank on the next tick.
        // Several immediate loans can start observations in the same cycle.
        std::vector<Sample> pendingSamples;
    };
    RegLoanPolicyState regLoanPolicies[MaxThreads];

    class RestoreState
    {
      private:
        // Integer slots span x1-x31 and floating-point slots span f0-f31.
        template <RegClassType Class, RegIndex FirstReg> struct Slots
        {
            static constexpr unsigned Count = 32 - FirstReg;
            PhysRegIdPtr mappings[Count] = {};
            std::bitset<Count> valid{};
            // Validity is independent of residency: a valid, null mapping
            // recovers from context memory; an unreadable caller reads zero.
            std::bitset<Count> savedUnreadable{};

            static RegIndex
            slotIndex(const RegId &reg)
            {
                assert(reg.is(Class));
                assert(reg.index() >= FirstReg &&
                       reg.index() < FirstReg + Count);
                return reg.index() - FirstReg;
            }

            void
            save(const RegId &reg, PhysRegIdPtr mapping, bool unreadable)
            {
                const auto slot = slotIndex(reg);
                assert(!valid.test(slot));
                assert(mapping ? mapping->is(Class)
                               : UnifiedRenameMap::isDasicsSaveReg(reg));
                mappings[slot] = mapping;
                savedUnreadable.set(slot, unreadable);
                valid.set(slot);
            }

            void
            undoSave(const RegId &reg, PhysRegIdPtr mapping)
            {
                const auto slot = slotIndex(reg);
                assert(valid.test(slot) && mappings[slot] == mapping);
                valid.reset(slot);
            }

            PhysRegIdPtr
            readableMapping(const RegId &reg) const
            {
                const auto slot = slotIndex(reg);
                return valid.test(slot) && !savedUnreadable[slot]
                           ? mappings[slot]
                           : nullptr;
            }

            template <class Consumer>
            void
            consumeAll(Consumer &consume)
            {
                while (valid.any()) {
                    const auto slot = findLsbSet(valid);
                    const auto mapping = mappings[slot];
                    consume(Class, FirstReg + slot, mapping,
                            savedUnreadable.test(slot));
                    valid.reset(slot);
                }
            }
        };

        Slots<IntRegClass, 1> intSlots;
        Slots<FloatRegClass, 0> floatSlots;

      public:
        PhysRegIdPtr
        readableSavedMapping(const RegId &reg) const
        {
            return reg.is(IntRegClass) ? intSlots.readableMapping(reg)
                                       : floatSlots.readableMapping(reg);
        }

        void
        moveToContextSlot(const RegId &reg, PhysRegIdPtr phys)
        {
            assert(UnifiedRenameMap::isDasicsSaveReg(reg) && phys &&
                   readableSavedMapping(reg) == phys);
            if (reg.is(IntRegClass)) {
                intSlots.mappings[intSlots.slotIndex(reg)] = nullptr;
            } else {
                floatSlots.mappings[floatSlots.slotIndex(reg)] = nullptr;
            }
        }

        bool
        hasValid(RegClassType cls) const
        {
            assert(cls == IntRegClass || cls == FloatRegClass);
            return cls == IntRegClass ? intSlots.valid.any()
                                      : floatSlots.valid.any();
        }

        void
        save(const RegId &reg, PhysRegIdPtr mapping, bool unreadable)
        {
            if (reg.is(IntRegClass)) {
                intSlots.save(reg, mapping, unreadable);
            } else {
                floatSlots.save(reg, mapping, unreadable);
            }
        }

        /** Undo a PROREG save without releasing the physical mapping. */
        void
        undoSave(const RegId &reg, PhysRegIdPtr mapping)
        {
            if (reg.is(IntRegClass)) {
                intSlots.undoSave(reg, mapping);
            } else {
                floatSlots.undoSave(reg, mapping);
            }
        }

        /** Consume saved mappings in ascending register order, GPRs first. */
        template <class Consumer>
        void
        consumeAll(Consumer &&consume)
        {
            intSlots.consumeAll(consume);
            floatSlots.consumeAll(consume);
        }
    };

    RestoreState restoreState[MaxThreads];

    // Only ProtectedP must retain the previous mapping on the first
    // committed overwrite. Later writes displace ordinary guest mappings.
    enum class CandidateState : uint8_t
    {
        Inactive,
        ProtectedP,    // The caller's P is still the committed mapping.
        ProtectedSlot, // A captured or inherited slot owns the caller's value.
        Held,          // The caller's P was displaced and can be lent.
        Reserved       // A SAVE has reserved P but has not taken over yet.
    };

    // Committed eligibility survives a speculative LEAVE consuming the slot.
    struct SaveCandidate
    {
        CandidateState state = CandidateState::Inactive;

        bool
        isProtected() const
        {
            return state != CandidateState::Inactive;
        }
    };
    // Protection applies to every thread even when borrowing is disabled.
    // Only the single-threaded loan path may assume thread zero.
    using CandidateTable =
        std::array<SaveCandidate, UnifiedRenameMap::NumDasicsSaveRegs>;
    std::vector<CandidateTable> committedCandidates;

    SaveCandidate &
    saveCandidate(const RegId &reg, ThreadID tid = 0)
    {
        const auto index = UnifiedRenameMap::dasicsSaveRegIndex(reg);
        return committedCandidates.at(tid)[index];
    }

    // Capture detaches P from the restore slot. Its reservation must keep
    // the physical identity until retirement or squash cleanup.
    struct PendingBorrow
    {
        PhysRegIdPtr phys;
        // DASICS mask bit of the protected source, not the destination.
        uint8_t archId;
        // A surviving SAVE keeps its reservation even if its owner is gone.
        bool borrowerSquashed = false;
        bool saveRetired = false;

        PendingBorrow(const RegId &reg, PhysRegIdPtr phys)
            : phys(phys), archId(UnifiedRenameMap::dasicsMaskBit(reg))
        {
            assert(reg.getNumPinnedWrites() == 0 && archReg() == reg);
        }

        RegId
        archReg() const
        {
            // The physical register supplies the immutable ISA class only.
            // Its index and pending writes belong to the borrower.
            assert(archId && archId <= UnifiedRenameMap::NumDasicsSaveRegs);
            const auto reg = phys->regClass()[archId % 32];
            assert(UnifiedRenameMap::dasicsMaskBit(reg) == archId);
            return reg;
        }

        /** Return the live owner of this SAVE, or zero after its squash. */
        InstSeqNum borrowerSeqNum(InstSeqNum save_sn) const;
    };

    InstSeqNum
    candidateGeneration(const RegId &reg)
    {
        return saveCandidate(reg).isProtected()
                   ? borrowBanks[reg.classValue()].generation
                   : 0;
    }

    InstSeqNum
    borrowGeneration(const PendingBorrow &borrow)
    {
        return candidateGeneration(borrow.archReg());
    }

    SaveCandidate &reservedCandidate(ThreadID tid, InstSeqNum save_sn,
                                     const PendingBorrow &borrow);
    void moveBorrowToSlot(ThreadID tid, InstSeqNum save_sn,
                          PendingBorrow &borrow);
    void freeAbandonedBorrow(ThreadID tid, InstSeqNum save_sn,
                             const PendingBorrow &borrow);

    // Map membership represents an occupied backup slot. Only a pending
    // write can outlive a committed use of the caller's old value.
    struct SaveBackup
    {
        enum class State : uint8_t
        {
            PendingConsumed = 0,
            PendingNeeded = 1,
            RecoveredNoPA = 2,
            RecoveredWithPA = 3
        };

        const InstSeqNum save;

        explicit SaveBackup(InstSeqNum sn) : save(sn) {}

        State
        state() const
        {
            return status;
        }

        bool
        needsValue() const
        {
            return status != State::PendingConsumed;
        }

        bool
        isRecovered() const
        {
            return status == State::RecoveredNoPA ||
                   status == State::RecoveredWithPA;
        }

        bool
        hasOriginalPA() const
        {
            return status == State::RecoveredWithPA;
        }

        void
        consumePending()
        {
            assert(status == State::PendingNeeded);
            status = State::PendingConsumed;
        }

        void
        recover(RegVal bits, std::optional<Addr> original_pa)
        {
            assert(status == State::PendingNeeded);
            value = bits;
            if (original_pa) {
                pa = *original_pa;
                status = State::RecoveredWithPA;
            } else {
                status = State::RecoveredNoPA;
            }
        }

        RegVal
        recoveredValue() const
        {
            assert(isRecovered());
            return value;
        }

        Addr
        originalPA() const
        {
            assert(hasOriginalPA());
            return pa;
        }

      private:
        State status = State::PendingNeeded;
        // Validity is encoded by status. Zero is valid for either payload.
        RegVal value = 0;
        Addr pa = 0;
    };
    // RegId includes the bank. The SAVE tag survives LEAVE and inheritance
    // of a not-yet-read slot by a later protection generation.
    std::map<RegId, SaveBackup> backups[MaxThreads];
    using BorrowMap = std::map<InstSeqNum, PendingBorrow>;
    struct BorrowBank
    {
        // After capture the restore slot no longer owns P, but this entry
        // remains until the borrower retires or is cleaned up.
        BorrowMap bySave;
        // One nonempty PROREG per bank is allowed between LEAVEs.
        InstSeqNum generation = 0;
        unsigned limit = 0;
        bool
        validGeneration(InstSeqNum save_sn) const
        {
            return generation && generation < save_sn;
        }

        bool
        full() const
        {
            return limit && bySave.size() >= limit;
        }
        void reserve(InstSeqNum save_sn, const BorrowSource &source,
                     SaveCandidate &candidate);
    };
    // The probe supports one hardware thread. GPR and FPR reservations have
    // independent ownership even when their bank-local PR indices coincide.
    static_assert(IntRegClass == 0 && FloatRegClass == 1);
    std::array<BorrowBank, 2> borrowBanks;
    bool recoveryInSlot(const PendingBorrow &borrow) const;
    bool hasReserved(ThreadID tid) const;
    const BorrowMap::value_type *oldestBorrow(bool awaiting_recovery) const;
    const bool dasicsSaveProbe;
    const unsigned numBorrowCandidates;
#endif

    /** Pointer to CPU. */
    CPU *cpu;

    /** Pointer to main time buffer used for backwards communication. */
    TimeBuffer<TimeStruct> *timeBuffer;

    /** Wire to get IEW's output from backwards time buffer. */
    TimeBuffer<TimeStruct>::wire fromIEW;

    /** Wire to get commit's output from backwards time buffer. */
    TimeBuffer<TimeStruct>::wire fromCommit;

    /** Wire to write infromation heading to previous stages. */
    TimeBuffer<TimeStruct>::wire toDecode;

    /** Rename instruction queue. */
    TimeBuffer<RenameStruct> *renameQueue;

    /** Wire to write any information heading to IEW. */
    TimeBuffer<RenameStruct>::wire toIEW;

    /** Decode instruction queue interface. */
    TimeBuffer<DecodeStruct> *decodeQueue;

    /** Wire to get decode's output from decode queue. */
    TimeBuffer<DecodeStruct>::wire fromDecode;

    /** Queue of all instructions coming from decode this cycle. */
    InstQueue insts[MaxThreads];

    /** Skid buffer between rename and decode. */
    InstQueue skidBuffer[MaxThreads];

    /** Rename map interface. */
    UnifiedRenameMap *renameMap[MaxThreads];

    /** Free list interface. */
    UnifiedFreeList *freeList;

    /** Hold phys regs to be released after squash finish */
    std::vector<PhysRegIdPtr> freeingInProgress[MaxThreads];

    /** Pointer to the list of active threads. */
    std::list<ThreadID> *activeThreads;

    /** Pointer to the scoreboard. */
    Scoreboard *scoreboard;

    /** Count of instructions in progress that have been sent off to the IQ
     * and ROB, but are not yet included in their occupancy counts.
     */
    int instsInProgress[MaxThreads];

    /** Count of Load instructions in progress that have been sent off to the
     * IQ and ROB, but are not yet included in their occupancy counts.
     */
    int loadsInProgress[MaxThreads];

    /** Count of Store instructions in progress that have been sent off to the
     * IQ and ROB, but are not yet included in their occupancy counts.
     */
    int storesInProgress[MaxThreads];

    /** Variable that tracks if decode has written to the time buffer this
     * cycle. Used to tell CPU if there is activity this cycle.
     */
    bool wroteToTimeBuffer;

    /** Structures whose free entries impact the amount of instructions that
     * can be renamed.
     */
    struct FreeEntries
    {
        unsigned iqEntries;
        unsigned robEntries;
        unsigned lqEntries;
        unsigned sqEntries;
    };

    /** Per-thread tracking of the number of free entries of back-end
     * structures.
     */
    FreeEntries freeEntries[MaxThreads];

    /** Records if the ROB is empty. In SMT mode the ROB may be dynamically
     * partitioned between threads, so the ROB must tell rename when it is
     * empty.
     */
    bool emptyROB[MaxThreads];

    /** Source of possible stalls. */
    struct Stalls
    {
        bool iew;
        bool commit;
    };

    /** Tracks which stages are telling decode to stall. */
    Stalls stalls[MaxThreads];

    /** The serialize instruction that rename has stalled on. */
    DynInstPtr serializeInst[MaxThreads];

    /** Records if rename needs to serialize on the next instruction for any
     * thread.
     */
    bool serializeOnNextInst[MaxThreads];

    /** Delay between iew and rename, in ticks. */
    int iewToRenameDelay;

    /** Delay between decode and rename, in ticks. */
    int decodeToRenameDelay;

    /** Delay between commit and rename, in ticks. */
    unsigned commitToRenameDelay;

    /** Rename width, in instructions. */
    unsigned renameWidth;

    /** The index of the instruction in the time buffer to IEW that rename is
     * currently using.
     */
    unsigned toIEWIndex;

    /** Whether or not rename needs to block this cycle. */
    bool blockThisCycle;

    /** Whether or not rename needs to resume a serialize instruction
     * after squashing. */
    bool resumeSerialize;

    /** The number of threads active in rename. */
    ThreadID numThreads;

    /** The maximum skid buffer size. */
    unsigned skidBufferMax;

    /** Enum to record the source of a structure full stall.  Can come from
     * either ROB, IQ, LSQ, and it is priortized in that order.
     */
    enum FullSource
    {
        ROB,
        IQ,
        LQ,
        SQ,
        NONE
    };

    /** Function used to increment the stat that corresponds to the source of
     * the stall.
     */
    void incrFullStat(const FullSource &source);

    struct RenameStats : public statistics::Group
    {
        static std::string statusStrings[ThreadStatusMax];
        static std::string statusDefinitions[ThreadStatusMax];

        RenameStats(statistics::Group *parent);
        void resetStats() override;
        void recordRegShortage(ThreadID tid, InstSeqNum owner);
        void recordRegStall();

        /** Stat for total number of cycles spent in each rename state */
        statistics::Vector status;
        /** Stat for total number of renamed instructions. */
        statistics::Scalar renamedInsts;
        /** Stat for total number of squashed instructions that rename
         * discards. */
        statistics::Scalar squashedInsts;
        /** Stat for total number of times that the ROB starts a stall in
         * rename. */
        statistics::Scalar ROBFullEvents;
        /** Stat for total number of times that the IQ starts a stall in
         *  rename. */
        statistics::Scalar IQFullEvents;
        /** Stat for total number of times that the LQ starts a stall in
         *  rename. */
        statistics::Scalar LQFullEvents;
        /** Stat for total number of times that the SQ starts a stall in
         *  rename. */
        statistics::Scalar SQFullEvents;
        /** Stat for total number of times that rename runs out of free
         *  registers to use to rename. */
        statistics::Scalar fullRegistersEvents;
        statistics::Scalar regShortageInsts;
        statistics::Scalar regShortageCycles;
        statistics::Scalar regStallCycles;
        /** Stat for total number of renamed destination registers. */
        statistics::Scalar renamedOperands;
        /** Stat for total number of source register rename lookups. */
        statistics::Scalar lookups;
        statistics::Scalar intLookups;
        statistics::Scalar fpLookups;
        statistics::Scalar vecLookups;
        statistics::Scalar vecPredLookups;
        statistics::Scalar matLookups;
        /** Stat for total number of committed renaming mappings. */
        statistics::Scalar committedMaps;
        /** Stat for total number of mappings that were undone due to a
         *  squash. */
        statistics::Scalar undoneMaps;
        /** Number of serialize instructions handled. */
        statistics::Scalar serializing;
        /** Number of instructions marked as temporarily serializing. */
        statistics::Scalar tempSerializing;
        /** Number of instructions inserted into skid buffers. */
        statistics::Scalar skidInsts;
        /** Number of registers freed and written back to integer free list*/
        statistics::Scalar intReturned;
        /** Number of registers freed and written back to floating point free list*/
        statistics::Scalar fpReturned;

        // In-order Rename cannot retry an older owner after a younger one.
        // Prefixes share their owner's identity, even across register banks.
        std::array<std::optional<InstSeqNum>, MaxThreads> lastShortageOwner{};
        // A cycle counts once across all slots and threads of this stage.
        Tick lastShortageTick = MaxTick;
        Tick lastStallTick = MaxTick;
    } stats;
};

} // namespace o3
} // namespace gem5

#endif // __CPU_O3_RENAME_HH__
