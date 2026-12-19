# SPDX-License-Identifier: BSD-3-Clause
"""Verify the archived production regression counters without running gem5."""

import csv
from collections import Counter
from itertools import product
from pathlib import Path

HERE = Path(__file__).resolve().parent
MODES = {"sw"} | {
    f"{family}_{policy}"
    for family in ("i", "a")
    for policy in ("off", "x0", "x1", "auto")
}


def rows(name, count):
    with (HERE / f"{name}.csv").open(encoding="utf-8", newline="") as stream:
        data = list(csv.DictReader(stream))
    assert len(data) == count, name
    for row in data:
        assert None not in row and None not in row.values(), name
        assert row.get("status", "PASS") == row.get("result", "PASS") == "PASS"
        assert row.get("exit", "0") == "0"
    return data


def check_decode():
    words = rows("decoder", 512)
    assert {(r["bank"], int(r["keep"])) for r in words} == set(
        product("GF", range(256))
    )
    for r in words:
        g = r["bank"] == "G"
        k = int(r["keep"])
        word = (0x210B if g else 0x610B) | (k << 20)
        assert int(r["word"], 0) == word and r["rv32"] == "Unknown"
        assert r["rv64"] == "clr." + r["bank"].lower() + ".a"
        assert r["action"] == "Clear" and r["src"] == r["dst"] == "0"
        # Build the mask directly from ABI register numbers.
        regs = set(range(5 if g else 0, 8)) | set(range(28, 32))
        regs.update(10 + i for i in range(8) if not k & (1 << i))
        assert sum(1 << i for i in regs) == int(r["mask"], 0)

    chunks = rows("sweep", 16)
    for boot in "US":
        slices = sorted(
            (int(r["first_g"]), int(r["last_exclusive_g"]))
            for r in chunks
            if r["boot"] == boot
        )
        assert slices == [(i, i + 32) for i in range(0, 256, 32)]
    for r in chunks:
        assert r["first_f"] == "0" and r["last_exclusive_f"] == "256"
        assert int(r["count"]) == 32 * 256 and int(r["tick"]) > 0

    cases = rows("directed", 19)
    assert Counter(r["suite"] for r in cases) == {
        "reference": 4,
        "directed": 15,
    }
    for suite, total in (("reference", 2048), ("directed", 3924)):
        assert (
            sum(int(r["count"]) for r in cases if r["suite"] == suite) == total
        )
    for boot in "US":
        tests = {
            r["probe"]: int(r["count"])
            for r in cases
            if r["priv"] == boot and r["suite"] == "directed"
        }
        assert tests == dict(
            directed=1,
            rollback=1,
            off=1,
            malformed=167,
            untrusted=512,
            disabled=512,
            plain=512,
        )
    assert any(r["priv"] == "M" and r["probe"] == "machine" for r in cases)


def check_rename():
    probes = rows("fs", 4)
    assert {(r["boot"], r["probe"]) for r in probes} == set(
        product("US", ("clean", "order"))
    )
    for r in probes:
        assert r["first"] == "F" and r["second"] == "G"
        if r["probe"] == "clean":
            assert r["fs_dirty_before_inspection"] == "0"

    same = Counter()
    for r in rows("order", 64):
        seq = [
            int(r[k]) for k in ("clear", "first_read", "write", "second_read")
        ]
        ticks = [
            int(r[k])
            for k in ("clear_tick", "read_tick", "write_tick", "raw_tick")
        ]
        assert seq == sorted(set(seq)) and ticks == sorted(ticks)
        assert r["hidden_source"] == "invalid"
        assert (len(set(ticks)) == 1) == bool(int(r["same_tick"]))
        same[r["boot"], r["bank"]] += int(r["same_tick"])
    assert same == {k: 4 for k in product("US", "gf")}

    stages = ("clear_g", "clear_f", "write_g", "write_f", "leave")
    for r in rows("rollback", 2):
        seq = [int(r[k + "_sn"]) for k in stages]
        assert seq == sorted(set(seq)) and seq[0] > int(r["boundary"])
        assert int(r["clear_changes"]) == 35 and int(r["updates"]) == 39


