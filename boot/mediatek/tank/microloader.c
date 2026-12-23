/* SPDX-License-Identifier: MIT
 * Copyright (C) 2019 Ilya Zhuravlev (amonet microloader/main.c); ported into
 * Orchard 2026-12-23 (LICENSES/amonet.txt). Orchard: the console text only.
 *
 * Runs inside Amazon's old LK, entered by the return chain in the boot
 * partition's first header (inject.py): reads the LK payload from eMMC boot0
 * at 0x80000 into RAM and enters it. At most 0x200 bytes (inject.py checks).
 */
#include "common.h"

static void put(const char *line)
{
    for (const char *c = line; *c; c++) {
        if (*c == '\n')
            uart_put('\r');
        uart_put(*c);
    }
}

int main(void)
{
    put("orchard microloader\n");
    struct device_t *dev = get_device();
    void *dst = (void *)PAYLOAD_DST;
    dev->read(dev, PAYLOAD_SRC, dst, PAYLOAD_SIZE, BOOT0_PART);
    cache_clean(dst, PAYLOAD_SIZE);
    void (*payload)(void) = (void (*)(void))dst;
    payload();
    put("the LK payload returned\n");
    for (;;)
        ;
}
