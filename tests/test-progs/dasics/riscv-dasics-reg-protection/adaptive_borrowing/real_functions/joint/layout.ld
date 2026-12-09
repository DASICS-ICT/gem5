/* SPDX-License-Identifier: BSD-3-Clause */
SECTIONS {
    .joint_untrusted ALIGN(8) : {
        __dasics_untrusted_start = .;
        __setup_text_lo = .;
        KEEP(*(.h264.body)) KEEP(*(.h264.sign))
        . = ALIGN(8); __setup_text_hi = .;
        __chroma_text_lo = .;
        KEEP(*(.chroma.body))
        . = ALIGN(8); __chroma_text_hi = .;
        __dasics_untrusted_end = .;
    }
    __dasics_trusted_start = (SIZEOF(.init) ? ADDR(.init) :
                             SIZEOF(.plt) ? ADDR(.plt) : ADDR(.text)) & ~7;
    __dasics_trusted_end = ADDR(.joint_untrusted);
}
INSERT AFTER .fini;
SECTIONS {
    .setup_ro ALIGN(8) (READONLY) : {
        setup_ro = .; KEEP(*(.h264.ro)) . = ALIGN(8); setup_ro_end = .;
    }
    .chroma_ro ALIGN(8) (READONLY) : {
        chroma_ro = .; KEEP(*(.chroma.ro)) . = ALIGN(8); chroma_ro_end = .;
    }
    .setup_data ALIGN(4096) (NOLOAD) : {
        setup_data = .; KEEP(*(.h264.shared)) . = ALIGN(8); setup_data_end = .;
    }
    .chroma_data ALIGN(4096) (NOLOAD) : {
        chroma_data = .; KEEP(*(.chroma.view)) . = ALIGN(8); chroma_data_end = .;
    }
    .chroma_result ALIGN(8) (NOLOAD) : {
        chroma_result = .; KEEP(*(.chroma.result)) chroma_result_end = .;
    }
    .joint_stacks ALIGN(4096) (NOLOAD) : {
        setup_stack = .; . += 16384; setup_stack_end = .;
        chroma_stack = .; . += 16384; chroma_stack_end = .;
    }
    .joint_context ALIGN(4096) (NOLOAD) : {
        __dasics_context_base = .; . += setup_context_size;
    }
    __dasics_context_size = setup_context_size;
}
INSERT AFTER .bss;
ASSERT(__setup_text_lo == b_SetupFastFullPelSearch && __chroma_text_lo == b_chroma,
       "invalid library entry or order")
ASSERT(chroma_result_end - chroma_result == 64 && chroma_result_end <= setup_stack,
       "invalid chroma output bounds")
ASSERT(setup_context_size == 512 && chroma_context_size == setup_context_size,
       "inconsistent DASICS register context ABI")
