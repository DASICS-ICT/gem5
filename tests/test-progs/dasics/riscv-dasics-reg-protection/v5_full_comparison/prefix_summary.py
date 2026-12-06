# SPDX-License-Identifier: BSD-3-Clause
import csv
import json
import sys
from pathlib import Path


def tally(rows):
    counts = {
        kind: {
            bank: {stage: 0 for stage in ("inject", "retire")}
            for bank in ("G", "F")
        }
        for kind in ("SAVE", "LOAD")
    }
    for row in rows:
        counts[row["kind"]][row["bank"]][row["stage"]] += 1
    return counts


def read_counts(m5out):
    m5out = Path(m5out)
    armed = json.loads((m5out / "prefix-armed.json").read_text())
    assert armed["listeners"] == ["system.cpu.Rename", "system.cpu.Commit"]
    marks = json.loads((m5out / "prefix-checkpoints.json").read_text())
    with (m5out / "prefix-events.csv").open() as stream:
        rows = list(csv.DictReader(stream))
    assert marks and marks[-1]["events"] == len(rows)
    assert marks[-1]["cause"] in {
        "exiting with last active thread context",
        "semi:ADP_Stopped_ApplicationExit",
    }
    inflight = set()
    for row in rows:
        identity = (
            row["sn"],
            row["owner"],
            row["kind"],
            row["bank"],
            row["arch"],
        )
        if row["stage"] == "inject":
            assert identity not in inflight
            inflight.add(identity)
        else:
            assert row["stage"] == "retire"
            inflight.remove(identity)
    result = {"full": tally(rows)}
    roi = m5out / "roi.json"
    if roi.exists():
        bounds = json.loads(roi.read_text())
        first, last = (
            [s for s in marks if s["tick"] == bounds[key]]
            for key in ("start_tick", "end_tick")
        )
        assert len(first) == len(last) == 1
        assert (
            "workbegin" in first[0]["cause"] and "workend" in last[0]["cause"]
        )
        result["roi"] = tally(rows[first[0]["events"] : last[0]["events"]])
    return result


if __name__ == "__main__":
    for arg in sys.argv[1:]:
        print(arg, json.dumps(read_counts(arg), sort_keys=True))
