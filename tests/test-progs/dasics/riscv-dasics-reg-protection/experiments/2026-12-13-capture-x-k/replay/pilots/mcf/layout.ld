/* SPDX-License-Identifier: BSD-3-Clause */
SECTIONS {
  .mcf_body ALIGN(8): {
    __dasics_untrusted_start = .;
    KEEP(*(.mcf.text))
    . = ALIGN(8);
    __dasics_untrusted_end = .;
  }
  __dasics_trusted_start = (SIZEOF(.init) ? ADDR(.init) : ADDR(.text)) & ~7;
  __dasics_trusted_end = ADDR(.mcf_body);
}
INSERT AFTER .fini;
SECTIONS {
  .mcf_globals ALIGN(8): {
    __mcf_data_lo = .;
    KEEP(*(.mcf.data))
    KEEP(*(.mcf.bss))
    . = ALIGN(8);
    mcf_result = .;
    QUAD(0)
    __mcf_data_hi = .;
  }
  .mcf_private ALIGN(4096) (NOLOAD): {
    __dasics_context_base = .;
    . += 4096;
    __mcf_stack_lo = .;
    . += 65536;
    __mcf_stack_hi = .;
  }
}
INSERT AFTER .bss;
