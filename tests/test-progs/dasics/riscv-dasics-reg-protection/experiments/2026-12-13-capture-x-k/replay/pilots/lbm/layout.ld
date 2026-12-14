/* SPDX-License-Identifier: BSD-3-Clause */
SECTIONS {
    .lbm_code ALIGN(8) : {
        __dasics_untrusted_start = .;
        KEEP(*(.lbm.body))
        . = ALIGN(8);
        __dasics_untrusted_end = .;
    }
    .lbm_ro (b_lbm + lbm_ro_delta) (READONLY) : {
        lbm_ro = .;
        KEEP(*(.lbm.ro))
        lbm_ro_end = .;
    }
    __dasics_trusted_start = (SIZEOF(.init) ? ADDR(.init) :
        SIZEOF(.plt) ? ADDR(.plt) : ADDR(.text)) & ~7;
    __dasics_trusted_end = ADDR(.lbm_code);
}
INSERT AFTER .fini;
SECTIONS {
    .lbm_data ALIGN(4096) (NOLOAD) : {
        lbm_source = .;
        KEEP(*(.lbm.source))
        lbm_source_end = .;
        . = ALIGN(4096);
        lbm_destination = .;
        KEEP(*(.lbm.destination))
        lbm_destination_end = .;
        . = ALIGN(4096);
        lbm_stack = .;
        . += 16384;
        lbm_stack_end = .;
        __dasics_context_base = .;
        . += 4096;
    }
}
INSERT AFTER .bss;
ASSERT(lbm_source == grid_source && lbm_destination == grid_destination,
       "Mismatched DASICS grid bases")
ASSERT(lbm_source_end - lbm_source == 214400000 &&
       lbm_destination_end - lbm_destination == 214400000,
       "Mismatched DASICS grid lengths")
ASSERT(lbm_ro - b_lbm == lbm_ro_delta && (lbm_ro & 7) == 0,
       "Invalid PC-relative constant layout")
