/* SPDX-License-Identifier: BSD-3-Clause */
SECTIONS {
  .sort_code ALIGN(8): {
    __dasics_untrusted_start = .;
    KEEP(*(.dasics.sort.memset .dasics.sort.error))
    . = ALIGN(8);
    KEEP(*(.dasics.sort.body))
    __dasics_untrusted_end = (b_fallback_end + 7) & ~7;
  }
  __dasics_trusted_start = (SIZEOF(.init) ? ADDR(.init) : ADDR(.text)) & ~7;
  __dasics_trusted_end = ADDR(.sort_code);
}
INSERT AFTER .fini;
SECTIONS {
  .sort_private ALIGN(4096) (NOLOAD): {
    __dasics_context_base = .; . += __dasics_context_size;
    __sort_stack_lo = .; . += 65536; __sort_stack_hi = .;

  }
  .sort_ro ALIGN(8): {
    __sort_ro_lo = .; b_guard_slot = .; QUAD(b_guard)
    b_guard = .; QUAD(0xdfabb598def81200)
    b_stderr_slot = .; QUAD(0)
    KEEP(*(.dasics.sort.ro .dasics.sort.str))
    . = ALIGN(8); __sort_ro_hi = .;
  }
}
INSERT AFTER .bss;
