/* SPDX-License-Identifier: BSD-3-Clause */
SECTIONS {
  .huff_code ALIGN(8) : {
    __dasics_untrusted_start = .;
    KEEP(*(.dasics.huff.body))
    KEEP(*(.dasics.huff.failure))
    . = ALIGN(8);
    __dasics_untrusted_end = .;
  }
  __dasics_trusted_start = (SIZEOF(.init) ? ADDR(.init) : ADDR(.text)) & ~7;
  __dasics_trusted_end = ADDR(.huff_code);
}
INSERT AFTER .fini;
SECTIONS {
  .huff_state ALIGN(4096) (NOLOAD) : {
    __dasics_context_base = .; . += __dasics_context_size;
    __huff_stack_bottom = .; . += 32768; __huff_stack_top = .;
    huff_freq = .; . += 1040; huff_len = .; . += 264;
  }
  .huff_ro ALIGN(8) : {
    __huff_ro_start = .; b_huff_guard_slot = .; QUAD(b_huff_guard)
    b_huff_guard = .; QUAD(0x4e2172c73d915800)
    __huff_ro_end = .;
  }
}
INSERT AFTER .bss;
