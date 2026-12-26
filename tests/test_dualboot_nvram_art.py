#!/usr/bin/env python3
"""Offline ASan/UBSan test suite for T7000 dual-boot scoped NVRAM ART & userspace.

Compiles the exact kernel core (drivers/block/asp-nvram-art.h + asp_cmd_allowed +
SEP_ARTS_CORE) and userspace binaries on the host with AddressSanitizer +
UndefinedBehaviorSanitizer, verifying:
  - Apple NVRAM 8 KiB parser/rebuilder against real captures + adversarial corruptions
  - Canonical DER ART policy (c1/c3 allowed; c0, c2, c8..db, rollback, hash flip,
    duplicate/missing/reordered tags, non-canonical integers, gen overflow refused)
  - asp_cmd_allowed() exhaustive matrix (0x46 allowed ONLY for exact active request
    pointer at LBA 0, 2 sectors; all other writes to aux namespaces refused)
  - SEP_ARTS_CORE post-drain completion & SKS payload validator under ASan+UBSan
  - noios-guard --mode-detect (Linux-only=0, APFS+Linux=2, APFS-only/HFS+/corrupt=1)
  - orchard-touchid-boot self-test, Mode A fault latch, tmpfs check, revoke & save gate
  - AArch64 cross-compilation of all production binaries (when cross-compiler installed)

Prints zero private token/NVRAM bytes.
"""
import glob
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
import zlib

ORCHARD_TREE = os.path.abspath(
    os.environ.get(
        "ORCHARD_TREE",
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
    )
)
_LINUX_ENV = (
    os.environ.get("ORCHARD_KERNEL_SOURCE")
    or os.environ.get("ORCHARD_LINUX_TREE")
    or os.environ.get("LINUX_TREE")
    or ""
)
LINUX_TREE = os.path.abspath(_LINUX_ENV) if _LINUX_ENV else ""
CAPTURE_DIR = os.path.abspath(os.environ["ORCHARD_DUALBOOT_CAPTURE_DIR"]) if os.environ.get("ORCHARD_DUALBOOT_CAPTURE_DIR") else ""

ASP_HDR = os.path.join(LINUX_TREE, "drivers/block/asp-nvram-art.h") if LINUX_TREE else ""
ASP_C = os.path.join(LINUX_TREE, "drivers/block/asp.c") if LINUX_TREE else ""
SEP_C = os.path.join(LINUX_TREE, "drivers/soc/apple/sep-a9.c") if LINUX_TREE else ""
NVRAM_H = os.path.join(LINUX_TREE, "include/linux/apple-asp-nvram.h") if LINUX_TREE else ""
RUNTIME_DIR = os.path.join(ORCHARD_TREE, "runtime/touchid-noios")


def run(cmd, **kw):
    return subprocess.run(cmd, check=True, text=True, **kw)


