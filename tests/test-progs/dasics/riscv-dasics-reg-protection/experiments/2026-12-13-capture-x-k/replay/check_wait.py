# SPDX-License-Identifier: BSD-3-Clause
import csv
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import regress as r

r.dest = r.B / "checks" / sys.argv[1]
r.dest.mkdir()
keys = "mode case G_charge G_wait ordinary wait_squash G_refund G_keep g_generations".split()
with (r.dest / "wait.csv").open("x") as out, ThreadPoolExecutor(4) as pool:
    w = csv.DictWriter(
        out,
        fieldnames=keys,
        lineterminator="\n",
        extrasaction="ignore",
        restval="0",
    )
    w.writeheader()
    for v in pool.map(
        r.run,
        [
            (m + "1" + k, c)
            for m in "RC"
            for k in ["1", "3", "U"]
            for c in ["budget", "rollback"]
        ],
    ):
        w.writerow(v)
