# 429.mcf – primal_bea_mpp, test workload

The reference links the unmodified SPEC RV64 objects with wrappers around
the file reader and the pricing call. QEMU consumes the official test
`inp.in`. Immediately after the original reader returns, the wrapper records
the normalized network with 11,972 nodes (including its root) and 102,404
arcs. Array indices replace process pointers. The reference runs the ordinary
solver for 256 real calls to `primal_bea_mpp`, logging the selected arc index
and signed reduced cost for each. All 256 selected indices differ.

The replay bypasses the initial text parsing by reconstructing the graph
before the solver starts. It uses the original initialization, simplex loop,
tree update, pricing, and basket sorting objects. Each invocation computes
the next real solver state. Timing starts at the first instruction of
`mcf_gate` and the per-call window ends at the first continuation instruction
in `mcf_invoke`. The prefix exits after writing the 256th selection. This
measures the solver prefix and does not represent end-to-end SPEC runtime.

The hardware ELF and the ordinary replay share byte-identical untrusted
code from `pbeampp.o`, including the recursive `sort_basket`. The gate grants
read access to the live node and arc arrays, read/write access to the
private basket and result state, and read/write access to a separate 64 KiB
stack. The 512-byte context has a separate page outside those ranges.
The assembly uses the repository's full integer and FP callee-saved
protection and both CLR operations, with default policy. No guest
recompilation is needed to change experimental x or K.

## Reproduction and evidence

Run from the copied `pilots/mcf/` directory in a fresh batch. Set
`SPEC_DIR` to the absolute SPEC root containing `riscv-mcf`. The script
reuses the ordinary objects and QEMU test results. The build script calls
`verify.py` via `/usr/bin/python3`, which must have pyelftools installed.

```bash
set -euo pipefail
export SPEC_DIR="$V5_SPEC_ROOT"
mkdir guest
bash build.sh run01
cp run01/manifest.json manifest.json
```

The verifier requires an existing `guest/` directory for the guest-visible
working directory. It writes the manifest in `run01/`. Copy it up one
level for the measurement runner.

In the original batch `run01/capture/selected.bin` and
`run01/replay/selected.bin` matched in all 4,096 bytes. The direct replay
exercises the same body and stack without executing custom instructions.
The hardware path must match the capture file with each marker retiring
256 times. The separate full QEMU test passed both official comparisons
for the unmodified application.
