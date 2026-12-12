# SPDX-License-Identifier: BSD-3-Clause
"""Check the lifetime of each borrowed register against its own SAVE."""

import gzip
import re
from collections import Counter

from prefix_trace import require
from save_capture import SaveExecutions


def check_concurrent(
    trace, symbols, limits=None, *, regression=None, require_capture=False
):
    limits = (0, 0) if limits is None else tuple(limits)
    require(
        len(limits) == 2 and all(limit >= 0 for limit in limits),
        "Expected nonnegative GPR and FPR reservation limits",
    )
    caps = dict(zip(("PRF", "FPR"), limits))
    event = re.compile(r": (PRF|FPR) ([\w-]+) (.*)$")
    rob_insert = re.compile(r"\[sn:(\d+)\] Inserting PC .* into ROB")
    rob_squash = re.compile(
        r"\[tid:0\] Squashing instruction PC \S+, seq num (\d+)\."
    )
    store_writeback = re.compile(
        r"D-Cache: Writing back store idx:\d+ .* \[sn:(\d+)\]"
    )
    history_retire = re.compile(
        r"\[tid:0\] Retiring rename of reg -?\d+ "
        r"\((integer|floating_point)\), \[sn:(\d+)\]"
    )
    rename_squash = re.compile(
        r"\[tid:0\] \[squash sn:(\d+)\] Squashing instructions"
    )
    saves = {}
    owners = {}
    reserved = {}
    by_slot = {}
    results = {}
    guest_retired = set()
    squashed = set()
    written_stores = set()
    retired_sequences = {}
    reservation_peaks = Counter()
    blocked = set()
    admitted_at_peer_limit = set()
    first_retire = {}
    fields = re.compile(r"(\w+)=(0x[0-9a-f]+|\d+)\b")
    frame = symbols["context_frame"]

    def occupancy(bank):
        return sum(key[0] == bank for key in reserved)

    def release(save):
        key = saves[save]["key"]
        require(
            reserved.get(key) == save, f"Wrong release of {key} by SAVE {save}"
        )
        del reserved[key]

    executions = SaveExecutions()
    opener = gzip.open if trace.suffix == ".gz" else open
    with opener(trace, "rt") as stream:
        for order, line in enumerate(stream):
            if "Squashing instruction PC " in line:
                match = rob_squash.search(line)
                require(match, f"Malformed ROB squash: {line.strip()}")
                squashed.add(int(match[1]))
            elif "D-Cache: Writing back store " in line:
                match = store_writeback.search(line)
                require(match, f"Malformed store writeback: {line.strip()}")
                written_stores.add(int(match[1]))
            if saves:
                executions.observe(line, saves)
            if reserved and "Retiring rename of reg" in line:
                match = history_retire.search(line)
                if match and (owner := int(match[2])) in owners:
                    save = owners[owner]
                    bank = "PRF" if match[1] == "integer" else "FPR"
                    require(
                        saves[save]["key"][0] == bank
                        and "resident" in saves[save]
                        and owner in retired_sequences,
                        f"Unexpected Rename retirement of borrower {owner}",
                    )
                    release(save)
            elif reserved and "[squash sn:" in line:
                match = rename_squash.search(line)
                if match:
                    boundary = int(match[1])
                    # A squash between SAVE and owner can precede the
                    # borrower's rename. There may be no borrow-undo event.
                    for save in list(reserved.values()):
                        record = saves[save]
                        if save <= boundary < record["owner"]:
                            record["detached"] = True
                            if (
                                "resident" in record
                                and "save-retire" in record
                            ):
                                release(save)
            if "Inserting PC" in line:
                match = rob_insert.search(line)
                if match and (sn := int(match[1])) in saves:
                    saves[sn]["rob"] = order
            match = event.search(line)
            if not match:
                continue
            bank, kind, payload = match.groups()
            f = {k: int(v, 0) for k, v in fields.findall(payload)}
            sn = f.get("sn")
            if kind == "retire":
                guest_retired.add(f["pc"])
                retired_sequences[sn] = f["pc"]
                # Guest instructions have a stride of four. Internal prefixes
                # can retire at the same PC ahead of the guest instruction.
                if regression and sn % 4 == 0:
                    first_retire.setdefault(f["pc"], order)
            elif kind == "save-inject":
                key = (bank, f["phys"])
                owner = f["owner"]
                require(
                    sn not in saves and owner not in owners,
                    "Duplicate SAVE or owner",
                )
                require(key not in reserved, f"{key} lent twice at SAVE {sn}")
                require(
                    f["free"] == 0 and owner == sn + 1,
                    "Unexpected SAVE prefix",
                )
                saves[sn] = {
                    "owner": owner,
                    "key": key,
                    "pc": f["pc"],
                    "issue": False,
                    "admit": order,
                }
                owners[owner] = sn
                reserved[key] = sn
                live = occupancy(bank)
                reservation_peaks[bank] = max(reservation_peaks[bank], live)
                peer = "FPR" if bank == "PRF" else "PRF"
                if caps[peer] and occupancy(peer) == caps[peer]:
                    admitted_at_peer_limit.add(bank)
                require(
                    not caps[bank] or live <= caps[bank],
                    f"SAVE {sn} used {live} {bank} entries, cap {caps[bank]}",
                )
            elif kind == "loan-cap":
                live = occupancy(bank)
                cap = caps[bank]
                require(
                    cap and f["pending"] == live == cap == f["limit"],
                    f"{bank} cap blocked owner {sn} with {live} "
                    f"reservations and configured cap {cap}",
                )
                blocked.add(bank)
            elif kind == "save-capture":
                require(
                    "capture" not in saves[sn], f"SAVE {sn} captured twice"
                )
                saves[sn]["capture"] = (order, f["data"])
            elif kind == "save-sq":
                require("sq" not in saves[sn], f"SAVE {sn} published twice")
                saves[sn]["sq"] = (f["va"], f["data"])
                if "backing" in saves[sn]:
                    require(
                        saves[sn]["sq"] == saves[sn]["backing"],
                        f"SAVE {sn} changed its captured backing",
                    )
            elif kind in ("save-retain", "save-send", "save-complete"):
                require(kind not in saves[sn], f"Duplicate {kind} for {sn}")
                saves[sn][kind] = order
            elif kind in ("save-retire", "save-cancel"):
                record = saves[sn]
                require(record["key"][0] == bank, "SAVE bank changed")
                require(reserved[record["key"]] == sn, "Incorrect reservation")
                record[kind] = order
                if kind == "save-cancel":
                    record["boundary"] = f["boundary"]
                    require(
                        sn > f["boundary"], f"Canceled surviving SAVE {sn}"
                    )
                    release(sn)
                elif record.get("detached") and "resident" in record:
                    release(sn)
            elif kind == "borrow-undo":
                save = owners[sn]
                record = saves[save]
                record["undo"] = order
                require(
                    record["key"] == (bank, f["phys"]), "Wrong undone owner"
                )
            elif kind == "save-resident":
                record = saves[sn]
                reg = f["arch"]
                offset = 8 * (reg - 1) if bank == "PRF" else 256 + 8 * reg
                value = (0x400 if bank == "PRF" else 0x500) + reg
                owner = 0 if record.get("detached") else record["owner"]
                early = "save-retire" not in record
                backing = (frame + offset, value)
                require(
                    f["addr"] == frame + offset
                    and record["key"] == (bank, f["phys"])
                    and f["owner"] == owner,
                    f"Incorrect frame, physical register or owner for SAVE {sn}",
                )
                if early:
                    require(
                        bank == "PRF"
                        and reg == 8
                        and record.get("capture", (None, None))[1] == value,
                        f"SAVE {sn} transferred ownership without an s0 capture",
                    )
                else:
                    require(
                        record.get("sq") == backing,
                        f"Incorrect retired SAVE {sn} data",
                    )
                by_slot[f["addr"]] = sn
                record["resident"] = order
                record["early"] = early
                record["backing"] = backing
                if not f["owner"] and not early:
                    release(sn)
            elif kind == "borrow-release":
                record = saves[f["save"]]
                require(
                    record["owner"] == f["owner"]
                    and ("save-retire" in record or record.get("early"))
                    and "release" not in record,
                    "Wrong or premature SAVE wakeup",
                )
                record["release"] = order
            elif kind == "borrow-issue":
                record = saves[owners[f["owner"]]]
                require(
                    record["key"] == (bank, f["phys"])
                    and "release" in record
                    and not record["issue"],
                    "Wrong borrower issued",
                )
                record["issue"] = True
            elif kind == "load-result":
                results[sn] = (f["addr"], f["value"])
            elif kind == "load-retire":
                record = saves[by_slot.pop(f["addr"])]
                require(
                    record["backing"] == results[sn],
                    f"Wrong restored bits at LOAD {sn}",
                )
                record["restored"] = True

    wrong_path_stores = (written_stores & squashed) - saves.keys()
    require(
        not wrong_path_stores,
        f"Squashed ordinary stores reached writeback: {sorted(wrong_path_stores)}",
    )
    uncaptured = [
        sn
        for sn, record in saves.items()
        if "save-cancel" in record and not executions.attempts.get(sn)
    ]
    for sn in uncaptured:
        record = saves[sn]
        require(
            not any(
                key in record
                for key in ("sq", "save-retain", "save-send", "save-complete")
            )
            and sn not in written_stores
            and not record["issue"],
            f"Uncaptured canceled SAVE {sn} retained data or wrote memory",
        )
    if require_capture and not any(limits) and "prefix_branch" in symbols:
        require(uncaptured, "Missing uncaptured canceled SAVE control")
        print(f"Uncaptured canceled SAVEs did not write: {uncaptured}")
    require(
        symbols["prefix_pass"] in guest_retired, "Guest value checks failed"
    )
    require(
        not reserved and not by_slot,
        "Reservation or saved caller value remains",
    )
    require(
        executions.staged or not require_capture,
        "Trace lacks required SAVE capture/reuse events",
    )
    if executions.staged:
        witnesses = Counter()
        for sn, record in saves.items():
            bank, phys = record["key"]
            if executions.check(
                sn, bank, phys, record["pc"], record.get("sq")
            ):
                if record.get("restored") and record["issue"]:
                    witnesses[bank] += 1
        if (
            not any(limits)
            and "prefix_branch" not in symbols
            and "prefix_fault" not in symbols
        ):
            require(
                all(witnesses[bank] for bank in caps),
                f"Missing GPR/FPR SAVE with restored retry: {witnesses}",
            )
        print(
            "Delayed SAVE retries with one PRF read, matching SQ/LOAD bits "
            f"and borrower issue after its permit: {dict(witnesses)}"
        )
    else:
        print(
            "Archived trace lacks capture/reuse events; SAVE read counts unchecked."
        )
    lifetimes = []
    for sn, record in saves.items():
        if "save-retire" in record:
            require(
                "rob" in record and "save-cancel" not in record,
                f"Invalid SAVE {sn}",
            )
            if record["owner"] in retired_sequences:
                require(
                    record["issue"],
                    f"Owner of SAVE {sn} retired without its issue",
                )
            lifetimes.extend(
                [
                    (record["rob"], record["key"][0], 1),
                    (record["save-retire"], record["key"][0], -1),
                ]
            )
    live, peaks = Counter(), Counter()
    for _, bank, delta in sorted(lifetimes):
        live[bank] += delta
        peaks[bank] = max(peaks[bank], live[bank])
        peaks["mixed"] = max(peaks["mixed"], min(live["PRF"], live["FPR"]))
        peaks["total"] = max(peaks["total"], live.total())
    print(f"Retiring SAVEs concurrently in ROB: {dict(peaks)}")
    print(
        "Peak occupied reservations at Rename: "
        + ", ".join(f"{b}={reservation_peaks[b]}" for b in caps)
    )
    if regression:
        check_limit_case(
            regression,
            symbols,
            caps,
            blocked,
            admitted_at_peer_limit,
            saves,
            first_retire,
            retired_sequences,
        )
    if blocked:
        # Admission stalls can change which instructions borrow. The exact
        # overlap and squash witnesses below describe the unthrottled case.
        return dict(peaks)
    require(
        peaks["total"] >= 3 and peaks["mixed"] >= 1,
        "Expected overlapping G/F SAVEs",
    )
    if "prefix_branch" in symbols:
        younger = [
            r
            for r in saves.values()
            if "boundary" in r
            and retired_sequences.get(r["boundary"])
            == symbols["prefix_branch"]
        ]
        require(
            any(
                sn < young["boundary"]
                and old.get("rob", float("inf"))
                < young["save-cancel"]
                < old.get("save-retire", -1)
                for young in younger
                for sn, old in saves.items()
            ),
            "Expected a surviving older SAVE across the branch squash",
        )
    elif "prefix_fault" in symbols:
        require(
            any(
                r["pc"] == symbols["prefix_fault"]
                and "save-retire" in r
                and r["owner"] not in retired_sequences
                for r in saves.values()
            ),
            "Expected a retired SAVE whose faulting owner was discarded",
        )
    else:
        require(
            min(peaks["FPR"], peaks["PRF"]) >= 3,
            "Expected three live SAVEs in each bank",
        )
    return dict(peaks)


