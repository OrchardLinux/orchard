/* SPDX-License-Identifier: MIT
 * Copyright (C) 2019 Ilya Zhuravlev (amonet lk-payload/linker.x).
 * Where the microloader loads and enters the payload (common.h PAYLOAD_DST). */
OUTPUT_FORMAT("elf32-littlearm")
OUTPUT_ARCH(arm)
ENTRY(start)
SECTIONS
{
  . = 0x81000000;
  .text   : { *(.text.start) *(.text .text.*) }
  .rodata : { *(.rodata .rodata.*) }
  .data   : { *(.data .data.*) }
  .bss    : { *(.bss .bss.*) *(COMMON) }
  /DISCARD/ : { *(.ARM.exidx*) *(.ARM.attributes) *(.comment) *(.note*) }
}