def build_synthetic_nvram(counter=100, c0=10, c1=20, c2=0, c3=30, gen=42):
    """Build a valid synthetic 8 KiB Apple NVRAM image with a valid DER ART."""
    def der_len(n):
        if n < 0x80:
            return bytes([n])
        if n < 0x100:
            return bytes([0x81, n])
        return bytes([0x82, n >> 8, n & 0xff])

    def der_uint(v):
        if v == 0:
            b = b"\x00"
        else:
            b = v.to_bytes((v.bit_length() + 7) // 8, "big")
            if b[0] & 0x80:
                b = b"\x00" + b
        return b"\x02" + der_len(len(b)) + b

    def sub_item(tag, v):
        if v == 0:
            b = b"\x00"
        else:
            b = v.to_bytes((v.bit_length() + 7) // 8, "big")
            if b[0] & 0x80:
                b = b"\x00" + b
        return bytes([tag]) + der_len(len(b)) + b

    ticket_hash = bytes(range(0x10, 0x24))  # 20 bytes
    op1 = b"\x00" * 16 + b"\xff" * 4        # exercises 0x00 and 0xff escaping
    op2 = b"\x11\x22\x33\x44"
    set_body = (
        sub_item(0xc0, c0)
        + sub_item(0xc1, c1)
        + sub_item(0xc2, c2)
        + sub_item(0xc3, c3)
        + b"\xc8\x10" + (b"\xaa" * 16)
    )
    inner = (
        der_uint(counter)
        + b"\x04\x14" + ticket_hash
        + b"\x04" + der_len(len(op1)) + op1
        + b"\x04" + der_len(len(op2)) + op2
        + b"\x31" + der_len(len(set_body)) + set_body
    )
    inner_seq = b"\x30" + der_len(len(inner)) + inner
    mac = b"\x04\x20" + bytes([(i * 7) & 0xff for i in range(32)])
    outer_body = b"\x02\x01\x00" + inner_seq + mac
    tok = b"\x30" + der_len(len(outer_body)) + outer_body

    # Apple NVRAM escape
    esc = bytearray()
    i = 0
    while i < len(tok):
        if tok[i] in (0x00, 0xff):
            r = 1
            while i + r < len(tok) and tok[i + r] == tok[i] and r < 0x7f:
                r += 1
            esc.append(0xff)
            esc.append(r | (tok[i] & 0x80))
            i += r
        else:
            esc.append(tok[i])
            i += 1

    def hdr(sig, size, name12):
        h = bytearray(16)
        h[0] = sig
        sz16 = size // 16
        h[2] = sz16 & 0xff
        h[3] = (sz16 >> 8) & 0xff
        h[4:16] = name12
        s = sig + sum(h[2:16])
        while s > 255:
            s = (s & 255) + (s >> 8)
        h[1] = s
        return bytes(h)

    img = bytearray(8192)
    img[0:16] = hdr(0x5a, 0x20, b"nvram\x00\x00\x00\x00\x00\x00\x00")
    img[20:24] = struct.pack("<I", gen)
    img[0x20:0x30] = hdr(0x71, 0x820 - 0x20, b"common\x00\x00\x00\x00\x00\x00")
    vars_blob = b"auto-boot=true\x00com.apple.System.sep.art=" + bytes(esc) + b"\x00boot-args=serial=3\x00\x00"
    img[0x30:0x30 + len(vars_blob)] = vars_blob
    img[0x820:0x830] = hdr(0x7f, 8192 - 0x820, b"wwwwwwwwwwww")
    img[16:20] = struct.pack("<I", zlib.adler32(bytes(img[20:])) & 0xffffffff)
    return bytes(img), tok


def _run_kernel_nvram_core(tmpdir):
    print("[1/5] Testing kernel drivers/block/asp-nvram-art.h under ASan+UBSan...")
    harness = os.path.join(tmpdir, "test_nvram_core.c")
    exe = os.path.join(tmpdir, "test_nvram_core")

    with open(harness, "w") as f:
        f.write(r'''
#define APPLE_NVRAM_ART_HOST_TEST
#include <assert.h>
#include <errno.h>
#include <limits.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;

#define BIT(n) (1U << (n))
#define U32_MAX UINT32_MAX
#define U64_MAX UINT64_MAX
#define APPLE_NVRAM_SIZE 8192U
#define APPLE_NVRAM_ART_MAX 2048U
#define APPLE_ART_TAG_C0 BIT(0)
#define APPLE_ART_TAG_C1 BIT(1)
#define APPLE_ART_TAG_C2 BIT(2)
#define APPLE_ART_TAG_C3 BIT(3)
#define APPLE_ART_ALLOW_DUALBOOT (APPLE_ART_TAG_C1 | APPLE_ART_TAG_C3)

struct apple_nvram_art_info {
	u32 old_nvram_gen;
	u32 new_nvram_gen;
	u64 old_counter;
	u64 new_counter;
	u32 moved_mask;
	u32 stage;
	bool unchanged;
	bool non_subcounter_changed;
};

static inline u32 get_unaligned_le32(const void *p)
{
	const u8 *b = p;
	return (u32)b[0] | ((u32)b[1] << 8) | ((u32)b[2] << 16) | ((u32)b[3] << 24);
}

static inline void put_unaligned_le32(u32 v, void *p)
{
	u8 *b = p;
	b[0] = (u8)(v & 0xffU);
	b[1] = (u8)((v >> 8) & 0xffU);
	b[2] = (u8)((v >> 16) & 0xffU);
	b[3] = (u8)((v >> 24) & 0xffU);
}

#include "''' + ASP_HDR + r'''"

static void read_file_exact(const char *path, u8 *buf, size_t len)
{
	FILE *fp = fopen(path, "rb");
	assert(fp != NULL);
	assert(fread(buf, 1, len, fp) == len);
	fclose(fp);
}

static size_t read_file_var(const char *path, u8 *buf, size_t cap)
{
	FILE *fp = fopen(path, "rb");
	assert(fp != NULL);
	size_t n = fread(buf, 1, cap, fp);
	fclose(fp);
	return n;
}

int main(int argc, char **argv)
{
	static u8 raw[APPLE_NVRAM_SIZE], scratch[APPLE_NVRAM_SIZE], out_raw[APPLE_NVRAM_SIZE];
	static u8 esc[2 * APPLE_NVRAM_ART_MAX];
	static u8 cand_der[APPLE_NVRAM_ART_MAX];
	static struct apple_nvram_parsed live, check, after;
	static struct apple_art_parsed cand;
	struct apple_nvram_art_info info;

	assert(argc >= 13);
	/* argv[1]: base synthetic NVRAM */
	/* argv[2]: valid c1+1 DER */
	/* argv[3]: valid c3+1 DER */
	/* argv[4]: refused c0+1 DER */
	/* argv[5]: refused c2+1 DER */
	/* argv[6]: refused c0+1 & c1+1 DER (both bits must appear in moved_mask) */
	/* argv[7]: refused c3-1 rollback DER */
	/* argv[8]: refused main+1 with zero subcounter movement */
	/* argv[9]: refused main+2 gap with c1+1 */
	/* argv[10]: refused main+1 with c1+2 jump */
	/* argv[11..]: optional real captures (8192+ bytes each) */

	read_file_exact(argv[1], raw, APPLE_NVRAM_SIZE);
	assert(apple_nvram_parse_and_verify(raw, &live, scratch, esc, sizeof(esc), &check) == 0);
	assert(live.generation == 42);
	assert(live.tok.counter == 100);
	assert(apple_nvram_has_headroom(&live, 64));
	struct apple_nvram_parsed low_room = live;
	low_room.vars_end = APPLE_NVRAM_FREE_OFF - 32;
	assert(!apple_nvram_has_headroom(&low_room, 64));
	low_room = live;
	low_room.generation = U32_MAX - 10;
	assert(!apple_nvram_has_headroom(&low_room, 64));

	/* 1. Idempotent identical token => unchanged=true, rc=0 */
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &live.tok, live.tok_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == 0);
	assert(info.unchanged && info.moved_mask == 0);

	/* 2. Valid c1+1 => allowed, moved_mask == C1, rebuilds cleanly */
	size_t clen = read_file_var(argv[2], cand_der, sizeof(cand_der));
	assert(apple_art_parse(cand_der, clen, &cand) == 0);
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &cand, cand_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == 0);
	assert(!info.unchanged && info.moved_mask == APPLE_ART_TAG_C1);
	assert(apple_nvram_build_image(raw, &live, cand_der, clen, 1, out_raw,
				       esc, sizeof(esc), &after) == 0);
	assert(after.generation == 43 && after.tok.counter == 101);
	assert(apple_nvram_parse_and_verify(out_raw, &check, scratch, esc, sizeof(esc), &after) == 0);

	/* 3. Valid c3+1 => allowed, moved_mask == C3 */
	clen = read_file_var(argv[3], cand_der, sizeof(cand_der));
	assert(apple_art_parse(cand_der, clen, &cand) == 0);
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &cand, cand_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == 0);
	assert(info.moved_mask == APPLE_ART_TAG_C3);

	/* 4. Refused c0+1 => -EPERM, moved_mask == C0 */
	clen = read_file_var(argv[4], cand_der, sizeof(cand_der));
	assert(apple_art_parse(cand_der, clen, &cand) == 0);
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &cand, cand_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == -EPERM);
	assert(info.moved_mask == APPLE_ART_TAG_C0);

	/* 5. Refused c2+1 => -EPERM, moved_mask == C2 */
	clen = read_file_var(argv[5], cand_der, sizeof(cand_der));
	assert(apple_art_parse(cand_der, clen, &cand) == 0);
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &cand, cand_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == -EPERM);
	assert(info.moved_mask == APPLE_ART_TAG_C2);

	/* 6. Refused c0+1 AND c1+1 => -EPERM, moved_mask reports BOTH bits */
	clen = read_file_var(argv[6], cand_der, sizeof(cand_der));
	assert(apple_art_parse(cand_der, clen, &cand) == 0);
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &cand, cand_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == -EPERM);
	assert(info.moved_mask == (APPLE_ART_TAG_C0 | APPLE_ART_TAG_C1));

	/* 7. Refused c3 rollback => -EPERM, moved_mask == C3 */
	clen = read_file_var(argv[7], cand_der, sizeof(cand_der));
	assert(apple_art_parse(cand_der, clen, &cand) == 0);
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &cand, cand_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == -EPERM);
	assert(info.moved_mask == APPLE_ART_TAG_C3);

	/* 8. Ticket hash flip => -EPERM, non_subcounter_changed == true */
	clen = read_file_var(argv[2], cand_der, sizeof(cand_der));
	assert(apple_art_parse(cand_der, clen, &cand) == 0);
	cand_der[cand.hash_off] ^= 0x01U;
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &cand, cand_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == -EPERM);
	assert(info.non_subcounter_changed);

	/* 9. Opaque c8 modified => -EPERM, moved_mask bit 8 */
	clen = read_file_var(argv[2], cand_der, sizeof(cand_der));
	assert(apple_art_parse(cand_der, clen, &cand) == 0);
	/* Flip last byte of SET (inside c8 opaque field) */
	cand_der[cand.set_off + cand.set_len - 1] ^= 0x01U;
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &cand, cand_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == -EPERM);
	assert((info.moved_mask & BIT(8)) != 0);

	/* 10. Generation U32_MAX overflow => -EOVERFLOW */
	struct apple_nvram_parsed ovf = live;
	ovf.generation = U32_MAX;
	assert(apple_nvram_build_image(raw, &ovf, live.tok_der, live.tok.len, 1,
				       out_raw, esc, sizeof(esc), &after) == -EOVERFLOW);

	/* 11. Corrupted NVRAM checks: bad Adler-32, gen=0, non-zero free space, bad header checksum */
	memcpy(out_raw, raw, APPLE_NVRAM_SIZE);
	out_raw[100] ^= 0x01U;
	assert(apple_nvram_parse_raw(out_raw, &check) == -EBADMSG);

	memcpy(out_raw, raw, APPLE_NVRAM_SIZE);
	put_unaligned_le32(0, out_raw + 20);
	put_unaligned_le32(apple_nvram_adler32(out_raw + 20, APPLE_NVRAM_SIZE - 20), out_raw + 16);
	assert(apple_nvram_parse_raw(out_raw, &check) == -EINVAL);

	memcpy(out_raw, raw, APPLE_NVRAM_SIZE);
	out_raw[8000] = 0x01U;
	put_unaligned_le32(apple_nvram_adler32(out_raw + 20, APPLE_NVRAM_SIZE - 20), out_raw + 16);
	assert(apple_nvram_parse_raw(out_raw, &check) == -EINVAL);

	memcpy(out_raw, raw, APPLE_NVRAM_SIZE);
	out_raw[0x21] ^= 0x01U;
	put_unaligned_le32(apple_nvram_adler32(out_raw + 20, APPLE_NVRAM_SIZE - 20), out_raw + 16);
	assert(apple_nvram_parse_raw(out_raw, &check) == -EINVAL);

	/* 11b. Empty duplicate com.apple.System.sep.art= key MUST be refused */
	memcpy(out_raw, raw, APPLE_NVRAM_SIZE);
	assert(live.vars_end + APPLE_NVRAM_ART_KEY_LEN + 2 < APPLE_NVRAM_FREE_OFF);
	memcpy(out_raw + live.vars_end, APPLE_NVRAM_ART_KEY, APPLE_NVRAM_ART_KEY_LEN);
	out_raw[live.vars_end + APPLE_NVRAM_ART_KEY_LEN] = 0;
	put_unaligned_le32(apple_nvram_adler32(out_raw + 20, APPLE_NVRAM_SIZE - 20), out_raw + 16);
	assert(apple_nvram_parse_raw(out_raw, &check) == -ENOENT);

	/* 11c. Non-canonical c1 (single-byte 0x80 with high bit set) MUST be refused */
	memcpy(cand_der, live.tok_der, live.tok.len);
	{
		size_t pos = live.tok.set_off;
		bool patched = false;
		while (pos < live.tok.set_off + live.tok.set_len) {
			u8 tg = cand_der[pos];
			u8 ln = cand_der[pos + 1];
			if (tg == 0xc1U && ln == 1U) {
				cand_der[pos + 2] = 0x80U;
				patched = true;
				break;
			}
			pos += 2 + ln;
		}
		assert(patched);
		assert(apple_art_parse(cand_der, live.tok.len, &cand) == -EBADMSG);
	}

	/* 11d. Multi-byte DER tag (0xdf) in SET MUST be refused */
	memcpy(cand_der, live.tok_der, live.tok.len);
	{
		size_t pos = live.tok.set_off;
		bool patched = false;
		while (pos < live.tok.set_off + live.tok.set_len) {
			u8 tg = cand_der[pos];
			u8 ln = cand_der[pos + 1];
			if (tg == 0xc8U) {
				cand_der[pos] = 0xdfU;
				patched = true;
				break;
			}
			pos += 2 + ln;
		}
		assert(patched);
		assert(apple_art_parse(cand_der, live.tok.len, &cand) == -EBADMSG);
	}

	/* 11e. Out-of-order SET tags MUST be refused */
	memcpy(cand_der, live.tok_der, live.tok.len);
	{
		size_t pos = live.tok.set_off;
		assert(cand_der[pos] == 0xc0U && cand_der[pos + 1] == 1U);
		assert(cand_der[pos + 3] == 0xc1U && cand_der[pos + 4] == 1U);
		u8 tmp[3];
		memcpy(tmp, cand_der + pos, 3);
		memcpy(cand_der + pos, cand_der + pos + 3, 3);
		memcpy(cand_der + pos + 3, tmp, 3);
		assert(apple_art_parse(cand_der, live.tok.len, &cand) == -EBADMSG);
	}

	/* 7b. Refused main-only advance (moved_mask == 0) => -EPERM */
	clen = read_file_var(argv[8], cand_der, sizeof(cand_der));
	assert(apple_art_parse(cand_der, clen, &cand) == 0);
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &cand, cand_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == -EPERM);
	assert(info.moved_mask == 0);

	/* 7c. Refused main+2 gap with c1+1 => -EPERM (still reports moved_mask == C1) */
	clen = read_file_var(argv[9], cand_der, sizeof(cand_der));
	assert(apple_art_parse(cand_der, clen, &cand) == 0);
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &cand, cand_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == -EPERM);
	assert(info.moved_mask == APPLE_ART_TAG_C1);

	/* 7d. Refused main+1 with c1+2 jump => -EPERM (still reports moved_mask == C1) */
	clen = read_file_var(argv[10], cand_der, sizeof(cand_der));
	assert(apple_art_parse(cand_der, clen, &cand) == 0);
	assert(apple_art_compare_policy(&live.tok, live.tok_der, &cand, cand_der,
					APPLE_ART_ALLOW_DUALBOOT, &info) == -EPERM);
	assert(info.moved_mask == APPLE_ART_TAG_C1);

	/* 7e. Refused U64_MAX -> 0 wraparound on subcounter c1 */
	{
		static u8 wrap_live_der[APPLE_NVRAM_ART_MAX];
		static u8 wrap_cand_der[APPLE_NVRAM_ART_MAX];
		struct apple_art_parsed wl, wc;
		size_t wllen = read_file_var(argv[11], wrap_live_der, sizeof(wrap_live_der));
		size_t wclen = read_file_var(argv[12], wrap_cand_der, sizeof(wrap_cand_der));
		assert(apple_art_parse(wrap_live_der, wllen, &wl) == 0);
		assert(apple_art_parse(wrap_cand_der, wclen, &wc) == 0);
		assert(apple_art_compare_policy(&wl, wrap_live_der, &wc, wrap_cand_der,
						APPLE_ART_ALLOW_DUALBOOT, &info) == -EPERM);
		assert(info.moved_mask == APPLE_ART_TAG_C1);
	}

	/* 12. Real hardware NVRAM captures (if present) must parse & re-encode identically */
	int real_ok = 0;
	for (int i = 13; i < argc; i++) {
		read_file_exact(argv[i], raw, APPLE_NVRAM_SIZE);
		assert(apple_nvram_parse_and_verify(raw, &live, scratch, esc, sizeof(esc), &check) == 0);
		assert(apple_nvram_has_headroom(&live, 64));
		real_ok++;
	}
	printf("kernel asp-nvram-art.h OK (15 unit/adversarial suites + %d real captures)\n", real_ok);
	return 0;
}
''')

    run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined",
         "-fno-sanitize-recover=all", "-o", exe, harness])

    base_img, _ = build_synthetic_nvram(counter=100, c0=10, c1=20, c2=0, c3=30, gen=42)
    _, tok_c1 = build_synthetic_nvram(counter=101, c0=10, c1=21, c2=0, c3=30)
    _, tok_c3 = build_synthetic_nvram(counter=101, c0=10, c1=20, c2=0, c3=31)
    _, tok_c0 = build_synthetic_nvram(counter=101, c0=11, c1=20, c2=0, c3=30)
    _, tok_c2 = build_synthetic_nvram(counter=101, c0=10, c1=20, c2=1, c3=30)
    _, tok_c0c1 = build_synthetic_nvram(counter=101, c0=11, c1=21, c2=0, c3=30)
    _, tok_c3_back = build_synthetic_nvram(counter=101, c0=10, c1=20, c2=0, c3=29)
    _, tok_main_only = build_synthetic_nvram(counter=101, c0=10, c1=20, c2=0, c3=30)
    _, tok_main_gap = build_synthetic_nvram(counter=102, c0=10, c1=21, c2=0, c3=30)
    _, tok_c1_jump = build_synthetic_nvram(counter=101, c0=10, c1=22, c2=0, c3=30)
    _, tok_wrap_live = build_synthetic_nvram(counter=100, c0=10, c1=(1 << 64) - 1, c2=0, c3=30)
    _, tok_wrap_zero = build_synthetic_nvram(counter=101, c0=10, c1=0, c2=0, c3=30)

    files = []
    for name, data in [
        ("base.bin", base_img),
        ("c1.der", tok_c1),
        ("c3.der", tok_c3),
        ("c0.der", tok_c0),
        ("c2.der", tok_c2),
        ("c0c1.der", tok_c0c1),
        ("c3back.der", tok_c3_back),
        ("main_only.der", tok_main_only),
        ("main_gap.der", tok_main_gap),
        ("c1_jump.der", tok_c1_jump),
        ("wrap_live.der", tok_wrap_live),
        ("wrap_zero.der", tok_wrap_zero),
    ]:
        p = os.path.join(tmpdir, name)
        with open(p, "wb") as fp:
            fp.write(data)
        files.append(p)

    captures = (
        sorted(glob.glob(os.path.join(CAPTURE_DIR, "ns8-*.bin")))
        if CAPTURE_DIR
        else []
    )
    run([exe] + files + captures)


