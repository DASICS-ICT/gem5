# SPDX-License-Identifier: BSD-3-Clause
"""Match physical register reads and store-queue data to each SAVE attempt."""

import re
from collections import defaultdict

from prefix_trace import (
    ordered,
    require,
)


def save_permit_gate(events, bank, sn, arch, retirement, resident):
    """Return the observed release gate, retaining archived retirement traces."""
    if resident.start() < retirement.start():
        require(
            bank == "PRF" and arch == 8,
            f"Only s0 may transfer ownership before SAVE {sn} retires",
        )
        capture = events.one(
            rf"PRF save-capture tid=0 sn={sn} sq=\d+ data=\S+"
        )
        ordered(capture, resident)
        return resident
    ordered(retirement, resident)
    return retirement


class SaveExecutions:
    store = re.compile(r"Executing store PC \((0x[\da-f]+)=>\S+ \[sn:(\d+)\]")
    read = re.compile(
        r"RegFile: Access to (int|float) register (\d+),? has data (\S+)"
    )
    stage = re.compile(
        r"(PRF|FPR) save-(capture|reuse) tid=0 sn=(\d+) sq=(\d+) data=(\S+)"
    )
    write = re.compile(
        r"Doing write to store idx (\d+), addr (\S+) .*\[sn:(\d+)\]"
    )
    sq = re.compile(r"(PRF|FPR) save-sq tid=0 sn=(\d+) va=(\S+) data=(\S+)")
    retained = re.compile(
        r"(PRF|FPR) save-retain-ready tid=0 sn=(\d+) sq=(\d+)"
    )

    def __init__(self):
        self.attempts = defaultdict(list)
        self.active = None
        self.staged = False
        self.retained_ready = {}
        self.retained_data = {}

    def observe(self, line, saves):
        if "Executing store PC " in line:
            match = self.store.search(line)
            require(match, f"Malformed store execution: {line.strip()}")
            sn = int(match[2])
            self.active = sn if sn in saves else None
            if self.active is not None:
                self.attempts[sn].append([("execute", int(match[1], 0))])
        elif " save-capture " in line or " save-reuse " in line:
            match = self.stage.search(line)
            require(
                match and int(match[3]) == self.active,
                f"SAVE data event outside its execution: {line.strip()}",
            )
            self.staged = True
            self.attempts[self.active][-1].append(
                (match[2], match[1], int(match[4]), int(match[5], 0))
            )
        elif " save-retain-ready " in line:
            match = self.retained.search(line)
            require(match, f"Malformed retained SAVE: {line.strip()}")
            self.retained_ready[int(match[2])] = (match[1], int(match[3]))
        elif " save-sq " in line:
            match = self.sq.search(line)
            require(match, f"Malformed SQ publication: {line.strip()}")
            sn = int(match[2])
            if sn in self.retained_ready and self.active != sn:
                require(
                    sn not in self.retained_data,
                    f"Retained SAVE {sn} published twice",
                )
                bank, index = self.retained_ready[sn]
                require(bank == match[1], "Retained SAVE bank changed")
                self.retained_data[sn] = (
                    bank,
                    index,
                    int(match[3], 0),
                    int(match[4], 0),
                )
                return
            require(
                sn == self.active,
                f"SQ publication outside its SAVE execution: {line.strip()}",
            )
            self.attempts[self.active][-1].append(
                ("sq", match[1], int(match[3], 0), int(match[4], 0))
            )
            self.active = None
        elif self.active is not None:
            sn = self.active
            attempt = self.attempts[sn][-1]
            if "RegFile: Access to " in line:
                match = self.read.search(line)
                require(match, f"Unexpected operand read by SAVE {sn}")
                bank = "PRF" if match[1] == "int" else "FPR"
                attempt.append(("read", bank, int(match[2]), int(match[3], 0)))
            elif "Doing write to store idx " in line:
                match = self.write.search(line)
                require(
                    match and int(match[3]) == sn, f"Wrong SQ write for {sn}"
                )
                attempt.append(("write", int(match[1]), int(match[2], 0)))
            elif "Execute: Delayed translation, deferring store." in line:
                attempt.append(("defer",))
                self.active = None
            elif "Execute: Processing PC " in line:
                self.active = None

    def check(self, sn, bank, phys, pc, result, *, expected_pa=None):
        """Return whether a translated retry populated the final SQ entry."""
        attempts = self.attempts.get(sn, [])
        if not attempts:
            require(result is None, f"SAVE {sn} wrote SQ without execution")
            return False

        slot = bits = None
        for i, events in enumerate(attempts):
            require(events[0] == ("execute", pc), f"Wrong PC at SAVE {sn}")
            ops = events[1:]
            if i == 0:
                require(
                    len(ops) >= 2
                    and ops[0][:3] == ("read", bank, phys)
                    and ops[1][:2] == ("capture", bank)
                    and ops[0][3] == ops[1][3],
                    f"SAVE {sn} must read P{phys} and capture its bits once: "
                    f"{ops}",
                )
                slot, bits = ops[1][2:]
                ops = ops[2:]
            else:
                require(
                    ops and ops[0] == ("reuse", bank, slot, bits),
                    f"SAVE {sn} retry did not reuse its SQ value: {ops}",
                )
                ops = ops[1:]
            if i == len(attempts) - 1 and result is not None:
                va, data = result
                if sn in self.retained_data:
                    require(
                        ops == [("defer",)]
                        and self.retained_data[sn] == (bank, slot, va, bits)
                        and bits == data,
                        f"Retained SAVE {sn} changed its captured data",
                    )
                    continue
                # LSQUnit::write prints the zero-based idx (sqIdx - 1).
                require(
                    len(ops) == 2
                    and ops[0][:2] == ("write", slot - 1)
                    and (expected_pa is None or ops[0][2] == expected_pa)
                    and ops[1] == ("sq", bank, va, bits)
                    and bits == data,
                    f"SAVE {sn} published different SQ data: {ops}",
                )
            else:
                require(
                    ops == [("defer",)],
                    f"SAVE {sn} must defer translation before a retry: {ops}",
                )
        return len(attempts) > 1 and result is not None


def check_save_data(events, bank, sn, phys, pc, va, bits):
    """Return the matched SQ publication for a single-SAVE guest."""
    sq = events.one(
        rf"{bank} save-sq tid=0 sn={sn} va={va:#x} data={bits:#x}\b"
    )
    sn = int(sn)
    parsed = SaveExecutions()
    saves = {sn}
    for line in events.text.splitlines():
        parsed.observe(line, saves)
    require(
        parsed.staged or not events.require_capture,
        f"SAVE {sn} lacks required capture/reuse trace events",
    )
    if parsed.staged:
        # These single-SAVE guests identity-map the checked frame.
        parsed.check(
            sn, bank, int(phys), int(pc, 0), (va, bits), expected_pa=va
        )
    else:
        # Archived traces read the operand on the attempt that wrote the SQ.
        require(parsed.attempts[sn], f"Missing SAVE {sn} execution")
        final = parsed.attempts[sn][-1]
        require(
            len(final) == 4
            and final[0] == ("execute", int(pc, 0))
            and final[1] == ("read", bank, int(phys), bits)
            and final[2][0] == "write"
            and final[2][2] == va
            and final[3] == ("sq", bank, va, bits),
            f"Unmatched source read or SQ write for archived SAVE {sn}",
        )
        print(
            "Archived SAVE trace lacks capture/reuse events. "
            "Only the final SQ write was checked."
        )
    return sq
