// SPDX-License-Identifier: BSD-3-Clause
// Sampling here observes successful Rename allocations, including earlier
// lanes of this cycle. Attach them to the correct Commit event by SAVE-free
// SN.
struct Sample
{
    U sn = 0;
    unsigned g = 0, f = 0;
};
Sample ring[65536];
struct Summary
{
    U ops = 0, gwrites = 0, fwrites = 0;
    U gpc = 0, fpc = 0, gsn = 0, fsn = 0;
    unsigned gmin = 1000, fmin = 1000;
    std::map<unsigned, U> gCount, fCount;
    void
    add(const DynInstPtr &i, Sample v)
    {
        ++ops;
        const U pc = i->pcState().instAddr();
        gwrites += i->numDestRegs(IntRegClass);
        fwrites += i->numDestRegs(FloatRegClass);
        if (v.g < gmin) {
            gmin = v.g;
            gpc = pc;
            gsn = v.sn;
        }
        if (v.f < fmin) {
            fmin = v.f;
            fpc = pc;
            fsn = v.sn;
        }
        ++gCount[v.g];
        ++fCount[v.f];
    }
    void
    dump(FILE *file, const char *set) const
    {
        std::fprintf(file, "%s,%llu,%llu,%llu,%u,%u,%#llx,%#llx,%llu,%llu\n",
                     set, ops, gwrites, fwrites, gmin, fmin, gpc, fpc, gsn,
                     fsn);
    }
} allBody, committedBody;
U lowPc, highPc;
o3::CPU *core = nullptr;
std::string marginBase;

bool
target(const DynInstPtr &i)
{
    auto pc = i->pcState().instAddr();
    return lowPc <= pc && pc < highPc && !i->isDasicsSave() &&
           !i->isDasicsLoad();
}
void
sampleRename(const DynInstPtr &i)
{
    if (target(i)) {
        const Sample v{i->seqNum, core->freeList.numFreeRegs(IntRegClass),
                       core->freeList.numFreeRegs(FloatRegClass)};
        ring[i->seqNum % 65536] = v;
        allBody.add(i, v);
    }
}
void
sampleCommit(const DynInstPtr &i)
{
    if (target(i)) {
        const auto &v = ring[i->seqNum % 65536];
        panic_if(v.sn != i->seqNum, "Missing matching Rename sample");
        committedBody.add(i, v);
    }
}
void
writeMargins()
{
    auto *file = std::fopen((marginBase + "margins.csv").c_str(), "wx");
    panic_if(!file, "Missing output file");
    std::fputs(
        "set,ops,g_dest,f_dest,g_free_min,f_free_min,g_pc,f_pc,g_sn,f_sn\n",
        file);
    allBody.dump(file, "renamed");
    committedBody.dump(file, "retired");
    std::fclose(file);
    auto *hist = std::fopen((marginBase + "histogram.csv").c_str(), "wx");
    panic_if(!hist, "Missing histogram");
    std::fputs("set,bank,remaining,n\n", hist);
    for (const auto *s : {&allBody, &committedBody}) {
        const auto id = (s == &allBody) ? "renamed" : "retired";
        for (const auto &[k, n] : s->gCount) {
            std::fprintf(hist, "%s,G,%u,%llu\n", id, k, n);
        }
        for (const auto &[k, n] : s->fCount) {
            std::fprintf(hist, "%s,F,%u,%llu\n", id, k, n);
        }
    }
    std::fclose(hist);
}
