# SPDX-License-Identifier: BSD-3-Clause
"""Shared O3 trace checks for DASICS Rename prefixes."""

import re

REG_READ = r"[^\n]*RegFile: Access to int register"
INTEGER_FIFO = re.compile(r"(Enqueue|Dequeue) integer P(\d+)\b")


def require(condition, message):
    if not condition:
        raise ValueError(message)


class RetirementTrace:
    def __init__(
        self,
        text,
        symbols,
        fetch_stride,
        *,
        max_loads=1,
        require_capture=False,
    ):
        self.require_capture = require_capture
        self.text = text
        self.symbols = symbols
        self.fetch_stride = fetch_stride

        injected = set()
        for kind, sn, owner in re.findall(
            r"(?:PRF|FPR) (save|load)-inject tid=0 sn=(\d+) owner=(\d+) ", text
        ):
            last = min(fetch_stride - 1, max_loads) if kind == "load" else 1
            require(
                int(owner) % fetch_stride == 0
                and 1 <= int(owner) - int(sn) <= last,
                f"Wrong {kind} prefix {sn} for guest {owner}",
            )
            require(sn not in injected, f"Duplicate prefix {sn}")
            injected.add(sn)

        # A reserved slot only enters the ROB with an actual Rename injection.
        self.rob_prefixes = [
            sn
            for sn in re.findall(
                r"\[sn:(\d+)\] Inserting PC \S+ into ROB\.", text
            )
            if int(sn) % fetch_stride
        ]
        require(
            all(sn in injected for sn in self.rob_prefixes),
            "A reserved ROB sequence has no matching prefix injection",
        )

    def one(self, pattern):
        matches = list(re.finditer(pattern, self.text))
        require(
            len(matches) == 1, f"Expected one {pattern}, saw {len(matches)}"
        )
        return matches[0]

    def find(self, pattern, start=0, end=None):
        stop = len(self.text) if end is None else end
        match = re.compile(pattern, re.MULTILINE).search(
            self.text, start, stop
        )
        require(match, f"Missing event matching {pattern}")
        return match

    def pc(self, name):
        return hex(self.symbols[f"prefix_{name}"])

    def retired(self, name, sn=r"(\d+)"):
        return self.one(rf"PRF retire tid=0 sn={sn} pc={self.pc(name)}\b")


def ordered(*events):
    for left, right in zip(events, events[1:]):
        require(
            left.end() <= right.start(),
            f"{left.group()} did not precede {right.group()}",
        )


def rob_squash_window(events, branch):
    boundary = int(branch[1])
    # Commit calls ROB::squash synchronously. Multiple doSquash cycles can
    # belong to this request, up to the next ROB::squash.
    start = events.find(
        r"\n[^\n]*\[tid:0\] Redirecting to PC [^\n]+\n"
        r"[^\n]*Starting to squash within the ROB\.\n"
        rf"[^\n]*\[tid:0\] Squashing instructions until \[sn:{boundary}\]",
        branch.end(),
    )
    require(
        start.start() == branch.end(), "ROB request belongs to another branch"
    )
    next_request = events.text.find(
        "Starting to squash within the ROB.", start.end()
    )
    stop = next_request if next_request != -1 else len(events.text)
    return start.end(), stop


def check_squash_returns(events, undo, right_pop, pops):
    # freeingInProgress is drained contiguously on the first Rename cleanup.
    # A later squash or a later lifetime of the same P cannot supply a return.
    stop = right_pop.start()
    next_squash = events.text.find(
        "[tid:0] Squashing instructions due to squash from commit.",
        undo.end(),
        stop,
    )
    batch = events.find(
        r"^ *(\d+): \S+: \[tid:0\] Freeing phys regs of misspeculated instructions\."
        r"(?:\n *\1: \S+: Enqueue integer P\d+\b)*",
        undo.end(),
        stop if next_squash == -1 else next_squash,
    )
    for pop in pops:
        phys = pop[2]
        fifo = re.compile(rf"(Enqueue|Dequeue) integer P{phys}\b")
        moves = fifo.finditer(events.text, pop.end())
        release = next(moves, None)
        require(
            release
            and release[1] == "Enqueue"
            and batch.start() < release.start() < batch.end(),
            f"P{phys} did not return in its squash cleanup",
        )
        reuse = next(moves, None)
        require(
            reuse is None or reuse[1] == "Dequeue",
            f"P{phys} returned twice before reallocation",
        )
