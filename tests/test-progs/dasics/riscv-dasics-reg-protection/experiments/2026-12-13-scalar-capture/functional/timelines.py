# SPDX-License-Identifier: BSD-3-Clause
"""Extract the 63 single-register timelines from a completed full run."""

import configparser
import csv
import gzip
import re
import sys
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path


def one(pair):
    name, arch = pair
    bank = "FPR" if name == "fpr" else "PRF"
    t = out / (name + "-" + str(arch))
    cfg = configparser.ConfigParser(interpolation=None)
    cfg.read(t / "config.ini")
    period = cfg.getint(cfg["system.cpu"]["clk_domain"], "clock")
    assert cfg["system.cpu"]["dasicsMaxPendingBorrows"] == "0 0"
    kinds = (
        "save-inject",
        "save-capture",
        "save-resident",
        "borrow-wait",
        "borrow-release",
        "borrow-issue",
        "save-sq",
        "save-retire",
        "save-send",
        "save-complete",
        "load-result",
        "load-retire",
    )
    found = {}
    writeback = {}
    with gzip.open(t / "save-prefix.trace.gz", "rt") as trace:
        for l in trace:
            if "Sending instructions to commit, [sn:" in l:
                sn = int(re.search(r"\[sn:(\d+)\]", l)[1])
                writeback[sn] = int(l.split(":")[0]) // period
            if bank + " " not in l:
                continue
            m = re.search(bank + r" ([\w-]+) tid=0 (.*)$", l)
            if m and m[1] in kinds:
                assert m[1] not in found
                found[m[1]] = int(l.split(":")[0]) // period, {
                    k: int(v, 0)
                    for k, v in re.findall(r"(\w+)=(0x[0-9a-f]+|\d+)", m[2])
                }
    tick = {k: found[k][0] for k in kinds}
    fields = {k: found[k][1] for k in kinds}
    save = fields["save-inject"]["sn"]
    owner = save + 1
    phys = fields["save-inject"]["phys"]
    assert (
        fields["save-resident"]["arch"]
        == fields["load-retire"]["arch"]
        == arch
    )
    for k in kinds:
        if k.startswith("save-"):
            assert fields[k]["sn"] == save
        if "owner" in fields[k] and not k.startswith("load-"):
            assert fields[k]["owner"] == owner
    assert fields["borrow-release"]["save"] == save
    assert (
        fields["borrow-issue"]["phys"]
        == phys
        == fields["save-resident"]["phys"]
    )
    assert (
        fields["save-capture"]["data"]
        == fields["save-send"]["data"]
        == fields["load-result"]["value"]
    )
    assert (
        fields["save-resident"]["addr"]
        == fields["save-send"]["addr"]
        == fields["load-result"]["addr"]
    )
    assert tick["save-capture"] == tick["save-resident"] and tick[
        "borrow-release"
    ] == max(tick["save-capture"], tick["borrow-wait"])
    assert (
        tick["borrow-release"]
        <= tick["borrow-issue"]
        < writeback[owner]
        < tick["save-retire"]
        <= tick["save-send"]
        <= tick["save-complete"]
    )
    return dict(
        reg=("x" if name == "gpr" else "f") + str(arch),
        save=save,
        owner=owner,
        phys=phys,
        slot=hex(fields["save-send"]["addr"]),
        value=hex(fields["load-result"]["value"]),
        capture=tick["save-capture"],
        permit=tick["borrow-release"],
        issue=tick["borrow-issue"],
        wb=writeback[owner],
        retire=tick["save-retire"],
        send=tick["save-send"],
        ack=tick["save-complete"],
        restored=tick["load-result"],
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Verification requires Python assertions")
    out = Path(sys.argv[1])
    cases = [("gpr", i) for i in range(1, 32)] + [
        ("fpr", i) for i in range(32)
    ]
    with ProcessPoolExecutor(8) as pool:
        records = list(pool.map(one, cases))
    assert len({r["slot"] for r in records}) == 63
    writer = csv.DictWriter(
        sys.stdout, fieldnames=records[0], lineterminator="\n"
    )
    writer.writeheader()
    writer.writerows(records)