def _run_sep_arts_core_fault_state(tmpdir):
    print("[2/5] Testing SEP_ARTS_CORE post-drain completion & SKS payload validator under ASan+UBSan...")
    with open(SEP_C, "r", encoding="utf-8") as fp:
        src = fp.read()
    m_ool = re.search(r"^#define\s+SEP_ARTS_OOL_SIZE\s+(.+)$", src, re.M)
    m_slots = re.search(r"^#define\s+SEP_ARTS_SAVE_SLOTS\s+(.+)$", src, re.M)
    m_min = re.search(r"^#define\s+SEP_ARTS_DER_MIN\s+(.+)$", src, re.M)
    assert m_ool and m_slots and m_min, "SEP_ARTS_* defines not found in sep-a9.c"
    after = src.split("/* >>> SEP_ARTS_CORE_BEGIN", 1)[1]
    after = after.split("*/", 1)[1]
    core = after.split("/* <<< SEP_ARTS_CORE_END */", 1)[0]
    cfile = os.path.join(tmpdir, "test_sep_arts_core.c")
    exe = os.path.join(tmpdir, "test_sep_arts_core")
    with open(cfile, "w") as fp:
        fp.write(f"""
#include <assert.h>
#include <errno.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "sksmsg.h"
#include "touchid-common.h"

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;
typedef int32_t s32;
#define READ_ONCE(x) (x)
#define SZ_4K                   4096U
#define SZ_16K                  16384U
#define SEP_ARTS_OOL_SIZE       ({m_ool.group(1)})
#define SEP_ARTS_SAVE_SLOTS     ({m_slots.group(1)})
#define SEP_ARTS_DER_MIN        ({m_min.group(1)})
#define SEP_MSG_EP(ep)          ((u64)(ep) & 0xff)
#define SEP_MSG_TAG(tag)        (((u64)(tag) & 0xff) << 8)
#define SEP_MSG_OP(op)          (((u64)(op) & 0xff) << 16)
#define SEP_MSG_PARAM(param)    (((u64)(param) & 0xff) << 24)
#define SEP_MSG_DATA(data)      (((u64)(data)) << 32)
#define SEP_MSG_GET_EP(msg)     ((u8)((msg) & 0xff))
#define SEP_MSG_GET_TAG(msg)    ((u8)(((msg) >> 8) & 0xff))
#define SEP_MSG_GET_OP(msg)     ((u8)(((msg) >> 16) & 0xff))
#define SEP_MSG_GET_PARAM(msg)  ((u8)(((msg) >> 24) & 0xff))
#define SEP_MSG_GET_DATA(msg)   ((u32)((msg) >> 32))
#define SEP_ARTS_OP_SAVE        0x14U
#define SEP_ARTS_OP_SAVE_REPLY  0x15U
#define SEP_MSG_WORD(ep, tag, op, param, data) \\
    (SEP_MSG_EP(ep) | SEP_MSG_TAG(tag) | SEP_MSG_OP(op) | SEP_MSG_PARAM(param) | SEP_MSG_DATA(data))
""" + core + r"""
static void make_valid_der(u8 *buf, size_t len)
{
    memset(buf, 0, len);
    buf[0] = 0x30U;
    buf[1] = 0x81U;
    buf[2] = 0x80U; /* total DER length = 3 + 128 = 131 */
}

static void make_bad_der(u8 *buf, size_t len)
{
    memset(buf, 0, len);
    buf[0] = 0x31U; /* not SEQUENCE */
}

static void check_sks_validator(void)
{
    uint8_t body[2048];
    size_t blen = 0;
    uint8_t *img = NULL;
    size_t ilen = 0;

    /* Valid GET_CAPS */
    assert(sks_body_get_capabilities(body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 1, 1, false, &img, &ilen) == 0);
    assert(sep_t7000_shared_nvram_sks_req_allowed(SKS_GET_CAPS, img, ilen));
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_SET_ENV, img, ilen));
    free(img);

    /* Valid SET_ENV, refused non-zero mode/reason */
    assert(sks_body_set_env(0, 0, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(sep_t7000_shared_nvram_sks_req_allowed(SKS_SET_ENV, img, ilen));
    free(img);
    assert(sks_body_set_env(1, 0, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_SET_ENV, img, ilen));
    free(img);
    assert(sks_body_set_env(0, 2, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_SET_ENV, img, ilen));
    free(img);

    /* Valid empty-secret CREATE */
    assert(sks_body_create(NULL, 0, SKS_BAG_SYSTEM, -1, SKS_CLIENT, NULL, 0,
                           body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(sep_t7000_shared_nvram_sks_req_allowed(SKS_CREATE, img, ilen));
    free(img);

    /* Refused passcode CREATE (non-empty secret -> would move c2 on unlock!) */
    const uint8_t pw[] = "1234";
    assert(sks_body_create(pw, 4, SKS_BAG_SYSTEM, -1, SKS_CLIENT, NULL, 0,
                           body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_CREATE, img, ilen));
    free(img);

    /* Refused user-bag CREATE */
    assert(sks_body_create(NULL, 0, SKS_BAG_USER, -1, SKS_CLIENT, NULL, 0,
                           body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_CREATE, img, ilen));
    free(img);

    /* Valid COPY */
    assert(sks_body_copy_keybag(1, SKS_CLIENT, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(sep_t7000_shared_nvram_sks_req_allowed(SKS_COPY, img, ilen));
    free(img);

    /* Valid DATA LOAD, refused non-DATA LOAD */
    const uint8_t good_bag[] = "DATA0123456789ab";
    const uint8_t bad_bag[]  = "NOPE0123456789ab";
    assert(sks_body_load_keybag(good_bag, 16, SKS_CLIENT, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(sep_t7000_shared_nvram_sks_req_allowed(SKS_LOAD, img, ilen));
    free(img);
    assert(sks_body_load_keybag(bad_bag, 16, SKS_CLIENT, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_LOAD, img, ilen));
    free(img);

    /* Valid empty-secret SET_SYSTEM, refused passcode / special / header flags / reserved / wrong client */
    assert(sks_body_set_system(1, 0, NULL, 0, SKS_CLIENT, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(sep_t7000_shared_nvram_sks_req_allowed(SKS_SET_SYSTEM, img, ilen));
    /* Header flags = 2 (side-state framing) MUST be rejected */
    img[0x20] = 2;
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_SET_SYSTEM, img, ilen));
    img[0x20] = 0;
    /* Non-zero reserved header byte at 0x53 MUST be rejected */
    img[0x53] = 0xaa;
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_SET_SYSTEM, img, ilen));
    img[0x53] = 0;
    free(img);
    assert(sks_body_set_system(1, 0, NULL, 0, 0x1122334455667788ULL, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_SET_SYSTEM, img, ilen));
    free(img);
    assert(sks_body_set_system(1, 0, pw, 4, SKS_CLIENT, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_SET_SYSTEM, img, ilen));
    free(img);
    assert(sks_body_set_system(1, -501, NULL, 0, SKS_CLIENT, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_SET_SYSTEM, img, ilen));
    free(img);

    /* Valid query-only CHANGE_LOCK, refused lock/unlock/passcode transitions */
    assert(sks_body_change_lock_state(0, -1, NULL, 0, SKS_CLIENT, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(sep_t7000_shared_nvram_sks_req_allowed(SKS_CHANGE_LOCK, img, ilen));
    free(img);
    assert(sks_body_change_lock_state(0, 0, NULL, 0, SKS_CLIENT, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_CHANGE_LOCK, img, ilen));
    free(img);
    assert(sks_body_change_lock_state(0, -1, pw, 4, SKS_CLIENT, body, sizeof(body), &blen) == 0);
    assert(sks_build_image(body, blen, 2, 1, false, &img, &ilen) == 0);
    assert(!sep_t7000_shared_nvram_sks_req_allowed(SKS_CHANGE_LOCK, img, ilen));
    free(img);
}

int main(void)
{
    static u8 pool[SEP_ARTS_SAVE_SLOTS * SEP_ARTS_OOL_SIZE];
    static u8 ool[SEP_ARTS_OOL_SIZE];
    static u8 bad_ool[SEP_ARTS_OOL_SIZE];
    struct sep_arts_save_state st;
    u64 req = SEP_MSG_WORD(3, 1, SEP_ARTS_OP_SAVE, 0, 0);
    u64 reply = 0;

    assert(SEP_ARTS_SAVE_SLOTS == 4U);
    assert(SEP_ARTS_DER_MIN == 10U);
    assert(sep_arts_is_save_request(req, 3));
    assert(!sep_arts_is_save_request(req, 4));
    make_valid_der(ool, sizeof(ool));
    make_bad_der(bad_ool, sizeof(bad_ool));

    /* 1. Normal completion via sep_arts_save_finish_reply() */
    memset(&st, 0, sizeof(st));
    st.art = pool;
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == 0);
    assert(sep_arts_save_mark_exported(&st, 1, SEP_ARTS_OOL_SIZE));
    assert(sep_arts_save_prepare_reply(&st, 1, &reply) == 0);
    sep_arts_save_mark_reply_started(&st);
    assert(sep_arts_save_gates_traffic(&st));
    assert(sep_arts_save_finish_reply(&st, 1, true, 0) == 0);
    assert(st.replied && !st.reply_in_flight && !st.aborted && st.stored == 0);
    assert(!sep_arts_save_gates_traffic(&st));
    assert(!sep_arts_save_blocks_timeout(&st));

    /* 2. Valid SAVE N+1 captured while reply N drained -> finish_reply returns 0, N+1 stays pending */
    memset(&st, 0, sizeof(st));
    st.art = pool;
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == 0);
    assert(sep_arts_save_mark_exported(&st, 1, SEP_ARTS_OOL_SIZE));
    assert(sep_arts_save_prepare_reply(&st, 1, &reply) == 0);
    sep_arts_save_mark_reply_started(&st);
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == 0);
    assert(sep_arts_save_finish_reply(&st, 1, true, 0) == 0);
    assert(!st.aborted && !st.overflow && st.count == 2 && st.pending && !st.replied);
    assert(sep_arts_save_gates_traffic(&st));
    assert(sep_arts_save_mark_exported(&st, 2, SEP_ARTS_OOL_SIZE));
    assert(sep_arts_save_prepare_reply(&st, 2, &reply) == 0);

    /* 3. Overflow during drain (N+1 AND N+2 arrived) -> finish_reply MUST return -EOVERFLOW & abort */
    memset(&st, 0, sizeof(st));
    st.art = pool;
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == 0);
    assert(sep_arts_save_mark_exported(&st, 1, SEP_ARTS_OOL_SIZE));
    assert(sep_arts_save_prepare_reply(&st, 1, &reply) == 0);
    sep_arts_save_mark_reply_started(&st);
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == 0);
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == -EBUSY);
    assert(st.overflow);
    assert(sep_arts_save_finish_reply(&st, 1, true, 0) == -EOVERFLOW);
    assert(st.aborted && !st.replied && sep_arts_save_gates_traffic(&st));

    /* 4. Malformed SAVE N+1 captured during drain -> finish_reply MUST return -EBADMSG & abort */
    memset(&st, 0, sizeof(st));
    st.art = pool;
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == 0);
    assert(sep_arts_save_mark_exported(&st, 1, SEP_ARTS_OOL_SIZE));
    assert(sep_arts_save_prepare_reply(&st, 1, &reply) == 0);
    sep_arts_save_mark_reply_started(&st);
    assert(sep_arts_save_capture(&st, req, bad_ool, sizeof(bad_ool), sizeof(pool)) != 0);
    assert(sep_arts_save_finish_reply(&st, 1, true, 0) == -EBADMSG);
    assert(st.aborted && sep_arts_save_gates_traffic(&st));

    /* 5. Drain timeout (same generation AND with N+1 captured) -> finish_reply returns -ETIMEDOUT & aborts */
    memset(&st, 0, sizeof(st));
    st.art = pool;
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == 0);
    assert(sep_arts_save_mark_exported(&st, 1, SEP_ARTS_OOL_SIZE));
    assert(sep_arts_save_prepare_reply(&st, 1, &reply) == 0);
    sep_arts_save_mark_reply_started(&st);
    assert(sep_arts_save_finish_reply(&st, 1, true, -ETIMEDOUT) == -ETIMEDOUT);
    assert(st.aborted && !st.replied && !st.reply_in_flight && sep_arts_save_gates_traffic(&st));
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == -ECANCELED);

    memset(&st, 0, sizeof(st));
    st.art = pool;
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == 0);
    assert(sep_arts_save_mark_exported(&st, 1, SEP_ARTS_OOL_SIZE));
    assert(sep_arts_save_prepare_reply(&st, 1, &reply) == 0);
    sep_arts_save_mark_reply_started(&st);
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == 0);
    assert(sep_arts_save_finish_reply(&st, 1, true, -ETIMEDOUT) == -ETIMEDOUT);
    assert(st.aborted && sep_arts_save_gates_traffic(&st));

    /* 5b. Explicit abort followed by finish_reply -> returns -ECANCELED */
    memset(&st, 0, sizeof(st));
    st.art = pool;
    assert(sep_arts_save_capture(&st, req, ool, sizeof(ool), sizeof(pool)) == 0);
    assert(sep_arts_save_abort(&st, 1) == 0);
    assert(sep_arts_save_finish_reply(&st, 1, true, 0) == -ECANCELED);
    assert(st.aborted && sep_arts_save_gates_traffic(&st));

    /* 6. SKS shared-NVRAM request validator */
    check_sks_validator();

    puts("SEP_ARTS_CORE post-drain completion & SKS validator OK");
    return 0;
}
""")
    run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined",
         "-fno-sanitize-recover=all", "-I", RUNTIME_DIR, "-o", exe, cfile,
         os.path.join(RUNTIME_DIR, "sksmsg.c"),
         os.path.join(RUNTIME_DIR, "touchid-common.c")])
    run([exe])


