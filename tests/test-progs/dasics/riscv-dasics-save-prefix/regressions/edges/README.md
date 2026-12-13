# Concurrent SAVE boundary regressions

Run from the repository root with the current
`build/RISCV_DASICS/gem5.opt` and its matching generated headers. The native
probe uses private O3 fields and the opt build's tracing and assertion layout.
Use the C++ toolchain and Python development headers for that build.
`CXX`, `PYTHON_CONFIG`, and `CROSS_COMPILE` select the tools. The default
guest tool prefix is `riscv64-linux-gnu-`.

```sh
edges=tests/test-progs/dasics/riscv-dasics-save-prefix/regressions/edges
scratch=$(mktemp -d)
PYTHON_CONFIG=/usr/bin/python3-config bash "$edges/run.sh" "$scratch/run"
```

The runner requires a new output directory. It builds the probe and guest
ELFs there, records each simulation's log and trace, and exits successfully
only after all checks pass. All cases set the GPR and FPR limits to `0 0`
(unlimited) to reproduce the concurrent SAVE behavior.

| Case | What a pass establishes |
| --- | --- |
| `owner-only` | A one-entry ROB forces SAVE to retire before the faulting owner dispatches. The guest checks the recovered caller value and one trap. The trace checks owner rollback and one free-list enqueue/dequeue before reload. |
| `auto` | An uninterrupted guest exercises multiple same-cycle decisions. The checker matches decisions with next-cycle training or squash and verifies each bank's scores and free-register samples. |
| `partial-auto` | A native probe supplies five same-cycle decisions, squashes the youngest two, and checks the remaining three train against their respective banks. |
| `mixed-boundary` | The `mix` guest first runs to completion. A second run stops at a tick selected from its trace, where GPR and FPR borrowers share a bank-local physical index. The probe injects a squash between one SAVE and its owner, retires the surviving SAVE, and checks that the older borrower in the other bank stays blocked. |
| `reverse-capture` | The probe uses live GPR and FPR SQ entries with the same bank-local physical index. It captures the younger first and the older second at the same tick, verifies independent issue permissions, and checks that a retry uses the original data. |

The native tests stop immediately after their assertions. Their injected
boundaries verify Rename and IQ bookkeeping independently of the guest's
ability to generate that precise interleaving. To repeat the two trace checks
on a retained output directory, run
`python3 -B "$edges/check.py" "$scratch/run/auto" "$scratch/run"`.
