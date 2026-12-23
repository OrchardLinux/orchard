/* SPDX-License-Identifier: MIT
 * Copyright (C) 2019 Ilya Zhuravlev (amonet microloader/start.S); ported into
 * Orchard 2026-12-23 (LICENSES/amonet.txt).
 *
 * Entered in ARM state by the return chain. The stack goes right below the
 * LK payload's place: 0x81000000, as TWRP's amonet microloader for tank has it
 * (its microloader_bin[] starts e3a0d481, mov sp, #0x81000000).
 */
    .syntax unified
    .arm
    .global start
    .section .text.start, "ax"
start:
    mov sp, #0x81000000
    blx main