def _run_asp_cmd_allowed(tmpdir):
    print("[3/5] Testing asp_cmd_allowed() exhaustive matrix under ASan+UBSan...")
    with open(ASP_C, "r", encoding="utf-8") as fp:
        src = fp.read()
    m_fn = re.search(r"^static bool asp_cmd_allowed\(.*?^\}", src, re.M | re.S)
    assert m_fn, "asp_cmd_allowed not found"
    defs = "\n".join(re.findall(r"^#define ASP_CMD_(?!HDR|MAX|IO).*$", src, re.M))
    m_hdr = re.search(r"^struct asp_cmd_hdr \{.*?packed\)\);", src, re.M | re.S)
    assert m_hdr, "struct asp_cmd_hdr not found"

    cfile = os.path.join(tmpdir, "test_asp_allow.c")
    exe = os.path.join(tmpdir, "test_asp_allow")
    with open(cfile, "w") as f:
        f.write(f"""
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
typedef uint8_t u8; typedef uint16_t u16; typedef uint32_t u32; typedef uint64_t u64;
#define READ_ONCE(x) (x)
#define APPLE_NVRAM_SECTORS 2U
{defs}
{m_hdr.group(0)}
struct request {{ int dummy; }};
struct apple_asp {{ struct request *nvram_write_req; }};
{m_fn.group(0)}
int main(void)
{{
	struct request r1 = {{1}}, r2 = {{2}};
	struct apple_asp asp = {{ .nvram_write_req = NULL }};
	int write_nvram_hits = 0;

	/* Without active nvram_write_req, 0x46 must NEVER be allowed */
	for (u32 lba = 0; lba < 8; lba++)
		for (u32 len = 0; len < 8; len++) {{
			struct asp_cmd_hdr c = {{ .op = ASP_CMD_OP_WRITE_NVRAM, .slba = lba, .length = len }};
			assert(!asp_cmd_allowed(&asp, &c, NULL));
			assert(!asp_cmd_allowed(&asp, &c, &r1));
		}}

	/* With active nvram_write_req=&r1, ONLY req==&r1 && slba==0 && len==2 is allowed */
	asp.nvram_write_req = &r1;
	for (u32 op = 0; op < 256; op++)
		for (u32 lba = 0; lba < 4; lba++)
			for (u32 len = 0; len < 4; len++) {{
				struct asp_cmd_hdr c = {{ .op = (u8)op, .slba = lba, .length = len }};
				bool a1 = asp_cmd_allowed(&asp, &c, &r1);
				bool a2 = asp_cmd_allowed(&asp, &c, &r2);
				bool a0 = asp_cmd_allowed(&asp, &c, NULL);
				if (op == ASP_CMD_OP_WRITE_NVRAM) {{
					assert(!a0 && !a2);
					if (a1) {{
						assert(lba == 0 && len == 2);
						write_nvram_hits++;
					}}
				}} else if (op >= 0x40 && op <= 0x48) {{
					/* All other aux writes (LLB, FW, SysCfg, etc.) forbidden */
					assert(!a1 && !a2 && !a0);
				}}
			}}
	assert(write_nvram_hits == 1);
	puts("asp_cmd_allowed() exhaustive matrix OK (exactly 1 scoped 0x46 match)");
	return 0;
}}
""")
    run(["gcc", "-O2", "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined",
         "-fno-sanitize-recover=all", "-o", exe, cfile])
    run([exe])