def check_lazy():
    lazy = rows("lazy", 32)
    assert {
        (r["bank"], r["arch"], r["scenario"], r["keep"]) for r in lazy
    } == set(
        product(
            ("PRF", "FPR"),
            ("10", "17"),
            ("chain", "read", "rmw", "undo"),
            "01",
        )
    )
    assert sum(int(r["calls"]) for r in lazy) == 40
    for r in lazy:
        keep = int(r["keep"])
        assert int(r["mask"], 0) == keep << (int(r["arch"]) - 10)
        assert int(r["retired_loads"]) == keep
        assert bool(int(r["load_undo"])) == (
            r["scenario"] == "undo" and not keep
        )
        value = int(r["value"], 0) if keep else 0
        if r["scenario"] != "read":
            value = value ^ (1 << 63) if r["bank"] == "FPR" else value + 17
        assert int(r["expected_result"], 0) == value

    pending = rows("pending", 4)
    assert {(r["bank"], r["keep"]) for r in pending} == set(
        product(("PRF", "FPR"), "01")
    )
    for r in pending:
        clear, ack = int(r["clr_rename_tick"]), int(r["ack_tick"])
        assert int(r["capture_tick"]) <= int(r["transfer_tick"]) < clear < ack
        assert ack - clear == 500 * int(r["cycles_before_ack"])
        assert r["cycles_before_ack"] == ("38" if r["bank"] == "PRF" else "29")
        assert r["load_retired"] == r["forwarded"] == r["keep"]
        assert r["expected"] == (r["original"] if r["keep"] == "1" else "0x0")


def check_history():
    standard = rows("standard", 12)
    assert len({r["test"] for r in standard}) == 12
    for r in standard:
        assert r["production_exit"] == "0" and int(r["production_cycles"]) > 0
        if r["fixture"] == "unchanged":
            assert r["production_cycles"] == r["baseline_cycles"]
            assert r["baseline_exit"] == "0"
        elif r["fixture"] == "reserved_word":
            assert (
                r["test"] == "riscv-dasics-call" and r["baseline_exit"] == "55"
            )
        else:
            assert (
                r["test"] == "riscv-dasics-proreg"
                and r["fixture"] == "added_arguments"
            )

    cases = rows("compat", 275)
    assert len({(r["group"], r["case"]) for r in cases}) == 275
    assert len({r["image_id"] for r in cases}) == 219
    assert sum(int(r["nonHost"]) for r in cases) == 664290
    assert Counter(r["trace"] for r in cases) == {"binary": 259, "none": 16}
    assert all(
        r["outcome"] == "pass" and r["config"] == "binary" for r in cases
    )
    slots = rows("registers", 63)
    regs = {f"x{i}" for i in range(1, 32)} | {f"f{i}" for i in range(32)}
    assert {r["reg"] for r in slots} == regs and len(
        {r["slot"] for r in slots}
    ) == 63
    for r in slots:
        assert int(r["owner"]) == int(r["save"]) + 1
        assert (
            int(r["capture"])
            <= int(r["retire"])
            <= int(r["send"])
            <= int(r["ack"])
        )


def check_gates():
    for name, calls in (("gates", 14), ("joint", 294)):
        data = rows(name, 9)
        assert {r["mode"] for r in data} == MODES
        for r in data:
            assert int(r["calls"]) == calls
            assert int(r["cfg_retired"]) == calls * int(r["mode"] != "sw")
            if name == "gates":
                assert (
                    r["entry_zero_checks"]
                    == r["clobber_readback_checks"]
                    == r["restore_checks"]
                    == "14"
                )
                assert int(r["preclears"]) == (
                    0 if r["mode"].startswith("a_") else 14 * 19
                )
                assert (
                    r["clr_g"] == r["clr_f"] == r["leave"] == r["cfg_retired"]
                )
            else:
                assert r["setup"] == "14" and r["chroma"] == "280"
                assert (
                    r["entry_checks"]
                    == r["clobber_checks"]
                    == r["restored_calls"]
                    == r["dirty_returns"]
                    == "294"
                )

    data = rows("paths", 18)
    assert {(r["group"], r["mode"]) for r in data} == set(
        product(("gates", "joint"), MODES)
    )
    for r in data:
        assert (
            r["matched_path_tick_delta"] == r["matched_path_inst_delta"] == "0"
        )
        assert r["trace"] == "identical"
    tests = rows("controlled", 3)
    for r in tests:
        assert r["standalone_rows"] == r["production_rows"] == r["equal_rows"]
    assert {r["test"]: int(r["equal_rows"]) for r in tests} == dict(
        check=306, pressure=198, timing=612
    )


def verify():
    if not __debug__:
        raise RuntimeError("Run without Python optimization")
    check_decode()
    check_rename()
    check_lazy()
    check_history()
    check_gates()
    print("PASS production CLR.A regression tables")


if __name__ == "__main__":
    verify()
