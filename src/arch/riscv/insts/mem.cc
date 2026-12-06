/*
 * Copyright (c) 2015 RISC-V Foundation
 * Copyright (c) 2017 The University of Virginia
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

#include "arch/riscv/insts/mem.hh"

#include <array>
#include <sstream>
#include <string>

#if USE_DASICS
#include "arch/generic/memhelpers.hh"
#include "arch/riscv/Dasics.hh"
#include "arch/riscv/mmu.hh"
#include "arch/riscv/regs/float.hh"
#include "arch/riscv/regs/int.hh"
#include "mem/packet_access.hh"

#endif
#include "arch/riscv/insts/static_inst.hh"
#include "arch/riscv/utility.hh"
#include "cpu/static_inst.hh"

namespace gem5
{

namespace RiscvISA
{

#if USE_DASICS
namespace
{

class DasicsContextAccess : public MemInst
{
  protected:
    DasicsContextAccess(const char *mnem, OpClass op_class, const RegId &reg)
        : MemInst(mnem, 0, op_class)
    {
        // Both banks transfer raw bits. The register class determines the
        // execution resource; an internal copy has no FP arithmetic effects.
        flags[reg.is(FloatRegClass) ? IsFloating : IsInteger] = true;
        flags[IsMicroop] = true;
        memAccessFlags = MMU::DoubleWordAlign;
    }

  public:
    Fault
    execute(ExecContext *, trace::InstRecord *) const override
    {
        panic("%s requires the O3 load/store queue", mnemonic);
    }

    // The guest instruction at this PC still follows the internal access.
    void
    advancePC(PCStateBase &) const override
    {}
    void
    advancePC(ThreadContext *) const override
    {}

    std::string
    generateDisassembly(Addr, const loader::SymbolTable *) const override
    {
        const auto &reg = isStore() ? srcRegIdx(0) : destRegIdx(0);
        return std::string(mnemonic) + "_" + registerName(reg);
    }
};

class DasicsSave final : public DasicsContextAccess
{
  private:
    RegId srcRegs[1];

  public:
    explicit DasicsSave(const RegId &arch_reg)
        : DasicsContextAccess("dasics_save",
                              arch_reg.is(FloatRegClass) ? FloatMemWriteOp
                                                         : MemWriteOp,
                              arch_reg),
          srcRegs{arch_reg}
    {
        setRegIdxArrays(reinterpret_cast<RegIdArrayPtr>(&DasicsSave::srcRegs),
                        nullptr);
        _numSrcRegs = 1;
        flags[IsStore] = true;
    }

    Fault
    initiateAcc(ExecContext *xc, trace::InstRecord *trace_data) const override
    {
        // Only Rename can construct this operation. Neither operand of a
        // guest store can select its address or its saved physical source.
        const Addr addr = xc->readMiscReg(MISCREG_DASICS_CONTEXT_BASE) +
                          dasicsSaveSlotOffset(srcRegIdx(0));
        auto *isa = static_cast<ISA *>(xc->tcBase()->getIsaPtr());
        Fault fault = dasicsMemAccessCheck(xc, addr, sizeof(uint64_t), true,
                                           isa->getDasicsVAddrBits());
        if (fault != NoFault) {
            return fault;
        }

        const uint64_t data = xc->getRegOperand(this, 0);
        return writeMemTimingLE(xc, trace_data, data, addr, memAccessFlags,
                                nullptr);
    }

    Fault
    completeAcc(PacketPtr, ExecContext *, trace::InstRecord *) const override
    {
        return NoFault;
    }
};

class DasicsLoad final : public DasicsContextAccess
{
  private:
    RegId destRegs[1];

  public:
    explicit DasicsLoad(const RegId &arch_reg)
        : DasicsContextAccess("dasics_load",
                              arch_reg.is(FloatRegClass) ? FloatMemReadOp
                                                         : MemReadOp,
                              arch_reg),
          destRegs{arch_reg}
    {
        setRegIdxArrays(
            nullptr, reinterpret_cast<RegIdArrayPtr>(&DasicsLoad::destRegs));
        _numDestRegs = 1;
        _numTypedDestRegs[arch_reg.classValue()] = 1;
        flags[IsLoad] = true;
    }

    Fault
    initiateAcc(ExecContext *xc, trace::InstRecord *trace_data) const override
    {
        const Addr slot_addr = xc->dasicsLoadSlotAddr();
        auto *isa = static_cast<ISA *>(xc->tcBase()->getIsaPtr());
        const Fault fault = xc->deferMemAccessFault(
            dasicsMemAccessCheck(xc, slot_addr, sizeof(uint64_t), false,
                                 isa->getDasicsVAddrBits()));
        if (fault != NoFault) {
            return fault;
        }

        uint64_t data;
        return initiateMemRead(xc, trace_data, slot_addr, data,
                               memAccessFlags);
    }

    Fault
    completeAcc(PacketPtr pkt, ExecContext *xc,
                trace::InstRecord *trace_data) const override
    {
        uint64_t data;
        getMemLE(pkt, data, trace_data);
        xc->setRegOperand(this, 0, data);
        return NoFault;
    }
};

template <class Op>
const StaticInstPtr &
contextAccessInst(const RegId &arch_reg)
{
    static constexpr unsigned num_gprs = int_reg::NumArchRegs;
    static const auto ops = [] {
        std::array<StaticInstPtr, num_gprs + float_reg::NumRegs> table;
        for (RegIndex i = 1; i < num_gprs; ++i) {
            table[i] = new Op(intRegClass[i]);
        }
        for (RegIndex i = 0; i < float_reg::NumRegs; ++i) {
            table[num_gprs + i] = new Op(floatRegClass[i]);
        }
        return table;
    }();
    const auto reg = dasicsSaveReg(arch_reg);
    const unsigned base = reg.is(FloatRegClass) ? num_gprs : 0;
    return ops[base + reg.index()];
}

} // anonymous namespace

const StaticInstPtr &
dasicsSaveInst(const RegId &arch_reg)
{
    return contextAccessInst<DasicsSave>(arch_reg);
}

const StaticInstPtr &
dasicsLoadInst(const RegId &arch_reg)
{
    return contextAccessInst<DasicsLoad>(arch_reg);
}
#endif

std::string
Load::generateDisassembly(Addr pc, const loader::SymbolTable *symtab) const
{
    std::stringstream ss;
    ss << mnemonic << ' ' << registerName(destRegIdx(0)) << ", " <<
        offset << '(' << registerName(srcRegIdx(0)) << ')';
    return ss.str();
}

std::string
Store::generateDisassembly(Addr pc, const loader::SymbolTable *symtab) const
{
    std::stringstream ss;
    if (_numSrcRegs == 1) {
        ss << mnemonic << ' ' << offset << '(' << registerName(srcRegIdx(0))
           << ")";
    } else {
        ss << mnemonic << ' ' << registerName(srcRegIdx(1)) << ", " <<
            offset << '(' << registerName(srcRegIdx(0)) << ')';
    }
    return ss.str();
}

} // namespace RiscvISA
} // namespace gem5
