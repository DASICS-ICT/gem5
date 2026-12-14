/* SPDX-License-Identifier: BSD-3-Clause */
SECTIONS {
    .zeus_text ALIGN(8) : {
        __dasics_untrusted_start = .;
        KEEP(*(.avisc.body))
        . = ALIGN(8);
        __dasics_untrusted_end = .;
    }
    __dasics_trusted_start = (SIZEOF(.init) ? ADDR(.init) : SIZEOF(.plt) ? ADDR(.plt) : ADDR(.text)) & ~7;
    __dasics_trusted_end = ADDR(.zeus_text);
}
INSERT AFTER .fini;
SECTIONS {
    .zeus_const ALIGN(8) (READONLY) : {
        z_const = .;
        KEEP(*(.avisc.const))
        z_const_end = .;
    }
}
INSERT AFTER .rodata;
SECTIONS {
    .zeus_stack ALIGN(4096) (NOLOAD) : {
        z_stack = .;
        . += 16384;
        z_top = .;
    }
    .zeus_frame ALIGN(4096) (NOLOAD) : {
        __dasics_context_base = .;
        . += 512;
    }
}
INSERT AFTER .bss;
ASSERT(__dasics_untrusted_start == avisc_, "unexpected untrusted start")
ASSERT(z_const_end == z_const+8, "unexpected constant")
ASSERT(z_top <= __dasics_context_base, "context overlaps stack")
