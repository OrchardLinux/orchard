/* SPDX-License-Identifier: MIT
 * Orchard's small libc for the tank LK payload: no allocation, no floats. */
#include <stdarg.h>
#include <stdint.h>

#include "common.h"
#include "libc.h"

void *memcpy(void *dst, const void *src, size_t n)
{
    unsigned char *d = dst;
    const unsigned char *s = src;
    while (n--)
        *d++ = *s++;
    return dst;
}

void *memset(void *dst, int c, size_t n)
{
    unsigned char *d = dst;
    while (n--)
        *d++ = (unsigned char)c;
    return dst;
}

int memcmp(const void *a, const void *b, size_t n)
{
    const unsigned char *x = a, *y = b;
    for (; n; n--, x++, y++)
        if (*x != *y)
            return *x - *y;
    return 0;
}

char *strcpy(char *dst, const char *src)
{
    char *d = dst;
    while ((*d++ = *src++))
        ;
    return dst;
}

int strncmp(const char *a, const char *b, size_t n)
{
    for (; n; n--, a++, b++) {
        if (*a != *b)
            return (unsigned char)*a - (unsigned char)*b;
        if (!*a)
            return 0;
    }
    return 0;
}

static int out(int ch)
{
    if (ch == '\n')
        uart_put('\r');
    uart_put(ch);
    return 1;
}

static int number(uint32_t value, unsigned base, int upper, int width, char pad)
{
    char digits[11];
    int n = 0, written = 0;
    do {
        unsigned d = value % base;
        digits[n++] = (char)(d < 10 ? '0' + d : (upper ? 'A' : 'a') + d - 10);
        value /= base;
    } while (value);
    for (; width > n; width--)
        written += out(pad);
    while (n)
        written += out(digits[--n]);
    return written;
}

int printf(const char *format, ...)
{
    va_list args;
    int written = 0;
    va_start(args, format);
    for (const char *f = format; *f; f++) {
        if (*f != '%') {
            written += out(*f);
            continue;
        }
        char pad = ' ';
        int width = 0;
        if (*++f == '0')
            pad = *f++;
        while (*f >= '0' && *f <= '9')
            width = width * 10 + (*f++ - '0');
        switch (*f) {
        case 's':
            for (const char *s = va_arg(args, const char *); s && *s; s++)
                written += out(*s);
            break;
        case 'c':
            written += out(va_arg(args, int));
            break;
        case 'd': {
            int value = va_arg(args, int);
            if (value < 0) {
                written += out('-');
                value = -value;
            }
            written += number((uint32_t)value, 10, 0, width, pad);
            break;
        }
        case 'u':
            written += number(va_arg(args, unsigned), 10, 0, width, pad);
            break;
        case 'x':
        case 'X':
            written += number(va_arg(args, unsigned), 16, *f == 'X', width, pad);
            break;
        case 'p':
            written += out('0') + out('x');
            written += number((uint32_t)(uintptr_t)va_arg(args, void *), 16, 0, 8, '0');
            break;
        case '%':
            written += out('%');
            break;
        case 0:
            f--;
            break;
        default:
            written += out('%') + out(*f);
        }
    }
    va_end(args);
    return written;
}
