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
    abandoned = {}
    fifo = re.compile(r"(En|De)queue (integer|float) P(\d+)\b")
    protected = {}
    by_slot = {}
    loads = {}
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
            if abandoned and "queue " in line:
                move = fifo.search(line)
                if move:
                    key = (
                        "PRF" if move[2] == "integer" else "FPR",
                        int(move[3]),
                    )
                    if key in abandoned:
                        require(move[1] == "En", f"Premature reuse of {key}")
                        saves[abandoned.pop(key)]["returned"] = order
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
            if kind == "protect":
                protected[bank, f["phys"], sn] = f["arch"]
            elif kind == "retire":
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
                require(0 < f["gen"] < sn, f"Invalid generation for SAVE {sn}")
                require(
                    f["free"] == 0 and owner == sn + 1,
                    "Unexpected SAVE prefix",
                )
                saves[sn] = {
                    "owner": owner,
                    "key": key,
                    "generation": f["gen"],
                    "arch": protected[bank, f["phys"], f["gen"]],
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
            elif kind == "leave-wait":
                record = saves[f["save"]]
                require(
                    bank == record["key"][0]
                    and f["gen"] == record["generation"],
                    f"Wrong generation at LEAVE for SAVE {f['save']}",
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
            elif kind == "borrow":
                record = saves[owners[sn]]
                require(
                    record["key"] == (bank, f["new"])
                    and f["pc"] == record["pc"]
                    and f["gen"] == record["generation"]
                    and "borrow" not in record,
                    f"Wrong or repeated Rename for borrower {sn}",
                )
                record["borrow"] = order
            elif kind == "borrow-wait":
                record = saves[owners[f["owner"]]]
                require(
                    record["key"][0] == bank
                    and "borrow" in record
                    and "wait" not in record,
                    f"Unexpected IQ waiter {f['owner']}",
                )
                record["wait"] = int(line.split(":", 1)[0])
            elif kind == "save-capture":
                record = saves[sn]
                require(
                    record["key"][0] == bank and "capture" not in record,
                    f"Wrong bank or duplicate SAVE capture {sn}",
                )
                record["capture"] = int(line.split(":", 1)[0])
                record["bits"] = f["data"]
                record["sq_index"] = f["sq"]
            elif kind == "save-sq":
                require("sq" not in saves[sn], f"SAVE {sn} published twice")
                saves[sn]["sq"] = (f["va"], f["data"])
                saves[sn]["published"] = order
                if "backing" in saves[sn]:
                    require(
                        saves[sn]["sq"] == saves[sn]["backing"],
                        f"SAVE {sn} changed its captured backing",
                    )
            elif kind in ("save-retain", "save-send", "save-complete"):
                record = saves[sn]
                require(
                    kind not in record
                    and bank == record["key"][0]
                    and record.get("sq_index", f["sq"]) == f["sq"],
                    f"Incorrect SQ identity or repeated {kind} for {sn}",
                )
                if kind == "save-send":
                    require(
                        record["sq"] == (f["addr"], f["data"]),
                        f"SAVE {sn} sent wrong address or bits",
                    )
                if kind == "save-complete":
                    require(
                        "save-send" in record, f"Unsent SAVE {sn} completed"
                    )
                record[kind] = order
            elif kind in ("save-retire", "save-cancel"):
                record = saves[sn]
                require(record["key"][0] == bank, "SAVE bank changed")
                require(reserved[record["key"]] == sn, "Incorrect reservation")
                require(
                    kind not in record
                    and (
                        f["owner"] == record["owner"]
                        or (
                            kind == "save-cancel"
                            and record.get("detached")
                            and f["owner"] == 0
                        )
                    ),
                    f"Wrong owner or repeated {kind} for SAVE {sn}",
                )
                record[kind] = order
                if kind == "save-cancel":
                    require(
                        f["gen"] == record["generation"],
                        f"Wrong generation at cancellation of SAVE {sn}",
                    )
                    record["boundary"] = f["boundary"]
                    require(
                        sn > f["boundary"], f"Canceled surviving SAVE {sn}"
                    )
                    release(sn)
                elif record.get("detached") and "resident" in record:
                    release(sn)
            elif kind == "save-free":
                record = saves[sn]
                key = bank, f["phys"]
                require(
                    key == record["key"]
                    and f["gen"] == record["generation"]
                    and "resident" in record
                    and "abandoned" not in record
                    and key not in abandoned,
                    f"Wrong or repeated abandonment of SAVE {sn}",
                )
                record["abandoned"] = order
                abandoned[key] = sn
            elif kind == "borrow-undo":
                save = owners[sn]
                record = saves[save]
                record["undo"] = order
                require(
                    record["key"] == (bank, f["phys"])
                    and record["generation"] == f["gen"],
                    "Wrong undone owner",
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
                    and f["owner"] == owner
                    and f["gen"] == record["generation"]
                    and reg == record["arch"]
                    and "resident" not in record
                    and f["addr"] not in by_slot,
                    f"Incorrect frame, physical register or owner for SAVE {sn}",
                )
                if early:
                    require(
                        record.get("capture") == int(line.split(":", 1)[0])
                        and record["bits"] == value,
                        f"SAVE {sn} did not transfer its captured value immediately",
                    )
                else:
                    require(
                        not require_capture, f"SAVE {sn} waited for retirement"
                    )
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
                    and bank == record["key"][0]
                    and "wait" in record
                    and ("save-retire" in record or record.get("early"))
                    and "save-cancel" not in record
                    and "undo" not in record
                    and "release" not in record,
                    "Wrong or premature SAVE wakeup",
                )
                if record.get("early"):
                    require(
                        int(line.split(":", 1)[0])
                        == max(record["wait"], record["capture"]),
                        f"Owner {f['owner']} missed its capture permit",
                    )
                record["release"] = order
            elif kind == "borrow-issue":
                record = saves[owners[f["owner"]]]
                require(
                    record["key"] == (bank, f["phys"])
                    and "release" in record
                    and "save-cancel" not in record
                    and "undo" not in record
                    and not record["issue"],
                    "Wrong borrower issued",
                )
                record["issue"] = order
            elif kind == "load-inject":
                loads[sn] = (bank, f["arch"], f["owner"], f["new"], f["addr"])
            elif kind == "load-result":
                results[sn] = (bank, f["phys"], f["addr"], f["value"])
            elif kind == "load-retire":
                record = saves[by_slot.pop(f["addr"])]
                require(
                    loads[sn]
                    == (bank, f["arch"], f["owner"], f["phys"], f["addr"])
                    and record["key"][0] == bank
                    and record["arch"] == f["arch"]
                    and results[sn] == (bank, f["phys"], *record["backing"]),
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
        not reserved and not by_slot and not abandoned,
        "Reservation, abandoned physical register or saved value remains",
    )
    require(
        executions.staged or not require_capture,
        "Trace lacks required SAVE capture/reuse events",
    )
    if executions.staged:
        witnesses = Counter()
        before_translation = Counter()
        retained = Counter()
        for sn, record in saves.items():
            bank, phys = record["key"]
            if require_capture and "resident" in record:
                require(
                    "save-complete" in record and record.get("restored"),
                    f"Unfinished backing or recovery for SAVE {sn}",
                )
                require(
                    ("returned" in record)
                    == (record["owner"] not in retired_sequences),
                    f"SAVE {sn} returned the wrong abandoned register",
                )
                if "save-cancel" in record:
                    require(
                        "save-retain" in record, f"Lost canceled SAVE {sn}"
                    )
                    retained[bank] += 1
            if executions.check(
                sn, bank, phys, record["pc"], record.get("sq")
            ):
                if record.get("restored") and record["issue"]:
                    witnesses[bank] += 1
                    if record["issue"] < record["published"]:
                        before_translation[bank] += 1
        if (
            not any(limits)
            and "prefix_branch" not in symbols
            and "prefix_fault" not in symbols
        ):
            require(
                all(witnesses[bank] for bank in caps),
                f"Missing GPR/FPR SAVE with restored retry: {witnesses}",
            )
            if require_capture:
                require(
                    all(before_translation[b] for b in caps),
                    "No independent GPR/FPR issue before translation retry",
                )
        if require_capture:
            print(
                f"Borrowers issued before SQ publication: {dict(before_translation)}; "
                f"restored canceled SAVEs: {dict(retained)}"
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
        pair = {"fault-pair4": 4, "fault-pair18": 18}.get(guest, 12)
        require(fault == start + pair * 8 + 4, "Unexpected fault position")
        trap = first_retire[symbols["prefix_trap"]]
        require(
            trap < first_retire[fault + 4] < passed,
            "Fault did not return through the trap handler",
        )
        if guest == "fault-pair18":
            require(
                limits == (2, 4) and "FPR" in admitted_at_peer_limit,
                "No FPR loan while the GPR bank was full after pair 18",
            )
        if guest == "fault" and limits == (2, 4):
            # Early FP issue changes when the bank fills. The reverse
            # admission is exercised independently by fault-pair18.
            early_fp = any(
                r["key"][0] == "FPR"
                and "save-retire" in r
                and r["resident"] < r["save-retire"]
                for r in saves.values()
            )
            require(
                "PRF" in admitted_at_peer_limit
                and (early_fp or "FPR" in admitted_at_peer_limit),
                "Missing independent admission at a full peer",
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