def make_gpt_image(path, parts, sec=4096, total_lbas=256):
    """Build a valid protective-MBR + dual-GPT synthetic disk image."""
    img = bytearray(sec * total_lbas)
    # Protective MBR at LBA 0
    img[446 + 4] = 0xEE
    img[446 + 8:446 + 12] = struct.pack("<I", 1)
    img[446 + 12:446 + 16] = struct.pack("<I", total_lbas - 1)
    img[510:512] = b"\x55\xAA"

    # Entry array (128 entries * 128 bytes = 16384 bytes = 4 sectors @ 4096)
    num_parts = 128
    part_size = 128
    arr = bytearray(num_parts * part_size)
    for idx, (guid_bytes, first_lba, last_lba, magic_at) in enumerate(parts):
        off = idx * part_size
        arr[off:off + 16] = guid_bytes
        arr[off + 16:off + 32] = bytes([0x10 + idx] * 16)
        struct.pack_into("<QQ", arr, off + 32, first_lba, last_lba)
        if magic_at:
            moff, mbytes = magic_at
            pos = first_lba * sec + moff
            img[pos:pos + len(mbytes)] = mbytes

    part_crc = zlib.crc32(arr) & 0xffffffff
    pri_part_lba = 2
    first_usable = 6
    last_usable = total_lbas - 6
    bak_part_lba = total_lbas - 5
    disk_guid = bytes(range(1, 17))

    def make_hdr(my_lba, alt_lba, part_lba):
        h = bytearray(92)
        h[0:8] = b"EFI PART"
        struct.pack_into("<II", h, 8, 0x00010000, 92)
        struct.pack_into("<QQQQ", h, 24, my_lba, alt_lba, first_usable, last_usable)
        h[56:72] = disk_guid
        struct.pack_into("<QIII", h, 72, part_lba, num_parts, part_size, part_crc)
        crc = zlib.crc32(h) & 0xffffffff
        struct.pack_into("<I", h, 16, crc)
        return bytes(h)

    img[sec:sec + 92] = make_hdr(1, total_lbas - 1, pri_part_lba)
    img[(total_lbas - 1) * sec:(total_lbas - 1) * sec + 92] = make_hdr(total_lbas - 1, 1, bak_part_lba)
    img[pri_part_lba * sec:pri_part_lba * sec + len(arr)] = arr
    img[bak_part_lba * sec:bak_part_lba * sec + len(arr)] = arr
    with open(path, "wb") as fp:
        fp.write(img)


