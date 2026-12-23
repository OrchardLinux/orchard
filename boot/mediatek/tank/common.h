/* SPDX-License-Identifier: MIT
 * Copyright (C) 2019 Ilya Zhuravlev (amonet); the tank addresses by k4y0z and
 * chaosmaster (amonet's tank branch). Ported into Orchard 2026-12-23
 * (LICENSES/amonet.txt).
 *
 * What the LK payload and the microloader know of Amazon's old tank LK, the
 * one Amazon's update puts into UBOOT that devices/tank/emmc.toml names by
 * SHA-256: where it keeps its block device, its cache maintenance and its
 * screen printf, each at a fixed address of that build. Every address is
 * amonet's (lk-payload/common.h, tank branch); none is checked against an LK
 * here, so nothing may run against another LK build.
 */
#pragma once

#include <stddef.h>
#include <stdint.h>

/* LK's block device: two function pointers at +0x10 and +0x14. */
struct device_t {
    uint32_t unk1;
    uint32_t unk2;
    uint32_t unk3;
    uint32_t unk4;
    size_t (*read)(struct device_t *dev, uint64_t dev_addr, void *dst, uint32_t size, uint32_t part);
    size_t (*write)(struct device_t *dev, void *src, uint64_t block_off, size_t size, uint32_t part);
};

#define LK_GET_DEVICE    0x81e342f5u  /* Thumb */
#define LK_CACHE_CLEAN   0x81e3ab94u
#define LK_VIDEO_PRINTF  0x81e404e9u  /* Thumb */
#define LK_BOOT_MODE     0x81e693dcu

static struct device_t *(*const get_device)(void) = (void *)LK_GET_DEVICE;
static void (*const cache_clean)(void *addr, size_t size) = (void *)LK_CACHE_CLEAN;
static size_t (*const video_printf)(const char *format, ...) = (void *)LK_VIDEO_PRINTF;

/* Where the microloader loads the LK payload from (eMMC boot0) and to. */
#define PAYLOAD_DST   0x81000000u
#define PAYLOAD_SRC   0x80000u
#define PAYLOAD_SIZE  0x80000u

/* LK's partition numbers: boot0 and the user area. */
#define BOOT0_PART 1
#define USER_PART  8

/* The stick's UART0 (amonet; the console Fire OS and our kernel use). */
#define UART_LSR 0x11002014u
#define UART_THR 0x11002000u

static inline void uart_put(int ch)
{
    while (!(*(volatile uint32_t *)UART_LSR & 0x20))
        ;
    *(volatile uint32_t *)UART_THR = (uint32_t)ch;
}