def check_limit_case(
    guest,
    symbols,
    caps,
    blocked,
    admitted_at_peer_limit,
    saves,
    first_retire,
    retired_sequences,
):
    """Require the calibrated witnesses for the per-bank regression matrix."""
    limits = (caps["PRF"], caps["FPR"])
    start = symbols["prefix_pressure"]
    passed = first_retire[symbols["prefix_pass"]]
    if guest == "mix":
        require(
            "prefix_branch" not in symbols and "prefix_fault" not in symbols,
            "Expected the uninterrupted mixed-pressure guest",
        )
        require(
            blocked == {bank for bank, cap in caps.items() if cap},
            "A finite bank never blocked an admission under pressure",
        )
        if limits == (2, 0):
            require(
                "FPR" in admitted_at_peer_limit,
                "No FPR loan while the GPR bank was full",
            )
    elif guest == "branch":
        branch = symbols["prefix_branch"]
        require(branch == start + 13 * 8, "Unexpected branch position")
        require(
            first_retire[branch]
            < first_retire[symbols["prefix_target"]]
            < passed,
            "Branch did not retire and reach the target",
        )
        if limits == (2, 4):
            require(
                any(
                    retired_sequences.get(r.get("boundary")) == branch
                    for r in saves.values()
                ),
                "No younger SAVE canceled at the limited branch",
            )
    else:
        fault = symbols["prefix_fault"]
        pair = 4 if guest == "fault-pair4" else 12
        require(fault == start + pair * 8 + 4, "Unexpected fault position")
        trap = first_retire[symbols["prefix_trap"]]
        require(
            trap < first_retire[fault + 4] < passed,
            "Fault did not return through the trap handler",
        )
        if guest == "fault" and limits == (2, 4):
            require(
                admitted_at_peer_limit == {"PRF", "FPR"},
                "Both banks must admit independently at a full peer",
            )
        if guest == "fault-pair4":
            # At one FPR credit the post-trap borrower can only be admitted
            # after the faulting owner has surrendered the credit.
            retired = [
                r
                for r in saves.values()
                if r["key"][0] == "FPR"
                and r["pc"] == fault
                and r["owner"] not in retired_sequences
                and r.get("restored")
                and "undo" in r
                and r["save-retire"] < r["undo"]
            ]
            require(
                limits == (1, 1) and len(retired) == 1,
                "The fault must discard the sole FPR owner after SAVE retirement",
            )
            require(
                any(
                    r["key"][0] == "FPR"
                    and r["admit"] > max(trap, retired[0]["undo"])
                    and r["owner"] in retired_sequences
                    and r.get("restored")
                    for r in saves.values()
                ),
                "The freed FPR credit was not reused after trap entry",
            )
