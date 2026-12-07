# SPDX-License-Identifier: BSD-3-Clause
"""Check that both policies expose the same gate, body and storage addresses."""

from elftools.elf.elffile import ELFFile

SYMBOLS = (
    "sort_gate",
    "gate_call",
    "gate_return",
    "gate_ret",
    "__dasics_context_base",
    "__sort_stack_lo",
    "__sort_stack_hi",
    "__sort_ro_lo",
    "__sort_ro_hi",
    "__dasics_trusted_start",
    "__dasics_trusted_end",
    "__dasics_untrusted_start",
    "b_fallback_sort",
    "b_fallback_end",
    "__dasics_untrusted_end",
    "b_sort_memset",
    "sort_assert_fail",
)


def addresses(path):
    with open(path, "rb") as stream:
        table = ELFFile(stream).get_section_by_name(".symtab")
        return {
            name: table.get_symbol_by_name(name)[0]["st_value"]
            for name in SYMBOLS
        }


sw = addresses("build/sw.elf")
hw = addresses("build/hw.elf")
assert sw == hw, "Gate or workload layout differs between policies"
assert (
    sw["__dasics_trusted_end"]
    <= sw["__dasics_untrusted_start"]
    <= sw["b_sort_memset"]
    < sw["b_fallback_sort"]
    < sw["b_fallback_end"]
    <= sw["__dasics_untrusted_end"]
)
assert sw["__sort_stack_hi"] - sw["__sort_stack_lo"] == 65536