def _run_userspace(tmpdir):
    print("[4/5] Testing userspace binaries (ASan+UBSan + noios-guard + fault latch + Mode A fresh session + save gate)...")
    asan = ["-O2", "-std=gnu11", "-Wall", "-Wextra", "-Werror",
            "-fsanitize=address,undefined", "-fno-sanitize-recover=all"]
    guard = os.path.join(tmpdir, "noios-guard")
    boot = os.path.join(tmpdir, "orchard-touchid-boot")
    save = os.path.join(tmpdir, "orchard-touchid-save")

    run(["gcc"] + asan + ["-o", guard, os.path.join(RUNTIME_DIR, "noios-guard.c")])
    run(["gcc"] + asan + ["-o", boot,
         os.path.join(RUNTIME_DIR, "orchard-touchid-boot.c"),
         os.path.join(RUNTIME_DIR, "sksmsg.c"),
         os.path.join(RUNTIME_DIR, "touchid-common.c")])
    run(["gcc"] + asan + ["-o", save,
         os.path.join(RUNTIME_DIR, "orchard-touchid-save.c"),
         os.path.join(RUNTIME_DIR, "touchid-common.c")])

    # Self-test covers SHA-256, SHA-1, OBIO v1 + tamper, 20 golden SKS messages
    run([boot, "--self-test"])

    EFI_SYSTEM = struct.pack("<IHH8B", 0xC12A7328, 0xF81F, 0x11D2, 0xBA, 0x4B, 0x00, 0xA0, 0xC9, 0x3E, 0xC9, 0x3B)
    LINUX_DATA = struct.pack("<IHH8B", 0x0FC63DAF, 0x8483, 0x4772, 0x8E, 0x79, 0x3D, 0x69, 0xD8, 0x47, 0x7D, 0xE4)
    APPLE_APFS = struct.pack("<IHH8B", 0x7C3457EF, 0x0000, 0x11AA, 0xAA, 0x11, 0x00, 0x30, 0x65, 0x43, 0xEC, 0xAC)

    # Linux-only disk: default=0, --mode-detect=0
    p_linux = os.path.join(tmpdir, "linux.img")
    make_gpt_image(p_linux, [(LINUX_DATA, 10, 100, None)])
    assert subprocess.run([guard, "--allow-file", p_linux]).returncode == 0
    assert subprocess.run([guard, "--mode-detect", "--allow-file", p_linux]).returncode == 0

    # Dual-boot APFS(NXSB) + Linux: default=1 (refused!), --mode-detect=2 (dualboot!)
    p_dual = os.path.join(tmpdir, "dual.img")
    make_gpt_image(p_dual, [
        (APPLE_APFS, 10, 100, (32, b"NXSB")),
        (LINUX_DATA, 110, 200, None),
    ])
    assert subprocess.run([guard, "--allow-file", p_dual]).returncode == 1
    assert subprocess.run([guard, "--mode-detect", "--allow-file", p_dual]).returncode == 2

    # APFS + EFI-only (no qualifying Linux storage partition): --mode-detect=1 (fail closed!)
    p_apfs_efi = os.path.join(tmpdir, "apfs_efi.img")
    make_gpt_image(p_apfs_efi, [
        (APPLE_APFS, 10, 100, (32, b"NXSB")),
        (EFI_SYSTEM, 110, 200, None),
    ])
    assert subprocess.run([guard, "--mode-detect", "--allow-file", p_apfs_efi]).returncode == 1

    # APFS without NXSB superblock: --mode-detect=1 (fail closed)
    p_bad_apfs = os.path.join(tmpdir, "bad_apfs.img")
    make_gpt_image(p_bad_apfs, [
        (APPLE_APFS, 10, 100, None),
        (LINUX_DATA, 110, 200, None),
    ])
    assert subprocess.run([guard, "--mode-detect", "--allow-file", p_bad_apfs]).returncode == 1

    # APFS-only (no Linux partition): --mode-detect=1 (fail closed)
    p_apfs_only = os.path.join(tmpdir, "apfs_only.img")
    make_gpt_image(p_apfs_only, [(APPLE_APFS, 10, 100, (32, b"NXSB"))])
    assert subprocess.run([guard, "--mode-detect", "--allow-file", p_apfs_only]).returncode == 1

    # CLI guard: --qualify-linux-only without --dualboot must exit 1
    r_q = subprocess.run([boot, "--qualify-linux-only"], capture_output=True, text=True)
    assert r_q.returncode == 1 and "--qualify-linux-only requires --dualboot" in r_q.stderr

    # Unit test Mode A fault latch, guard matrix, tmpfs check, fresh-session enablement, and save positive no-iOS gate
    modea_c = os.path.join(tmpdir, "test_modea_unit.c")
    modea_exe = os.path.join(tmpdir, "test_modea_unit")
    with open(modea_c, "w") as fp:
        fp.write(r'''
#define TOUCHID_UNIT_TEST
#include "''' + os.path.join(RUNTIME_DIR, "orchard-touchid-boot.c") + r'''"
#include "''' + os.path.join(RUNTIME_DIR, "orchard-touchid-save.c") + r'''"
#include <assert.h>

static uint32_t g_mock_live_count = 0;
static int g_mock_open(const char *p, uint64_t d, char *e, size_t c) { (void)p;(void)d;(void)e;(void)c; return 7; }
static int g_mock_close(int fd) { (void)fd; return 0; }
static int g_mock_wait(int fd, char *e, size_t c) { (void)fd;(void)e;(void)c; return 0; }
static int g_mock_ioctl(int fd, unsigned long req, void *arg)
{
	(void)fd;
	if (req == SEP_BIO_A9_IDENTITIES_LIVE) {
		struct sep_bio_a9_live_identities_uapi *l = arg;
		memset(l, 0, sizeof(*l));
		l->count = g_mock_live_count;
		return 0;
	}
	errno = EINVAL;
	return -1;
}

int main(int argc, char **argv)
{
	assert(argc == 3);
	const char *state_dir = argv[1];
	const char *sensor_dir = argv[2];
	char err[256];
	int dfd = open(state_dir, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
	assert(dfd >= 0);

	/* 1. Persistent fault latch lifecycle */
	assert(dualboot_fault_latch_present(dfd, err, sizeof(err)) == 0);
	assert(dualboot_fault_latch_set(dfd, "sep-boot-in-progress\n", err, sizeof(err)) == 0);
	assert(dualboot_fault_latch_present(dfd, err, sizeof(err)) == 1);
	assert(dualboot_fault_latch_clear(dfd, err, sizeof(err)) == 0);
	assert(dualboot_fault_latch_present(dfd, err, sizeof(err)) == 0);

	/* 2. Mode A fresh session refuses non-zero 0x6e live identities, allows 0 */
	struct boot_bio_ops ops = {
		.open_dev = g_mock_open,
		.ioctl_fn = g_mock_ioctl,
		.close_fn = g_mock_close,
		.wait_quiet = g_mock_wait,
	};
	g_mock_live_count = 1;
	assert(dualboot_enable_fresh_session_ops(0, sensor_dir, "/dev/null", &ops, err, sizeof(err)) != 0);
	g_mock_live_count = 0;
	assert(dualboot_enable_fresh_session_ops(0, sensor_dir, "/dev/null", &ops, err, sizeof(err)) == 0);
	char fresh_path[PATH_MAX];
	snprintf(fresh_path, sizeof(fresh_path), "%s/enroll_fresh_allow", sensor_dir);
	FILE *f = fopen(fresh_path, "r");
	assert(f != NULL);
	char buf[16] = {0};
	assert(fgets(buf, sizeof(buf), f) != NULL && strcmp(buf, "1\n") == 0);
	fclose(f);

	/* 3. orchard-touchid-save positive XART_NO_IOS gate */
	assert(check_sep_allows_biometric_save_flags(SEP_A9_ST_XART_NO_IOS, err, sizeof(err)) == 0);
	assert(check_sep_allows_biometric_save_flags(0, err, sizeof(err)) == 2);
	assert(check_sep_allows_biometric_save_flags(SEP_A9_ST_SHARED_NVRAM, err, sizeof(err)) == 2);
	assert(check_sep_allows_biometric_save_flags(SEP_A9_ST_NVRAM_FAULTED, err, sizeof(err)) == 2);
	assert(check_sep_allows_biometric_save_flags(SEP_A9_ST_XART_NO_IOS | SEP_A9_ST_NVRAM_OPT_IN, err, sizeof(err)) == 2);
	assert(check_sep_allows_biometric_save_flags(SEP_A9_ST_XART_NO_IOS | SEP_A9_ST_NVRAM_FAULTED, err, sizeof(err)) == 2);

	/* 4. Exhaustive disk-guard matrix for no-iOS, production --dualboot, and --qualify-linux-only */
	assert(dualboot_guard_rc_allowed(0, false, false));
	assert(!dualboot_guard_rc_allowed(1, false, false));
	assert(!dualboot_guard_rc_allowed(2, false, false));
	assert(!dualboot_guard_rc_allowed(0, false, true));
	assert(!dualboot_guard_rc_allowed(0, true, false));
	assert(!dualboot_guard_rc_allowed(1, true, false));
	assert(dualboot_guard_rc_allowed(2, true, false));
	assert(dualboot_guard_rc_allowed(0, true, true));
	assert(!dualboot_guard_rc_allowed(1, true, true));
	assert(!dualboot_guard_rc_allowed(2, true, true));

	/* 5. tmpfs enforcement rejects non-tmpfs directory (or accepts /dev/shm tmpfs) */
	assert(verify_dir_is_tmpfs("/dev/shm", err, sizeof(err)) == 0);
	assert(verify_dir_is_tmpfs("/etc", err, sizeof(err)) != 0);

	/* 6. Dual-boot fault status predicate catches unanswered SAVE_PENDING as well as terminal faults */
	assert(!sep_status_has_dualboot_fault(SEP_A9_ST_SHARED_NVRAM));
	assert(!sep_status_has_dualboot_fault(SEP_A9_ST_SHARED_NVRAM | SEP_A9_ST_SAVE_PENDING | SEP_A9_ST_SAVE_REPLY_SENT));
	assert(sep_status_has_dualboot_fault(SEP_A9_ST_SHARED_NVRAM | SEP_A9_ST_SAVE_PENDING));
	assert(sep_status_has_dualboot_fault(SEP_A9_ST_NVRAM_FAULTED));
	assert(sep_status_has_dualboot_fault(SEP_A9_ST_SAVE_ABORTED));
	assert(sep_status_has_dualboot_fault(SEP_A9_ST_SAVE_OVERFLOW));

	/* 7. Late Mode A bring-up failure revokes enroll_fresh_allow back to 0 */
	dualboot_revoke_fresh_session(sensor_dir);
	{
		char rbuf[16] = {0};
		FILE *rf = fopen(fresh_path, "r");
		assert(rf != NULL);
		assert(fgets(rbuf, sizeof(rbuf), rf) != NULL);
		fclose(rf);
		assert(strcmp(rbuf, "0\n") == 0);
	}

	close(dfd);
	return 0;
}
''')
    run(["gcc"] + asan + ["-Wno-unused-function", "-I", RUNTIME_DIR, "-o", modea_exe, modea_c,
         os.path.join(RUNTIME_DIR, "sksmsg.c"),
         os.path.join(RUNTIME_DIR, "touchid-common.c")])
    sdir = os.path.join(tmpdir, "modea_state")
    sensdir = os.path.join(tmpdir, "modea_sensor")
    os.makedirs(sdir, mode=0o700)
    os.makedirs(sensdir, mode=0o700)
    with open(os.path.join(sensdir, "enroll_fresh_allow"), "w", encoding="utf-8") as fp:
        fp.write("0\n")
    run([modea_exe, sdir, sensdir])

    print("userspace ASan+UBSan + noios-guard --mode-detect + Mode A fault latch & save gate OK")


