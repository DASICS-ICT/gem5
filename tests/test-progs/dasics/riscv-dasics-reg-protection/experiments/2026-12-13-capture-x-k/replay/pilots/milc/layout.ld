/* SPDX-License-Identifier: BSD-3-Clause */
SECTIONS {
    .milc_text ALIGN(8) : {
        __dasics_untrusted_start = .;
        KEEP(*(.milc.body))
        . = ALIGN(8); __dasics_untrusted_end = .;
    }
    __dasics_trusted_start = (SIZEOF(.init) ? ADDR(.init) : SIZEOF(.plt) ? ADDR(.plt) : ADDR(.text)) & ~7;
    __dasics_trusted_end = ADDR(.milc_text);
}
INSERT AFTER .fini;

SECTIONS {
    .milc_ro ALIGN(8) (READONLY) : {
        milc_ro = .;
        KEEP(*(.milc.ro))
        milc_ro_end = .;
    }
    .milc_state ALIGN(4096) (NOLOAD) : {
        milc_state = .;
        KEEP(*(.milc.state))
        milc_state_end = .;
    }
    .milc_stack ALIGN(4096) (NOLOAD) : {
        milc_stack = .;
        . += 16384;
        milc_stack_end = .;
    }
    .milc_context ALIGN(4096) (NOLOAD) : {
        __dasics_context_base = .;
        . += 4096;
    }
}
INSERT AFTER .bss;
ASSERT(reunit_su3 == __dasics_untrusted_start, "unexpected function layout")
ASSERT(milc_ro_end - milc_ro == 16 && milc_state_end - milc_state == 16,
       "unexpected input or mutable state")
ASSERT(milc_stack_end <= __dasics_context_base, "stack overlaps context")
