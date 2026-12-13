# SPDX-License-Identifier: BSD-3-Clause
"""Recompute both microbenchmark comparisons from the per-call tables."""

import csv
from pathlib import Path
from statistics import mean

HERE = Path(__file__).resolve().parent


def read(path):
    with path.open(newline="") as stream:
        return list(csv.DictReader(stream))


def samples(folder, key, levels):
    calls = read(folder / "calls.csv")
    index = {(int(r[key]), r["variant"], int(r["call"])): r for r in calls}
    summary = read(folder / "paired.csv")
    assert len(index) == len(calls) == len(levels) * 2 * 36
    assert [int(r[key]) for r in summary] == levels
    for level, result in zip(levels, summary):
        groups = []
        for variant, suffix in (("retire", "_old"), ("capture", "_new")):
            rows = [index[level, variant, n] for n in range(1, 37)]
            measured = rows[4:]
            groups.append(measured)
            for field, expected in result.items():
                if field.endswith(suffix):
                    name = field.removesuffix(suffix)
                    values = [r[name] for r in measured]
                    if expected:
                        assert mean(map(int, values)) == float(expected), field
                    else:
                        assert not any(values), field
            for row in measured:
                issue = int(row["owner_issue"])
                assert int(row["save_sn"]) + 1 == int(row["owner_sn"])
                assert int(row["capture"]) <= issue
                early = issue < int(row["save_retire"])
                assert early == (variant == "capture")
        old, new = groups
        saved = [int(a["cycles"]) - int(b["cycles"]) for a, b in zip(old, new)]
        assert mean(saved) == float(result["saved"])
        pct = 100 * mean(saved) / float(result["cycles_old"])
        assert pct == float(result["saved_pct"])
        if "pairs" in result:
            assert int(result["pairs"]) == len(saved)
            assert int(result["min_saved"]) == min(saved)
            assert int(result["max_saved"]) == max(saved)
        yield level, old, new, saved


def main():
    if not __debug__:
        raise RuntimeError("Run without -O to enable assertions.")
    for n, old, new, delta in samples(HERE, "length", [0, 8, 16, 32, 64, 128]):
        assert set(delta) == {0 if n else 2}
        assert all(int(r["forward"]) == (n == 0) for r in new)
        if n:
            for field in ("dep_rename", "dep_issue"):
                assert all(a[field] == b[field] for a, b in zip(old, new))
    print("PASS chain: 192 pairs, only the empty chain saved cycles.")

    split = HERE.parent / "split"
    levels = [0, 1, 2, 4, 8, 16]
    hypothesis = read(split / "hypothesis.csv")
    assert [int(r["R"]) for r in hypothesis] == levels
    errors = []
    measurements = samples(split, "early_writes", levels)
    for result, sample in zip(hypothesis, measurements):
        count, old, new, delta = sample
        expected = count - 1
        errors.extend(abs(d - expected) for d in delta)
        for a, b, d in zip(old, new, delta):
            for row in (a, b):
                assert int(row["length"]) == 32
                assert int(row["available_before_save"]) == count
                assert int(row["renamed_before_save"]) == count
            assert int(a["wb_before_save"]) == 0
            assert int(b["wb_before_save"]) == count
            # This decomposition describes this trace, not a general law.
            gap = int(b["next_rename_from_save"]) + int(b["tail_gaps"])
            assert d == count - gap
        baseline = mean(int(r["cycles"]) for r in old)
        metrics = dict(
            pairs=len(delta),
            retire_cycles=baseline,
            capture_cycles=mean(int(r["cycles"]) for r in new),
            mean_saved=mean(delta),
            saved_pct=round(100 * mean(delta) / baseline, 4),
            min_saved=min(delta),
            max_saved=max(delta),
            predicted_R_minus_1=expected,
            observed_minus_prediction=mean(delta) - expected,
            exact_pairs=delta.count(expected),
            next_rename_minus_save_retire=mean(
                int(r["next_rename_from_save"]) for r in new
            ),
            mean_tail_gaps=mean(int(r["tail_gaps"]) for r in new),
            old_wb_before_save=0,
            new_wb_before_save=count,
        )
        for field, value in metrics.items():
            assert value == float(result[field]), (count, field)
    assert len(errors) == 192 and errors.count(0) == 48
    assert mean(errors) == 0.75 and max(errors) == 1
    print("PASS split: R - 1 matched 48/192 pairs, MAE 0.75 cycles.")


if __name__ == "__main__":
    main()
