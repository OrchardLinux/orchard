/* SPDX-License-Identifier: MIT
 * Copyright (C) 2019 Ilya Zhuravlev (amonet lk-payload/main.c); ported to the
 * Fire 7 and the Fire TV Stick by k4y0z and chaosmaster (amonet's tank
 * branch). Ported into Orchard 2026-12-23 (LICENSES/amonet.txt).
 *
 * Orchard's changes: its own small libc (libc.c), the console text, and no
 * write hook (amonet's is compiled out too). The boot logic is amonet's.
 *
 * Entered by the microloader from eMMC boot0 + 0x80000, inside Amazon's old
 * LK, before LK reads a kernel. It
 * - puts back the LK data the boot header's return chain overwrote,
 * - marks the stick unlocked (LK then boots an unsigned image),
 * - hooks LK's eMMC read: a read of the start of `boot` or `recovery` returns
 *   the image's own header from +0x400 instead of the fake one (inject.py),
 * - and goes on into LK's boot (app()).
 * A stick whose GPT lacks boot, recovery or UBOOT, or whose MISC asks for it
 * (FASTBOOT_PLEASE, boot-amonet), goes to Amazon's fastboot instead.
 */
#include "common.h"
#include "libc.h"

/* LK's own eMMC read and write (amonet). */
static int (*original_read)(struct device_t *dev, uint64_t block_off, void *dst, size_t sz, uint32_t part) = (void *)0x81e33e69u;

static uint64_t g_boot, g_recovery, g_lk, g_misc;

/* Where the boot header's copy overwrote LK's data (0x81e68000), and what was
 * there: amonet's bytes for this LK build. */
#define LK_OVERWRITTEN 0x81e68000u
static const unsigned char overwritten[] = {
    0x71, 0x12, 0xe0, 0x81, 0x39, 0x14, 0xe0, 0x81, 0x49, 0x10, 0xe0, 0x81, 0xc1, 0x12, 0xe0, 0x81,
    0x35, 0x14, 0xe0, 0x81, 0x00, 0x44, 0xe6, 0x81, 0x65, 0x11, 0xe0, 0x81, 0xe5, 0x11, 0xe0, 0x81,
};

static int read_func(struct device_t *dev, uint64_t block_off, void *dst, size_t sz, int part)
{
    if (block_off == g_boot * 0x200 || block_off == g_recovery * 0x200) {
        printf("boot image header from +0x400 (read from 0x%08x)\n", (unsigned)(uintptr_t)__builtin_return_address(0));
        if (sz < 0x400)
            return original_read(dev, block_off + 0x400, dst, sz, part);
        int ret = original_read(dev, block_off, dst, sz, part);
        void *second_copy = (char *)dst + 0x400;
        memcpy(dst, second_copy, 0x400);
        memset(second_copy, 0, 0x400);
        return ret;
    }
    return original_read(dev, block_off, dst, sz, part);
}

/* boot, recovery, UBOOT and MISC by name in the first 16 GPT entries. */
static void parse_gpt(void)
{
    uint8_t raw[0x800] = {0};
    struct device_t *dev = get_device();
    /* Nothing clears .bss: the microloader reads whatever boot0 holds behind the payload. */
    g_boot = g_recovery = g_lk = g_misc = 0;
    dev->read(dev, 0x400, raw, sizeof(raw), USER_PART);
    for (size_t i = 0; i < sizeof(raw) / 0x80; ++i) {
        uint8_t *ptr = &raw[i * 0x80];
        uint8_t *name = ptr + 0x38;
        uint32_t start;
        memcpy(&start, ptr + 0x20, 4);
        if (memcmp(name, "b\0o\0o\0t\0\0\0", 10) == 0)
            g_boot = start;
        else if (memcmp(name, "r\0e\0c\0o\0v\0e\0r\0y\0\0\0", 18) == 0)
            g_recovery = start;
        else if (memcmp(name, "U\0B\0O\0O\0T\0\0\0", 12) == 0)
            g_lk = start;
        else if (memcmp(name, "M\0I\0S\0C\0\0\0", 10) == 0)
            g_misc = start;
    }
    printf("boot 0x%08x recovery 0x%08x UBOOT 0x%08x MISC 0x%08x\n", (unsigned)g_boot, (unsigned)g_recovery,
           (unsigned)g_lk, (unsigned)g_misc);
}

int main(void)
{
    printf("orchard LK payload (amonet: xyz, k4y0z, chaosmaster)\n");
    int fastboot = 0;
    parse_gpt();
    if (!g_boot || !g_recovery || !g_lk) {
        printf("no boot, recovery or UBOOT in the GPT: fastboot\n");
        fastboot = 1;
    }

    int (*app)(void) = (void *)0x81e3cb31u;
    struct device_t *dev = get_device();
    uint32_t *boot_mode = (uint32_t *)LK_BOOT_MODE;

    memcpy((void *)LK_OVERWRITTEN, overwritten, sizeof(overwritten));

    uint8_t bootloader_msg[0x10] = {0};
    /* The fake header's own flag (amonet's microloader can carry one). */
    char *tmp = (char *)0x81e683b0u;
    if (strncmp(tmp, "FASTBOOT_PLEASE", 15) == 0) {
        fastboot = 1;
    } else if (*boot_mode == 4) {
        /* factory and factory advanced boot */
        fastboot = 1;
    } else if (*boot_mode == 6) {
        /* advanced factory boot: recovery (the stick has no buttons) */
        *boot_mode = 2;
    } else if (g_misc) {
        dev->read(dev, g_misc * 0x200, bootloader_msg, 0x10, USER_PART);
        if (strncmp((char *)bootloader_msg, "boot-amonet", 11) == 0) {
            /* a one-time flag */
            fastboot = 1;
            memset(bootloader_msg, 0, 0x10);
            dev->write(dev, bootloader_msg, g_misc * 0x200, 0x10, USER_PART);
        } else if (strncmp((char *)bootloader_msg, "FASTBOOT_PLEASE", 15) == 0) {
            /* a lasting flag, cleared by a recovery boot */
            if (*boot_mode == 2) {
                memset(bootloader_msg, 0, 0x10);
                dev->write(dev, bootloader_msg, g_misc * 0x200, 0x10, USER_PART);
            } else {
                fastboot = 1;
            }
        }
    }

    uint16_t *patch;
    if (fastboot) {
        patch = (uint16_t *)0x81e3cb60u;
        *patch = 0xe003;
        video_printf("=> FASTBOOT mode (%d)\n", *boot_mode);
    } else if (*boot_mode == 2) {
        video_printf("=> RECOVERY mode...");
    }

    /* The stick is unlocked: movs r0, #1; bx lr */
    patch = (uint16_t *)0x81e20a1cu;
    *patch++ = 0x2001;
    *patch = 0x4770;
    /* amzn_verify_limited_unlock: movs r0, #0; bx lr */
    patch = (uint16_t *)0x81e20c3cu;
    *patch++ = 0x2000;
    *patch = 0x4770;

    /* The kernel's console on the UART (LK's command line strings). */
    strcpy((char *)0x81e55f28u, "printk.disable_uart=0");
    strcpy((char *)0x81e55e10u, " printk.disable_uart=0");

    if (!fastboot) {
        original_read = (void *)dev->read;
        *(volatile uint32_t *)0x81e6200cu = (uint32_t)(uintptr_t)read_func;
        *(volatile uint32_t *)&dev->read = (uint32_t)(uintptr_t)read_func;
    }

    cache_clean((void *)0x81e00000u, 0x800 * 0x200);
    app();
    for (;;)
        ;
}
