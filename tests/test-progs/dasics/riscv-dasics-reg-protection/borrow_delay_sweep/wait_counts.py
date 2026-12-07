# SPDX-License-Identifier: BSD-3-Clause
"""Validate borrow waits against the independently observed SAVE prefixes."""

import csv
from collections import Counter


def wait_outcomes(path, policy, expected_saves, durations=None):
    """Count each head's wait once; optionally retain per-event latencies."""
    delay = 0 if policy in ("sw", "off") else int(policy)
    active = {}
    terminal = set()
    counts = dict.fromkeys(("start", "ordinary", "save", "squash"), 0)
    early = 0
    observed_saves = 0
    with path.open() as stream:
        for row in csv.DictReader(stream):
            event = row["event"]
            owner = int(row["owner_sn"])
            cycle = int(row["cycle"])
            first = int(row["first_cycle"])
            elapsed = int(row["elapsed"])
            if elapsed < 0 or first + elapsed != cycle:
                raise ValueError(f"{path}: invalid wait interval for {owner}")
            if event == "save":
                observed_saves += 1
            if delay == 0:
                if event != "save" or policy != "0" or elapsed:
                    raise ValueError(f"{path}: unexpected immediate event")
                continue
            if event not in counts or owner in terminal:
                raise ValueError(f"{path}: unexpected {event} for {owner}")
            counts[event] += 1
            if event == "start":
                if owner in active or elapsed:
                    raise ValueError(f"{path}: invalid wait start for {owner}")
                active[owner] = cycle
                continue
            if active.pop(owner, None) != first:
                raise ValueError(f"{path}: unmatched {event} for {owner}")
            terminal.add(owner)
            if event == "save" and elapsed < delay:
                raise ValueError(f"{path}: premature SAVE for {owner}")
            if event == "ordinary":
                if int(row["free"]) <= 0:
                    raise ValueError(f"{path}: invalid ordinary allocation")
                early += elapsed < delay
            if durations is not None:
                durations.setdefault(event, Counter())[elapsed] += 1
    if active or observed_saves != expected_saves:
        raise ValueError(f"{path}: incomplete wait or SAVE accounting")
    counts["ordinary_before_deadline"] = early
    counts["ordinary_at_or_after_deadline"] = counts["ordinary"] - early
    return counts
