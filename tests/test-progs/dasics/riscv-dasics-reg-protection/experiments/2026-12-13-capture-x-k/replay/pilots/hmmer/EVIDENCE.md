# 456.hmmer first 16 P7Viterbi calls

The launcher reads `manifest.json`. Its executable is `guest01/hw.elf`.
The argument vector and input match the local SPEC CPU2006 test case. The
ordinary caller generates the arguments in order. The wrapper returns the
score to the caller after each of the first 15 calls and exits after recording
the sixteenth. No chosen lengths or synthetic pressure instructions are used.

## Evidence and limits

- `guest01/reference.elf` calls the original function from the ordinary SPEC
  objects with its normal workspace and allocation path.
- `guest01/direct.elf` calls the isolated version directly on QEMU. Its
  767,720 output bytes equal `guest01/reference/viterbi.bin`. Each record
  contains its length, floating return bits, then the initialized columns of
  the four matrices for every row, excluding unused storage and padding.
  The 16 lengths were 315, 585, 3, 653, 305, 311, 884, 152, 253, 221, 473,
  352, 143, 92, 303 and 125.
- The private view reserves the maximum workspace up front. The original
  ResizePlan7Matrix helper takes its fast path. The ordinary test passes a
  null trace argument. Allocation, non-null traceback and stack guard
  failures in the isolated domain lead to an invalid instruction.
- The original and isolated P7Viterbi in the hardware binary have 360
  instructions each. 352 are byte-identical. Four guard address instructions
  and four direct calls use relocated targets. The two real helpers and
  guard constants stay inside the authorized regions. See `verify.py`.
- The call gate covers s0–s11 and fs0–fs11, clears t0–t6 and ft0–ft6, and
  uses a private 16 KiB stack with a distinct 512-byte frame at 0x167000.
  The first marker is the trusted call into the gate, the body marker is
  the first protected instruction, and the last marker resumes the caller.
  Output capture and generation of the next argument occur outside those
  windows. The range in the manifest includes the two internal helpers.
- These are QEMU and layout checks. Measured policy runs must independently
  match the 16 marker intervals, normal termination and the reference bytes.
  This is a bounded prefix of the real executable with isolated inputs and
  pre-sized workspace. It is not a full-program runtime measurement.

## Reproduction

Run from the copied `pilots/hmmer/` directory in a fresh batch. Set
`V5_SPEC_ROOT` to the authorized SPEC tree containing ordinary sources,
objects, and test input. With a RISC-V Linux toolchain and QEMU installed,
run the following commands.

```bash
set -euo pipefail
python3 -B build.py guest01
python3 -B verify.py
```

The scripts create `guest/` and the local `manifest.json`. Preserve the
same guest-visible paths for all policies. Disassemblies, compiler output,
inputs and captured results stay in the local batch.
