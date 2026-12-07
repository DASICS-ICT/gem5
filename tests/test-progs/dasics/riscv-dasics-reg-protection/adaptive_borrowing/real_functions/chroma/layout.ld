/* SPDX-License-Identifier: BSD-3-Clause */
SECTIONS {
    .h264_b_text ALIGN(8) : {
        __dasics_untrusted_start = .;
        KEEP(*(.h264.body)) KEEP(*(.h264.sign))
        . = ALIGN(8); __dasics_untrusted_end = .;
    }
    __dasics_trusted_start = (SIZEOF(.init) ? ADDR(.init) : SIZEOF(.plt) ? ADDR(.plt) : ADDR(.text)) & ~7;
    __dasics_trusted_end = ADDR(.h264_b_text);
}
INSERT AFTER .fini;
SECTIONS {
    .h264_ro ALIGN(8) (READONLY) : { h_ro = .; KEEP(*(.h264.ro)) . = ALIGN(8); h_ro_end = .; }
    .h264_data ALIGN(4096) (NOLOAD) : { h_data = .; KEEP(*(.chroma.view)) . = ALIGN(8); h_data_end = .; }
    .h264_result ALIGN(8) (NOLOAD) : { h_result = .; KEEP(*(.chroma.result)) h_result_end = .; }
    .h264_stack ALIGN(4096) (NOLOAD) : { h_stack = .; . += 16384; h_stack_end = .; }
    .h264_context ALIGN(4096) (NOLOAD) : { __dasics_context_base = .; . += 512; }
}
INSERT AFTER .bss;
ASSERT(__dasics_untrusted_start==b_chroma && h_data_end<=h_stack && h_stack_end<=__dasics_context_base, "bad h264 gate layout")

ASSERT(h_result_end-h_result==64 && h_data_end<=h_result && h_result_end<=h_stack, "invalid prediction/output region")
