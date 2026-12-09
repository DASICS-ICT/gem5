# Integer loan budget model

The isolated model starts at `b038384d36`. The CPU parameter
`dasicsIntLoanBudget` bounds the number of integer SAVE operations charged to
one retired, nonempty integer PROREG. A value of `-1` admits every eligible
SAVE. A value of `0` waits for ordinary allocation. Each hardware group uses
the same candidate set and order. Ordinary allocation always has priority.

All mappings protected by one PROREG share its dynamic instruction number.
The outstanding SAVE reserves the sole in-flight slot. Squashing the SAVE
cancels its reservation. Successful SAVE retirement consumes one unit even
when the original borrower is later squashed. The counter resets when the
next integer PROREG generation becomes eligible.

Run the following commands from a staged batch containing `model-src/`,
`observe/` and `sanity/`.

```sh
bash model-src/build.sh
bash sanity/run.sh
bash observe/boundary-smoke.sh
```

The build snapshots the pinned source, optionally reuses the repository's
build cache, applies the three-file patch, installs the two headers and
builds `model/build/RISCV_DASICS/gem5.opt`. Set `GEM5_REPO_DIR` when
staging outside the repository. Set `DASICS_BUDGET_EVENTS` to an absolute
CSV path to log reservations, cancellations, charges and the first denial
per generation. A charge tick records delivery of Commit feedback to Rename.
Join on the SAVE sequence number to retrieve the retirement tick.

The first regression checks the generation counter, reservation cancellation
and successful retirement. The second exercises a backup saved before the
measurement boundary. One path restores it with a LOAD, the other discards
it with an ordinary write. Both must identify the original SAVE.