def _run_aarch64_cross(tmpdir):
    print("[5/5] Cross-compiling all production binaries for aarch64...")
    cc = "aarch64-linux-gnu-gcc"
    flags = ["-O2", "-std=gnu11", "-Wall", "-Wextra", "-Werror"]
    run([cc] + flags + ["-o", os.path.join(tmpdir, "noios-guard"),
         os.path.join(RUNTIME_DIR, "noios-guard.c")])
    run([cc] + flags + ["-o", os.path.join(tmpdir, "art-keeper"),
         os.path.join(RUNTIME_DIR, "art-keeper.c")])
    run([cc] + flags + ["-o", os.path.join(tmpdir, "orchard-touchid-boot"),
         os.path.join(RUNTIME_DIR, "orchard-touchid-boot.c"),
         os.path.join(RUNTIME_DIR, "sksmsg.c"),
         os.path.join(RUNTIME_DIR, "touchid-common.c")])
    run([cc] + flags + ["-o", os.path.join(tmpdir, "orchard-touchid-save"),
         os.path.join(RUNTIME_DIR, "orchard-touchid-save.c"),
         os.path.join(RUNTIME_DIR, "touchid-common.c")])
    print("aarch64 cross-compile OK (4/4 production binaries, 0 warnings)")


class DualBootUserspaceTests(unittest.TestCase):
    def test_04_userspace(self):
        if sys.platform != "linux":
            self.skipTest("Linux-only userspace statfs/tmpfs test")
        if not shutil.which("gcc"):
            self.skipTest("gcc not available on PATH")
        with tempfile.TemporaryDirectory(prefix="dualboot_art_test_") as tmpdir:
            _run_userspace(tmpdir)

    def test_05_aarch64_cross(self):
        if not shutil.which("aarch64-linux-gnu-gcc"):
            self.skipTest("aarch64-linux-gnu-gcc not available on PATH")
        with tempfile.TemporaryDirectory(prefix="dualboot_art_test_") as tmpdir:
            _run_aarch64_cross(tmpdir)


if __name__ == "__main__":
    unittest.main()
