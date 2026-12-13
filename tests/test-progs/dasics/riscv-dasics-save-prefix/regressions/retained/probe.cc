// SPDX-License-Identifier: BSD-3-Clause
#include "base/logging.hh"
#include "cpu/o3/cpu.hh"

// Restart from the committed PC without changing the guest's page tables,
// architectural registers, or the branch predictor's redirect metadata.
extern "C" void
request_tc_squash()
{
    auto *cpu =
        dynamic_cast<gem5::o3::CPU *>(gem5::SimObject::find("system.cpu"));
    panic_if(!cpu, "Expected an O3 core at system.cpu");
    cpu->squashFromTC(0);
}
