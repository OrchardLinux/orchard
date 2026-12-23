/* SPDX-License-Identifier: MIT
 * The few C library functions the LK payload uses, Orchard's own
 * (amonet links mpaland/printf and its own libc.c instead). */
#pragma once

#include <stddef.h>

void *memcpy(void *dst, const void *src, size_t n);
void *memset(void *dst, int c, size_t n);
int memcmp(const void *a, const void *b, size_t n);
char *strcpy(char *dst, const char *src);
int strncmp(const char *a, const char *b, size_t n);
/* %s %c %d %u %x %X %p, with a zero-padded width (%08x); to the UART. */
int printf(const char *format, ...);
