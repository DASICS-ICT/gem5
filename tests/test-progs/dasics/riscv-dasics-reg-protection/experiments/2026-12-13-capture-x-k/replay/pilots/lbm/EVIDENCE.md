# 470.lbm — RV64 replay of one complete collision

This pilot replays the first call of `LBM_performStreamCollide` from SPEC
CPU2006 test, after channel inlet/outlet preparation. The grid is unchanged
at 100 × 100 × 130, including all 498,440 solid cells and 801,560 fluid cells.
Each image includes two extra planes at each end. Each file is 214,400,000 B.

## Input and oracle

The original `main.o` and `lbm.o` are linked with a capture wrapper that
takes copies of both actual arguments and the entire destination grid
after the first call. It invokes the original function on every iteration
and finishes the normal test input of 20 iterations. The complete program's
stdout matched the prior QEMU run with a passing SPEC comparison. The
captured result differs from the initial destination. The exact original
body in the replay executable was also invoked directly on QEMU, where it
produced a byte-identical grid including all halo cells.

The replay guest uses `guest/hw.elf` with no additional arguments. It reads
the two snapshots, invokes the gate once, and writes the updated grid to
`collided.bin` for host comparison against `reference/collided.bin`.
`direct/collided.bin` is independent QEMU validation evidence. Direct QEMU
invocation does not execute the custom DASICS opcodes.

## Scope and gate

- The 1,338-byte collision body (385 static instructions) was copied from
  the installed RV64 executable. Its 18 PC-relative literal loads retain
  the native displacements. Both the body and the 144-byte literal pool
  were checked byte-for-byte after linking.
- The gate protects s0–s11 and fs0–fs11, clears t0–t6 and ft0–ft6, and
  saves the caller's GP, TP, SP, RA and FCSR in the trusted 512-byte frame.
  Literal pool and input are read-only. The destination and 16 KiB
  private stack are read-write. The frame resides on a separate page.
- The gate interval runs from `start_gate` (0x10858) to the return to its
  caller at `end_gate` (0x1084c). The body entry is 0x5834c. The return PC
  precedes the entry in address order. Match the markers by retirement.
- Report gate and post-return time separately. The latter includes the
  write of the full validation image. The host controls file setup.
  This replay starts from the captured arguments in new page-aligned
  allocations. It does not model warm-up from the original application,
  the other 19 iterations, or the original caller's register liveness.
  The static kernel writes all 12 saved FP registers. Dynamic loans
  and performance require measurements on the instrumented simulator.

## Reproduction

Run from the copied `pilots/lbm/` directory in a fresh batch.
Set `V5_SPEC_ROOT` to the authorized SPEC tree containing the RV64 LBM
build, input data and QEMU reference. Use the RV64 GNU compiler, binutils,
QEMU user mode and Python with pyelftools.

```bash
set -euo pipefail
python3 -B prepare.py build capture replay
```

The extraction checks the installed binary layout and rejects incompatible
builds. The runner reads the resulting `manifest.json`. Both 214,400,000 B
input images, output references and extracted code remain local.
