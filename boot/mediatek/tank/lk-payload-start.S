/* SPDX-License-Identifier: MIT
 * Copyright (C) 2019 Ilya Zhuravlev (amonet lk-payload/start.S); ported into
 * Orchard 2026-12-23 (LICENSES/amonet.txt).
 *
 * Called by the microloader (a plain call, ARM state at 0x81000000). amonet's
 * Fire 7 start.S set the stack to 0x42000000, which is no RAM on the MT8127
 * (DRAM from 0x80000000); its tank branch's start.S is not in the material we
 * have. Orchard keeps the microloader's stack (just below 0x81000000), which
 * LK's own boot then runs on: unverified on a stick.
 */
    .syntax unified
    .arm
    .global start
    .section .text.start, "ax"
start:
    blx main
1:  b 1b
