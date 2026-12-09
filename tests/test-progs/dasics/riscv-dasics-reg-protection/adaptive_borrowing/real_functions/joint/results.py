# SPDX-License-Identifier: BSD-3-Clause
"""Compare the complete ordered Foreman result stream to the ordinary guest."""

import argparse
import csv
import json
import struct
from collections import Counter
from itertools import zip_longest
from pathlib import Path

HEADER = struct.Struct("<4i")
NAMES = {1: "setup", 2: "chroma"}
FIELDS = (
    "order",
    "function",
    "call",
    "frame",
    "macroblock",
    "list",
    "reference",
    "positions",
    "block_x",
    "block_y",
    "mode",
    "uv",
    "result_words",
)


def read_exact(stream, size):
    data = stream.read(size)
    if len(data) != size:
        raise ValueError(f"Truncated record in {stream.name}")
    return data


def records(work):
    with (work / "joint-results.bin").open("rb") as stream:
        while raw := stream.read(HEADER.size):
            if len(raw) != HEADER.size:
                raise ValueError(f"Truncated record header in {stream.name}")
            kind, frame, meta_words, result_words = HEADER.unpack(raw)
            if kind not in NAMES:
                raise ValueError(f"Unknown function {kind} in {stream.name}")
            if (
                kind == 1
                and meta_words != 8
                or kind == 2
                and not 8 <= meta_words <= 26
            ):
                raise ValueError(f"Invalid metadata length {meta_words}")
            meta = struct.unpack(
                f"<{meta_words}i", read_exact(stream, 4 * meta_words)
            )
            fields = dict(
                function=NAMES[kind], frame=frame, macroblock=meta[0]
            )
            if kind == 1:
                _, list_id, ref, positions, _, _, done, fast = meta
                if (
                    not 0 < positions <= 1089
                    or done != 1
                    or fast not in (0, 1)
                ):
                    raise ValueError(f"Invalid motion search result: {meta}")
                fields.update(list=list_id, reference=ref, positions=positions)
                expected = 41 * positions
            else:
                _, bx, by, list_id, ref, mode, uv, source = meta[:8]
                cells_x = (bx + 3) // 2 - bx // 2 + 1
                cells_y = (by + 3) // 2 - by // 2 + 1
                if (
                    not 0 <= bx <= 4
                    or not 0 <= by <= 4
                    or source not in (0, 1, 2)
                    or meta_words != 8 + 2 * cells_x * cells_y
                ):
                    raise ValueError(f"Invalid chroma parameters: {meta}")
                fields.update(
                    list=list_id,
                    reference=ref,
                    mode=mode,
                    uv=uv,
                    block_x=bx,
                    block_y=by,
                )
                expected = 16
            if result_words != expected:
                raise ValueError(
                    f"{fields}: expected {expected} result words, got {result_words}"
                )
            fields["result_words"] = result_words
            yield fields, meta, read_exact(stream, 4 * result_words)


def compare(reference, hardware, out):
    totals = Counter()
    words = Counter()
    calls = []
    for index, (gold, observed) in enumerate(
        zip_longest(records(reference), records(hardware)), 1
    ):
        if gold is None or observed is None:
            raise ValueError(f"Call streams diverge at record {index}")
        if totals["setup"] >= 4 and totals["chroma"] >= 256:
            raise ValueError(
                f"Unexpected record after the joint endpoint: {index}"
            )
        fields, meta, payload = gold
        if (fields, meta) != observed[:2]:
            raise ValueError(
                f"Call identity or metadata differs at record {index}"
            )
        if payload != observed[2]:
            raise ValueError(f"Output differs at record {index}: {fields}")
        name = fields["function"]
        totals[name] += 1
        words[name] += fields["result_words"]
        calls.append(dict(order=index, call=totals[name], **fields))
    if totals["setup"] < 4 or totals["chroma"] < 256:
        raise ValueError(f"Incomplete joint prefix: {totals}")
    counts = f"setup {totals['setup']}\nchroma {totals['chroma']}\n"
    for path in (reference, hardware):
        if (path / "joint-counts.txt").read_text() != counts:
            raise ValueError(f"Completed counts disagree in {path}")
    out.mkdir(parents=True, exist_ok=True)
    with (out / "joint-calls.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(calls)
    summary = dict(
        status="PASS",
        calls=dict(totals),
        result_words=dict(words),
        frames=sorted({r["frame"] for r in calls}),
    )
    (out / "joint-results.json").write_text(
        json.dumps(summary, indent=2) + "\n"
    )
    print(json.dumps(summary))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("reference", type=Path)
    parser.add_argument("hardware", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    compare(args.reference, args.hardware, args.out)
