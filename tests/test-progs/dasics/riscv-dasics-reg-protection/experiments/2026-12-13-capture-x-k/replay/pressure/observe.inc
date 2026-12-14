// SPDX-License-Identifier: BSD-3-Clause
// This file is included in the marker listener's anonymous namespace.
FILE *stream = nullptr;
FILE *timeline = nullptr;
using U = unsigned long long;
#include "margins.inc"
U ordinal = 0;
U digest = 14695981039346656037ULL;
U lastSave = 0;
unsigned remaining = 0;
debug::Flag *flags[4];
bool chroma = false;

// Record the protected leaf for all policies, even when there is no loan.
// The same body is linked at the same addresses in both gate ELFs.
inline bool
inBody(const DynInstPtr &i)
{
    if (!chroma) {
        return false;
    }
    const Addr pc = i->pcState().instAddr();
    return pc >= 0xb7430 && pc < 0xb76e8;
}

void
toggle(bool on)
{
    for (auto *f : flags) {
        if (on) {
            f->enable();
        } else {
            f->disable();
        }
    }
}

void
stage(const DynInstPtr &i, char k)
{
    std::fprintf(timeline, "%llu,%c,%llu,%#llx,%llu,%d\n", U(curTick()), k,
                 U(i->seqNum), U(i->pcState().instAddr()),
                 U(i->dasicsPrefixOwner),
                 int(i->isDasicsSave() && i->srcRegIdx(0).is(IntRegClass) &&
                     i->srcRegIdx(0).index() == 8));
}

void
onRename(const DynInstPtr &i)
{
    sampleRename(i);
    // Include the second c.add and its consumers even if no SAVE was
    // injected in the previous 160 committed guest instructions.
    const auto pc = i->pcState().instAddr();
    if (i->isDasicsSave() || (chroma && (pc == 0xb7430 || pc == 0xb754e))) {
        if (!remaining) {
            toggle(true);
        }
        lastSave = i->seqNum;
        remaining = 160;
    }
    if (remaining || inBody(i) || i->isDasicsLoad()) {
        stage(i, 'R');
    }
}

void
onWriteback(const DynInstPtr &i)
{
    if ((!remaining && !inBody(i)) || i->isSquashed() || !i->isExecuted() ||
        i->getFault() != NoFault) {
        return;
    }
    for (int n = 0; n < i->numDestRegs(); ++n) {
        auto p = i->renamedDestIdx(n);
        // ToCommit is before wakeDependents decrements the pending count.
        if (p && (p->is(IntRegClass) || p->is(FloatRegClass)) &&
            p->getNumPinnedWritesToComplete() == 1) {
            stage(i, 'W');
            return;
        }
    }
}

void
regs(const DynInstPtr &i, bool dest)
{
    const int count = dest ? i->numDestRegs() : i->numSrcRegs();
    for (int n = 0; n < count; ++n) {
        auto p = dest ? i->renamedDestIdx(n) : i->renamedSrcIdx(n);
        if (p && (p->is(IntRegClass) || p->is(FloatRegClass))) {
            std::fprintf(stream, "%c%u ", p->is(IntRegClass) ? 'G' : 'F',
                         unsigned(p->index()));
        }
    }
}

void
onRetire(const DynInstPtr &i)
{
    sampleCommit(i);
    const bool prefix = i->isDasicsSave() || i->isDasicsLoad();
    const auto pc = i->pcState().instAddr();
    if (!prefix) {
        ++ordinal;
        digest = (digest ^ U(pc)) * 1099511628211ULL;
    }
    if (remaining || prefix || inBody(i) || i->isDasicsSaveBorrower() ||
        (pc >= firstMarker && pc <= lastMarker && markers.count(pc))) {
        const char k = i->isDasicsSave()           ? 'S'
                       : i->isDasicsLoad()         ? 'L'
                       : i->isDasicsSaveBorrower() ? 'B'
                                                   : 'G';
        U restore = 0;
#if CAPTURE_MODEL
        restore = i->dasicsRestoreSave;
#endif
        std::fprintf(
            stream,
            "%llu,%llu,%#llx,%c,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%llu,%s,",
            U(curTick()), U(i->seqNum), U(pc), k, U(i->dasicsPrefixOwner),
            U(i->dasicsBorrowSave), restore, ordinal, digest,
            prefix ? 0ULL : U(i->fetchTick + i->renameEndTick),
            U(i->firstIssue), U(i->pcState().microPC()),
            i->staticInst->getName().c_str());
        regs(i, false);
        std::fputc(',', stream);
        regs(i, true);
        std::fputc('\n', stream);
    }
    // The first younger commit also bounds an orphaned, squashed SAVE.
    // Keep more than a full ROB of younger commits for path matching.
    if (remaining && i->seqNum > lastSave && !--remaining) {
        toggle(false);
    }
}

ProbeListenerArgFunc<DynInstPtr> stageRename("loan-rename", onRename);
ProbeListenerArgFunc<DynInstPtr> stageWriteback("loan-writeback", onWriteback);

int
setupProfile(SimObject *cpu, const char *path)
{
    chroma = std::getenv("TARGET_CHROMA") != nullptr;
    std::string base(path);
    base.resize(base.find_last_of('/') + 1);
    core = dynamic_cast<o3::CPU *>(cpu);
    if (!core || std::sscanf(std::getenv("XK_BOUNDS"), "%llu,%llu", &lowPc,
                             &highPc) != 2) {
        return 6;
    }
    marginBase = base;
    stream = std::fopen((base + "path.csv").c_str(), "w");
    timeline = std::fopen((base + "timeline.csv").c_str(), "w");
    if (!stream || !timeline) {
        return 4;
    }
    std::fputs("tick,sn,pc,kind,owner,save,restore,ordinal,digest,rename,"
               "issue,upc,op,src,dst\n",
               stream);
    std::fputs("tick,stage,sn,pc,owner,s0\n", timeline);
    flags[0] = debug::findFlag("O3RegPressure");
    flags[1] = debug::findFlag("O3RegProgress");
    flags[2] = debug::findFlag("FreeList");
    flags[3] = debug::findFlag("IEW");
    for (auto *f : flags) {
        if (!f || f->tracing()) {
            return 5;
        }
    }
    auto *pm = cpu->getProbeManager();
    return pm->addListener("Rename", stageRename) &&
                   pm->addListener("ToCommit", stageWriteback)
               ? 0
               : 6;
}
