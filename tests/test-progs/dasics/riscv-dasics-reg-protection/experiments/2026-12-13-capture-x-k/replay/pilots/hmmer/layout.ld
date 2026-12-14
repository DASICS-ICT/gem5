/* SPDX-License-Identifier: BSD-3-Clause */
SECTIONS {
  .hmmer_text ALIGN(8) : {
    __dasics_untrusted_start = .;
    KEEP(*(.hmmer.body))
    KEEP(*(.hmmer.helpers))
    . = ALIGN(8);
    __dasics_untrusted_end = .;
  }
  __dasics_trusted_start = (SIZEOF(.init) ? ADDR(.init) :
                            SIZEOF(.plt) ? ADDR(.plt) : ADDR(.text)) & ~7;
  __dasics_trusted_end = ADDR(.hmmer_text);
}
INSERT AFTER .fini;
SECTIONS {
  .hmmer_input ALIGN(4096) : {
    hmmer_input = .;
    KEEP(*(.hmmer.constants))
    KEEP(*(.hmmer.args))
    . = ALIGN(8);
    hmmer_input_end = .;
  }
  .hmmer_result ALIGN(4096) (NOLOAD) : {
    hmmer_result = .;
    KEEP(*(.hmmer.result))
    . = ALIGN(8);
    hmmer_result_end = .;
  }
  .hmmer_stack ALIGN(4096) (NOLOAD) : {
    hmmer_stack = .;
    . += 16384;
    hmmer_stack_end = .;
  }
  .hmmer_context ALIGN(4096) (NOLOAD) : {
    __dasics_context_base = .;
    . += 4096;
  }
}
INSERT AFTER .bss;
ASSERT(__dasics_untrusted_start == b_P7Viterbi, "bad entry")
ASSERT(hmmer_input_end <= hmmer_result, "overlap with input")
ASSERT(hmmer_result_end <= hmmer_stack, "overlap with stack")
ASSERT(hmmer_stack_end <= __dasics_context_base, "overlap with frame")
