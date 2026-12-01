# SPDX-License-Identifier: BSD-3-Clause
"""Select the register-pressure events needed to replay protected strtok calls."""

import gzip
from collections import Counter
from pathlib import Path
from tempfile import NamedTemporaryFile


def compact(source, dest, markers, sites, b_start, b_end):
    """Keep the original event order, including ordering within a CPU tick."""
    source, dest = Path(source), Path(dest)
    if source.resolve() == dest.resolve() or b_start >= b_end:
        raise ValueError(
            "Expected distinct trace paths and a nonempty B text range"
        )
    retire_pcs = set(markers.values()) | sites.keys() | set(sites.values())
    keep_all = {b"protect", b"hold", b"release", b"reject"}
    seen, kept = Counter(), Counter()
    opener = gzip.open if source.suffix == ".gz" else open
    count = 0
    tmp = NamedTemporaryFile(
        dir=dest.parent, prefix=dest.name + ".", delete=False
    )
    path = Path(tmp.name)
    try:
        with (
            tmp,
            opener(source, "rb") as src,
            gzip.GzipFile(
                filename="", mode="wb", fileobj=tmp, compresslevel=3, mtime=0
            ) as output,
        ):
            for count, line in enumerate(src, 1):
                pos = line.find(b": PRF ")
                if pos < 0:
                    continue
                start = pos + len(b": PRF ")
                stop = line.index(b" ", start)
                kind = line[start:stop]
                seen[kind] += 1
                if kind in (b"retire", b"rename"):
                    # Dynamic sources outside B are only needed at retired
                    # caller, gate, classification and continuation markers.
                    start = line.index(b" pc=", stop) + len(b" pc=")
                    stop = line.find(b" ", start)
                    pc = int(
                        line[start:stop] if stop >= 0 else line[start:], 16
                    )
                    if not (
                        b_start <= pc < b_end
                        or (kind == b"retire" and pc in retire_pcs)
                    ):
                        continue
                elif kind not in keep_all:
                    continue
                if not line.endswith(b"\n"):
                    raise ValueError(
                        f"{source}:{count}: incomplete pressure event"
                    )
                output.write(line)
                kept[kind] += 1
        if not kept[b"retire"] or not kept[b"rename"]:
            raise ValueError(
                f"{source}: missing selected retire or rename events"
            )
        path.replace(dest)
    finally:
        path.unlink(missing_ok=True)
    return {
        "source_lines": count,
        "selected_lines": sum(kept.values()),
        "seen": {kind.decode(): n for kind, n in sorted(seen.items())},
        "kept": {kind.decode(): n for kind, n in sorted(kept.items())},
    }
