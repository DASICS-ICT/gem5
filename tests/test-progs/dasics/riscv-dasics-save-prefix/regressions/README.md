# Per-bank SAVE admission regression

Run from the repository root with a built `build/RISCV_DASICS/gem5.opt`
and the RISC-V Linux cross toolchain on `PATH`. Use a new directory for
each batch. Each case retains its trace, configuration, statistics and log.

```sh
runner=tests/test-progs/dasics/riscv-dasics-save-prefix/regressions/run_limits.py
python3 -B "$runner" --run /path/to/new-batch
python3 -B "$runner" --replay /path/to/new-batch
```

`--jobs N` limits parallel cases. `--gem5 PATH` selects the simulator for
a fresh run. `CROSS_COMPILE` selects the guest toolchain prefix and defaults
to `riscv64-linux-gnu-`. Replay reads the archived ELFs and traces without
running gem5 or updating the batch. For an older batch without `guests/`,
the ELF paths recorded in its `config.ini` files must still be accessible.

Three guests exercise mixed GPR and FPR pressure, a taken branch, and a
recoverable exception. Each runs with the default, explicit `0 0`, `1 1`,
`2 4`, `0 2` and `2 0` limits. The default and explicit zero must agree
on whole-run cycles, ordered bank events and ROB insertions for each guest.
The mixed guest must block each finite bank under pressure. The branch and
exception cases require guest progress and check independent bank admissions
and squash cleanup at the settings that exercise them.

The nineteenth case moves the exception to write pair 4 at `1 1`. Its
faulting FPR owner must be discarded after its SAVE retires. A subsequent
FPR owner must obtain the single credit after trap entry, retire, and leave
the saved caller value recoverable. Passing these checks describes this O3
profile and these guests.

With capture-time issue, the `2 4` exception guest at pair 12 admits a GPR
while the FPR bank is full. A twentieth case at pair 18 checks the opposite
direction. Replay also supports the original 19-case archives.

To check an in-flight translation across a thread-context squash and an
ordinary load waiting for an older SAVE, use a fresh output directory.
The guest must restore captured words in both banks. The unrelated load
must retry once when the address becomes known.

```sh
suite=tests/test-progs/dasics/riscv-dasics-save-prefix
PYTHON_CONFIG=/usr/bin/python3-config bash "$suite/regressions/retained/run.sh" /path/to/new-batch
```
