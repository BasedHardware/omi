/* mps2-an505 secure aliases: 4 MB code SRAM, 2 MB data SRAM */
MEMORY { CODE (rx) : ORIGIN = 0x10000000, LENGTH = 4M  DATA (rwx) : ORIGIN = 0x38000000, LENGTH = 2M }
ENTRY(Reset_Handler)
SECTIONS {
  .text : { KEEP(*(.vectors)) *(.text*) *(.rodata*) . = ALIGN(4); _pcm_start = .; KEEP(*(.pcm)) . = ALIGN(4); _pcm_end = .; } > CODE
  .ARM.exidx : { *(.ARM.exidx*) } > CODE
  _sidata = LOADADDR(.data);
  .data : { . = ALIGN(4); _sdata = .; *(.data*) . = ALIGN(4); _edata = .; } > DATA AT > CODE
  .bss : { . = ALIGN(4); _sbss = .; *(.bss*) *(COMMON) . = ALIGN(4); _ebss = .; } > DATA
  _stack_top = ORIGIN(DATA) + LENGTH(DATA);
}
