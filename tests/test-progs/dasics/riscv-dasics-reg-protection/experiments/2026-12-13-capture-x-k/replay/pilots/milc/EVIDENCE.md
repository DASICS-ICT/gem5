# 433.milc test – reunit_su3

The test invocation recorded **80,000** calls to `reunit_su3` and **zero** calls to
the original candidate `mult_su3_mat_hwvec` (`complete/visits.txt`). The full
capture program uses the standard test input `su3imp.in` and the original
ordinary benchmark objects. Only the call site in `reunitarize` is redirected
to the recorder and the original candidate's callers are counted by the
linker wrapper. The capture program ran to completion. Its stdout and stderr
are byte-identical to the ordinary QEMU test whose official specdiff
comparison passed (`build/run-qemu/test/result.json` in the MILC tree).

The pilot replays the **first 256 consecutive calls**. All matrices differ
and every matrix changes during the operation. Each captured input includes
a 144-byte matrix and the two incoming 64-bit deviation accumulators. The
reference records the resulting matrix, both resulting accumulators and
the sign-extended 64-bit return value. Ordinary direct replay in QEMU agrees
on all 43,008 result bytes. The incoming accumulators for calls 2–256 agree
with the preceding recorded outputs. The code of the original, captured,
direct-replay and gated kernels agrees over 686 bytes after checking and
normalizing the three AUIPC address pairs for the two constants and mutable
state. In the hardware gate, the untrusted domain has a private stack and
access to the current matrix, two writable accumulators and two read-only
constants. The trusted frame is 512 bytes on a separate aligned page.

The manifest uses the first gate instruction for start, the first instruction
of the relocated protected function for body, and the instruction immediately
after the gate call in main for end. Results characterize this replay and its
access pattern. Do not interpret them as a measurement of the whole application
or assume they cause register borrowing. The custom DASICS instructions run
only under gem5, not the QEMU reference path.

## Recheck

Run from the copied `pilots/milc/` directory in a fresh batch. Set
`V5_SPEC_ROOT` to the authorized SPEC tree containing `riscv-milc`, its
ordinary build objects and QEMU test results. Python requires pyelftools.

```bash
set -euo pipefail
MILC_PREFIX_ONLY=1 bash record.sh inputs
bash record.sh complete
bash build.sh guest
python3 -B verify.py --emit
```

The prefix and complete QEMU captures must agree on the first 256 calls.
Recheck with `python3 -B verify.py`. Generated assembly, ELF files,
captured data and benchmark outputs stay in the local batch.
