/* SPDX-License-Identifier: BSD-3-Clause */
SECTIONS {
    .gro_exec ALIGN(4096) : {
        __dasics_untrusted_start = .;
        . += 0x2ea;
        KEEP(*(.gro_kernel))
        . = ALIGN(8);
        __dasics_untrusted_end = .;
        /* Match the PC-relative positions of all three constants. */
        . = 0xbee40;
        __gro_ro = .;
        KEEP(*(.gro_literals))
        . = ALIGN(8);
        __gro_ro_end = .;
    }
    __dasics_trusted_start = (SIZEOF(.init) ? ADDR(.init) : ADDR(.text)) & ~7;
    __dasics_trusted_end = ADDR(.gro_exec);
}
INSERT AFTER .fini;
SECTIONS {
    .gro_argdata ALIGN(4096) (NOLOAD) : {
        __gro_inputs = .;
        KEEP(*(.gro_inputs))
        __gro_inputs_end = .;
        __gro_outputs = .;
        KEEP(*(.gro_outputs))
        __gro_outputs_end = .;
    }
    .gro_stack ALIGN(4096) (NOLOAD) : {
        __gro_stack = .;
        . += 16384;
        __gro_stack_end = .;
    }
    .gro_frame ALIGN(4096) (NOLOAD) : {
        __dasics_context_base = .;
        . += __dasics_context_size;
    }
}
INSERT AFTER .bss;
ASSERT((inl1130_ - __dasics_untrusted_start) == 0x2ea, "Bad body alignment")
ASSERT((__gro_ro - inl1130_) == (0xfbe40 - 0x3d2ea), "Bad literals")
ASSERT(__dasics_context_size == 512, "Bad context frame")
