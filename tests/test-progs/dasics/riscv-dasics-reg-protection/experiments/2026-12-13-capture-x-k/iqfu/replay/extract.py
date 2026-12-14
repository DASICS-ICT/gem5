# SPDX-License-Identifier: BSD-3-Clause
"""Select the archive tables from the paired traces and IQ measurements."""

import argparse
import csv
from pathlib import Path
from shutil import copyfile

import validate_prediction as prediction


def save(path, data):
    with path.open("x", newline="") as stream:
        writer = csv.DictWriter(
            stream, fieldnames=data[0], lineterminator="\n"
        )
        writer.writeheader()
        writer.writerows(data)


def extract_windows(raw):
    for mode in prediction.MODES:
        root = raw / "primary" / mode / "chroma"
        bodies = [
            int(r["tick"])
            for r in prediction.read(root / "m5out/committed.csv")
            if r["label"] == "body"
        ]
        assert len(bodies) == 256
        for r in prediction.read(root / "xk.csv.iqfu"):
            if int(r["call"]) > 4:
                break
            if r["call"] != "4":
                continue
            cycle = prediction.cycle(int(r["tick"]) - bodies[3])
            if 832 <= cycle <= 1020:
                yield dict(mode=mode, cycle=cycle, **r)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path, help="Completed IQ/FU run directory")
    parser.add_argument("tables", type=Path, help="New output directory")
    args = parser.parse_args()
    raw = args.run.resolve()
    prediction.OLD = raw.parent / "20261213-capture-x-k-01"
    group = prediction.previous_calls()
    bodies = {
        m: prediction.previous_bodies(m, group) for m in prediction.MODES
    }
    cohort, forecasts = [], []
    # Freeze the shape using only the original runs, before opening the
    # instrumented output. No direct FU measurements enter this filter.
    for call, target in sorted(group.items()):
        sample = dict(call=call, save=target["save"], owner=target["owner"])
        lags = []
        for offset in prediction.KEY:
            for mode in prediction.MODES:
                body = bodies[mode][call]
                inst = body[offset]
                ready = max(body[i].wb for i in inst.preds)
                lags.append(inst.issued - ready)
                sample[f"{mode}_src_ready_{offset}"] = ready
                sample[f"{mode}_issue_{offset}"] = inst.issued
        cohort.append(sample)
        if tuple(lags) != prediction.EXPECTED_LAGS:
            continue
        for mode in prediction.MODES:
            for offset, row in prediction.forecast(bodies[mode][call]).items():
                forecasts.append(
                    dict(mode=mode, call=call, offset=offset, **row)
                )
    tables = args.tables
    results = raw / "results"
    direct = [
        r
        for r in prediction.read(results / "targets.csv")
        if int(r["offset"]) in prediction.TARGETS
    ]
    tables.mkdir()
    save(tables / "cohort.csv", cohort)
    save(tables / "predictions.csv", forecasts)
    save(tables / "targets.csv", direct)
    save(tables / "observed4.csv", list(extract_windows(raw)))
    for name in ("witness1256", "arbitration4", "allocations4", "call4"):
        copyfile(results / f"{name}.csv", tables / f"{name}.csv")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Run without -O to enable verification.")
    main()
