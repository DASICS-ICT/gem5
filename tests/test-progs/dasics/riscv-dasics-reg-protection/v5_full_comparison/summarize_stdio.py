# SPDX-License-Identifier: BSD-3-Clause
"""Join ROI counts, exact prefix events and published call baselines."""

import csv
from pathlib import Path

from prefix_summary import read_counts

BATCH = Path(__file__).resolve().parent
FAMILY = BATCH.parents[3]
VARIANTS = ("old-sw", "old-hw", "new-sw", "new-off", "new-on")


def table(path):
    with path.open() as stream:
        return list(csv.DictReader(stream))


def main():
    rows = {
        v: {
            (r["case"], int(r["calls"])): r
            for r in table(BATCH / f"stdio/{v}/measurements/summary.csv")
        }
        for v in VARIANTS
    }
    # Total cycles in the published 2026-11-26-printf-roi.md full-policy table.
    archived = {
        ("printf", 1024): (693291 - 653355) / 1024,
        ("printf", 4096): (2773051 - 2613291) / 4096,
    }
    archived.update(
        {
            ("memcpy-" + r["bytes"], int(r["calls"])): float(
                r["saved_cycles_per_call"]
            )
            for r in table(
                FAMILY
                / "riscv-dasics-memcpy/experiments/2026-11-26-memcpy-roi.csv"
            )
        }
    )
    assert len(archived) == 14 and all(
        set(rows[v]) == set(archived) for v in VARIANTS
    )
    comparisons = []
    for key, historical in archived.items():
        case, calls = key
        obs = {v: rows[v][key] for v in VARIANTS}
        cycles = {v: int(obs[v]["cycles"]) for v in VARIANTS}
        result = BATCH / obs["new-on"]["result"]
        by_bank = read_counts(result.parent / "m5out")["roi"]
        events = {
            (stage, kind): sum(
                by_bank[kind][bank][stage] for bank in ("G", "F")
            )
            for kind in ("SAVE", "LOAD")
            for stage in ("inject", "retire")
        }
        for v, sw in (
            ("new-off", "new-sw"),
            ("old-hw", "old-sw"),
            ("new-on", "new-sw"),
        ):
            for field, usual, kind in (
                ("instructions", 81, None),
                ("loads", 24, "LOAD"),
                ("stores", 24, "SAVE"),
            ):
                observed = int(obs[sw][field]) - int(obs[v][field])
                expected = usual * calls - (
                    events["retire", kind] if v == "new-on" and kind else 0
                )
                if observed != expected:
                    raise ValueError(
                        f"{case} {calls} {v} {field}: saw {observed}, expected {expected}"
                    )
        old_save = (cycles["old-sw"] - cycles["old-hw"]) / calls
        new_save = (cycles["new-sw"] - cycles["new-on"]) / calls
        comparisons.append(
            dict(
                case=case,
                calls=calls,
                **{
                    v.replace("-", "_") + "_cycles_per_call": cycles[v] / calls
                    for v in VARIANTS
                },
                old_saved=old_save,
                off_saved=(cycles["new-sw"] - cycles["new-off"]) / calls,
                new_saved=new_save,
                net_change=new_save - old_save,
                archive_saved=historical,
                change_vs_archive=new_save - historical,
                new_saved_pct=100
                * (cycles["new-sw"] - cycles["new-on"])
                / cycles["new-sw"],
                old_saved_pct=100
                * (cycles["old-sw"] - cycles["old-hw"])
                / cycles["old-sw"],
                save_retired=events["retire", "SAVE"],
                load_retired=events["retire", "LOAD"],
                save_injected=events["inject", "SAVE"],
                load_injected=events["inject", "LOAD"],
            )
        )
    path = BATCH / "stdio-comparison.csv"
    with path.open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(comparisons[0]))
        writer.writeheader()
        writer.writerows(comparisons)
    print(f"PASS {len(comparisons)} stdio ROI pairings: {path}")


if __name__ == "__main__":
    main()
