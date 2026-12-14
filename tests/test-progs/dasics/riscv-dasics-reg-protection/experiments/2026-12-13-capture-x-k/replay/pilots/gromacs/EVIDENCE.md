# GROMACS test, first complete inl1130_ call

The initial candidate inl0300_ did not appear in the observed test prefix.
The QEMU test reached inl1130_. A second screen linked wrappers for inl0300_, inl1120_, inl1130_, and
inl3300_ against the ordinary SPEC objects. All first 36 observed calls
among these four names were inl1130_ (`survey/survey.err`). This selection
does not rule out other calls later in the run. The target uses seven integer
and twelve floating-point callee-saved registers in the ordinary executable.
The inner path includes single-precision square roots, divisions, and
multiply-adds. Actual loans require the O3 simulation.

The reference wrapper stops after the original first inl1130_ returns on
the official test input. It records the 17 pass-by-reference arguments,
then the post-call state of fshift, faction, Vc and Vnb. Variable-length
arrays span index zero through the last position addressable by the
neighbor lists. One invocation has 170 outer entries and 8,302 neighbor
interactions. The replay restores these captured arrays into aligned
private buffers. It is a single-call replay, with its own address layout,
cache state and caller register history. It does not time a whole SPEC run.

The 1,938-byte body in the guest comes from the ordinary gromacs.elf and
keeps the three original PC-relative float constant displacements.
The capture executable has the same instructions with only three relocated
constant offsets. The three constants are also checked. The plain replay
uses the same kernel bytes, standalone buffers and stack as the hardware
replay. QEMU matches all 164,612 reference output bytes. The hardware gate
protects s0–s11 and fs0–fs11, clears t0–t6 and ft0–ft6, and passes a0–a7
plus nine pointers on the private stack. Its data bounds grant read-only
access to inputs and constants, read/write access to output buffers and
stack, and exclude the 512-byte trusted context. The gate interval starts
at the first gate instruction and ends at the caller's continuation.

## Reproduction

Run from the copied `pilots/gromacs/` directory in a fresh batch. Set
`GROMACS` to the absolute `riscv-gromacs` case directory containing the
authorized ordinary ELF, objects and test input. The scripts use RISC-V
GCC, GFortran, QEMU user mode and Python with pyelftools. The final layout
keeps the original constant displacements outside executable jump bounds.

```bash
set -euo pipefail
export GROMACS="$V5_SPEC_ROOT/riscv-gromacs"
bash survey.sh
bash capture.sh
python3 -B package.py
python3 -B verify.py
```

The parent runner reads `manifest.json`. The compiler output, extracted
kernel, literals and captured data stay in the local batch.
