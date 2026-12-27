"""Offline tests for the no-iOS Touch ID runtime stack (runtime/touchid-noios)."""
import hashlib
import os
from pathlib import Path
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest
import zlib

ROOT = Path(__file__).resolve().parents[1]
RT = ROOT / "runtime" / "touchid-noios"
CC = shutil.which("gcc") or shutil.which("cc")

GUID_EFI = bytes([0x28, 0x73, 0x2a, 0xc1, 0x1f, 0xf8, 0xd2, 0x11,
                  0xba, 0x4b, 0x00, 0xa0, 0xc9, 0x3e, 0xc9, 0x3b])
GUID_XBOOTLDR = bytes([0xff, 0xc2, 0x13, 0xbc, 0xe6, 0x59, 0x62, 0x42,
                       0xa3, 0x52, 0xb2, 0x75, 0xfd, 0x6f, 0x71, 0x72])
GUID_LINUX_FS = bytes([0xaf, 0x3d, 0xc6, 0x0f, 0x83, 0x84, 0x72, 0x47,
                       0x8e, 0x79, 0x3d, 0x69, 0xd8, 0x47, 0x7d, 0xe4])
GUID_LINUX_ARM64 = bytes([0x45, 0xb0, 0x21, 0xb9, 0xf0, 0x1d, 0xc3, 0x41,
                          0xaf, 0x44, 0x4c, 0x6f, 0x28, 0x0d, 0x3f, 0xae])
GUID_LINUX_SWAP = bytes([0x6d, 0xfd, 0x57, 0x06, 0xab, 0xa4, 0xc4, 0x43,
                         0x84, 0xe5, 0x09, 0x33, 0xc8, 0x4b, 0x4f, 0x4f])
GUID_LINUX_HOME = bytes([0xe1, 0xc7, 0x3a, 0x93, 0xb4, 0x2e, 0x13, 0x4f,
                         0xb8, 0x44, 0x0e, 0x14, 0xe2, 0xae, 0xf9, 0x15])
GUID_LINUX_VAR = bytes([0x16, 0xb0, 0x21, 0x4d, 0x34, 0xb5, 0xc2, 0x45,
                        0xa9, 0xfb, 0x5c, 0x16, 0xe0, 0x91, 0xfd, 0x2d])
GUID_LINUX_LVM = bytes([0x79, 0xd3, 0xd6, 0xe6, 0x07, 0xf5, 0xc2, 0x44,
                        0xa2, 0x3c, 0x23, 0x8f, 0x2a, 0x3d, 0xf9, 0x28])
GUID_LINUX_LUKS = bytes([0xcb, 0x7c, 0x7d, 0xca, 0xed, 0x63, 0x53, 0x4c,
                         0x86, 0x1c, 0x17, 0x42, 0x53, 0x60, 0x59, 0xcc])
GUID_APFS = bytes([0xef, 0x57, 0x34, 0x7c, 0x00, 0x00, 0xaa, 0x11,
                   0xaa, 0x11, 0x00, 0x30, 0x65, 0x43, 0xec, 0xac])
GUID_HFS = bytes([0x00, 0x53, 0x46, 0x48, 0x00, 0x00, 0xaa, 0x11,
                  0xaa, 0x11, 0x00, 0x30, 0x65, 0x43, 0xec, 0xac])
GUID_UNKNOWN = bytes([0x11] * 16)

ALL_ALLOWED_GUIDS = [
    GUID_EFI,
    GUID_XBOOTLDR,
    GUID_LINUX_FS,
    GUID_LINUX_ARM64,
    GUID_LINUX_SWAP,
    GUID_LINUX_HOME,
    GUID_LINUX_VAR,
    GUID_LINUX_LVM,
    GUID_LINUX_LUKS,
]


def make_gpt_image(
    path: Path,
    parts,
    sector=4096,
    total_sectors=64,
    corrupt_backup=False,
    part_payloads=None,
    mbr_mode="protective",
    pri_ent_lba=None,
    bak_ent_lba=None,
    first_usable_override=None,
    last_usable_override=None,
):
    img = bytearray(sector * total_sectors)
    if mbr_mode == "protective":
        struct.pack_into("<B3sB3sII", img, 446, 0x00, b"\x00\x02\x00", 0xEE,
                         b"\xff\xff\xff", 1, min(total_sectors - 1, 0xFFFFFFFF))
        img[510] = 0x55
        img[511] = 0xAA
    elif mbr_mode == "protective-max":
        struct.pack_into("<B3sB3sII", img, 446, 0x00, b"\x00\x02\x00", 0xEE,
                         b"\xff\xff\xff", 1, 0xFFFFFFFF)
        img[510] = 0x55
        img[511] = 0xAA
    elif mbr_mode == "no-sig":
        struct.pack_into("<B3sB3sII", img, 446, 0x00, b"\x00\x02\x00", 0xEE,
                         b"\xff\xff\xff", 1, min(total_sectors - 1, 0xFFFFFFFF))
    elif mbr_mode == "non-protective":
        struct.pack_into("<B3sB3sII", img, 446, 0x80, b"\x00\x02\x00", 0x83,
                         b"\xff\xff\xff", 1, min(total_sectors - 1, 0xFFFFFFFF))
        img[510] = 0x55
        img[511] = 0xAA
    elif mbr_mode == "hybrid":
        struct.pack_into("<B3sB3sII", img, 446, 0x00, b"\x00\x02\x00", 0xEE,
                         b"\xff\xff\xff", 1, 10)
        struct.pack_into("<B3sB3sII", img, 446 + 16, 0x00, b"\x00\x02\x00", 0x83,
                         b"\xff\xff\xff", 11, 10)
        img[510] = 0x55
        img[511] = 0xAA

    num_entries = 128
    ent_size = 128
    entries = bytearray(num_entries * ent_size)
    for idx, (guid, first_lba, last_lba) in enumerate(parts):
        off = idx * ent_size
        entries[off:off + 16] = guid
        entries[off + 16:off + 32] = bytes([(idx + 1) & 0xff] * 16)
        struct.pack_into("<QQQ", entries, off + 32, first_lba, last_lba, 0)

    ent_crc = zlib.crc32(entries) & 0xFFFFFFFF
    ent_sectors = (len(entries) + sector - 1) // sector
    disk_guid = bytes([0x42] * 16)

    p_lba = 2 if pri_ent_lba is None else pri_ent_lba
    b_lba = (total_sectors - 1 - ent_sectors) if bak_ent_lba is None else bak_ent_lba
    f_use = (2 + ent_sectors) if first_usable_override is None else first_usable_override
    l_use = (total_sectors - 2 - ent_sectors) if last_usable_override is None else last_usable_override

    def build_hdr(cur_lba, bak_lba, ent_lba):
        hdr = bytearray(92)
        hdr[0:8] = b"EFI PART"
        struct.pack_into("<IIII", hdr, 8, 0x00010000, 92, 0, 0)
        struct.pack_into("<QQQQ", hdr, 24, cur_lba, bak_lba, f_use, l_use)
        hdr[56:72] = disk_guid
        struct.pack_into("<QIII", hdr, 72, ent_lba, num_entries, ent_size, ent_crc)
        crc = zlib.crc32(hdr) & 0xFFFFFFFF
        struct.pack_into("<I", hdr, 16, crc)
        return hdr

    img[sector:sector + 92] = build_hdr(1, total_sectors - 1, p_lba)
    img[p_lba * sector:p_lba * sector + len(entries)] = entries

    bak_hdr = build_hdr(total_sectors - 1, 1, b_lba)
    if corrupt_backup:
        bak_hdr[16] ^= 0xFF
    img[(total_sectors - 1) * sector:(total_sectors - 1) * sector + 92] = bak_hdr
    img[b_lba * sector:b_lba * sector + len(entries)] = entries

    if part_payloads:
        for lba, offset, data in part_payloads:
            pos = lba * sector + offset
            img[pos:pos + len(data)] = data

    path.write_bytes(img)


def der_len(n: int) -> bytes:
    if n < 0x80:
        return bytes([n])
    b = n.to_bytes((n.bit_length() + 7) // 8, "big")
    return bytes([0x80 | len(b)]) + b


def der_tlv(tag: int, body: bytes) -> bytes:
    return bytes([tag]) + der_len(len(body)) + body


def der_uint_bytes(v: int) -> bytes:
    if v == 0:
        return b"\x00"
    b = v.to_bytes((v.bit_length() + 7) // 8, "big")
    if b[0] & 0x80:
        b = b"\x00" + b
    return b


def der_int(v: int) -> bytes:
    return der_tlv(0x02, der_uint_bytes(v))


def make_art_der(
    main_c: int,
    c0=100,
    c1=200,
    c2=300,
    c3=400,
    im4m_hash=None,
    extra_octets=b"",
    subcounters=None,
    raw_main_bytes=None,
) -> bytes:
    if im4m_hash is None:
        im4m_hash = hashlib.sha1(b"test-im4m").digest()
    if subcounters is None:
        subcounters = [(0xc0, der_uint_bytes(c0)), (0xc1, der_uint_bytes(c1)),
                       (0xc2, der_uint_bytes(c2)), (0xc3, der_uint_bytes(c3))]
    set_body = b"".join(der_tlv(tag, val) for tag, val in subcounters)
    main_tlv = der_tlv(0x02, raw_main_bytes) if raw_main_bytes is not None else der_int(main_c)
    inner = (
        main_tlv +
        der_tlv(0x04, im4m_hash) +
        der_tlv(0x04, extra_octets) +
        der_tlv(0x04, b"") +
        der_tlv(0x31, set_body)
    )
    return der_tlv(0x30, der_int(0) + der_tlv(0x30, inner) + der_tlv(0x04, b"\xaa" * 32))


def make_art_exact_len(main_c: int, target_len: int, **kwargs) -> bytes:
    base = make_art_der(main_c, extra_octets=b"", **kwargs)
    pad = max(0, target_len - len(base))
    for _ in range(8):
        tok = make_art_der(main_c, extra_octets=b"P" * pad, **kwargs)
        diff = target_len - len(tok)
        if diff == 0:
            return tok
        pad += diff
    raise AssertionError(f"could not construct ART of exact length {target_len}")


def nvram_escape(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    while i < len(data):
        if data[i] in (0x00, 0xff):
            b = data[i]
            run = 0
            while i < len(data) and data[i] == b and run < 0x7f:
                run += 1
                i += 1
            out.append(0xff)
            out.append((0x80 if b == 0xff else 0x00) | run)
        else:
            out.append(data[i])
            i += 1
    return bytes(out)


UNIT_HARNESS_C = r'''
#define _GNU_SOURCE
#define TOUCHID_UNIT_TEST
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#include "touchid-common.h"
#include "sksmsg.h"

#include "orchard-touchid-save.c"
#include "orchard-touchid-boot.c"

/* ---------- Mocked save bio ops ---------- */
/* 0=cap0, 1=live count0, 2=live count1, 3=transient sensor_present=0 then 1, 4=sticky sensor_present=0 cap=3 */
static int g_save_mode = 0;
static int g_save_info_calls = 0;
static uint8_t g_save_blob[84];
/* Two-part catacomb (S8000 family): a global part, and each part confirmed once it is on disk. */
static int g_save_two_part = 0;
static uint8_t g_save_global[96];
static char g_save_trace[16];
static int g_save_dfd = -1;

static void save_trace(char c)
{
	size_t n = strlen(g_save_trace);
	assert(n + 1 < sizeof(g_save_trace));
	g_save_trace[n] = c;
	g_save_trace[n + 1] = '\0';
}

static int mock_save_open(const char *path, uint64_t deadline_ms, char *err, size_t err_cap)
{
	(void)path; (void)deadline_ms; (void)err; (void)err_cap;
	return 77;
}
static int mock_save_close(int fd)
{
	assert(fd == 77);
	return 0;
}
static int mock_save_ioctl(int fd, unsigned long req, void *arg, uint64_t deadline_ms)
{
	assert(fd == 77);
	(void)deadline_ms;
	if (req == SEP_BIO_GET_INFO) {
		struct sep_bio_info_uapi *info = (struct sep_bio_info_uapi *)arg;
		g_save_info_calls++;
		info->version = 1;
		if (g_save_mode == 0) {
			info->sensor_present = 1;
			info->capacity = 0U;
		} else if (g_save_mode == 3) {
			info->sensor_present = (g_save_info_calls >= 2) ? 1U : 0U;
			info->capacity = 3U;
		} else if (g_save_mode == 4) {
			info->sensor_present = 0U;
			info->capacity = 3U;
		} else {
			info->sensor_present = 1U;
			info->capacity = 3U;
		}
		return 0;
	}
	if (g_save_mode == 0 || g_save_mode == 4)
		assert(!"should stop before IDENTITIES_GET when store unready/blocked");
	if (req == SEP_BIO_A9_IDENTITIES_GET) {
		struct sep_bio_a9_identities_uapi *ids = (struct sep_bio_a9_identities_uapi *)arg;
		memset(ids, 0, sizeof(*ids));
		ids->count = (g_save_mode == 1) ? 0U : 1U;
		if (ids->count == 1U)
			memset(ids->entries, 0xA5, 16);
		return 0;
	}
	if (req == SEP_BIO_A9_CATACOMB_PREPARE) {
		assert(g_save_mode == 2 || g_save_mode == 3);
		struct sep_bio_a9_blob_uapi *b = (struct sep_bio_a9_blob_uapi *)arg;
		assert(b->length == 0U && b->data != 0ULL);
		if (b->kind == SEP_BIO_A9_GLOBAL) {
			save_trace('G');
			if (!g_save_two_part)
				return 0;
			memcpy((void *)(uintptr_t)b->data, g_save_global, sizeof(g_save_global));
			b->length = (uint32_t)sizeof(g_save_global);
			return 0;
		}
		assert(b->kind == SEP_BIO_A9_USER);
		save_trace('U');
		memcpy((void *)(uintptr_t)b->data, g_save_blob, sizeof(g_save_blob));
		b->length = (uint32_t)sizeof(g_save_blob);
		return 0;
	}
	if (req == SEP_BIO_A9_CATACOMB_CONFIRM) {
		uint32_t kind = *(const uint32_t *)arg;
		char e[128];
		/* A part is confirmed only once its file is there. */
		assert(exists_nofollow_at(g_save_dfd, kind == SEP_BIO_A9_GLOBAL ?
					  TOUCHID_BIO_GLOBAL_NAME : TOUCHID_BIOMETRICS_NAME,
					  e, sizeof(e)) == 1);
		save_trace(kind == SEP_BIO_A9_GLOBAL ? 'g' : 'u');
		if (!g_save_two_part) {
			/* T7000 has no confirm. */
			assert(kind == SEP_BIO_A9_USER);
			errno = EOPNOTSUPP;
			return -1;
		}
		return 0;
	}
	assert(!"unexpected ioctl");
	return -1;
}

static const struct save_bio_ops MOCK_SAVE_OPS = {
	.open_dev = mock_save_open,
	.ioctl_fn = mock_save_ioctl,
	.close_fn = mock_save_close,
};

/* ---------- Mocked boot bio ops ---------- */
static int g_boot_ioctl_fail = 0;
static int g_boot_ioctl_calls = 0;
static int g_boot_open_should_not_run = 0;
static size_t g_boot_expect_blob_len = 0;
/* Non-zero: a global part of this length is expected, and before the user part. */
static size_t g_boot_expect_global_len = 0;

static int mock_boot_open(const char *path, uint64_t deadline_ms, char *err, size_t err_cap)
{
	(void)path; (void)deadline_ms; (void)err; (void)err_cap;
	assert(!g_boot_open_should_not_run);
	return 88;
}
static int mock_boot_close(int fd)
{
	assert(fd == 88);
	return 0;
}
static int mock_boot_ioctl(int fd, unsigned long req, void *arg)
{
	assert(fd == 88);
	int idx = g_boot_ioctl_calls++;
	if (g_boot_ioctl_fail) {
		errno = EIO;
		return -1;
	}
	if (g_boot_expect_global_len) {
		const struct sep_bio_a9_blob_uapi *b = (const struct sep_bio_a9_blob_uapi *)arg;
		if (idx == 0) {
			assert(req == SEP_BIO_A9_CATACOMB_LOAD);
			/* The kernel refuses a load that names a kind. */
			assert(b->kind == 0U && b->length == g_boot_expect_global_len);
			assert(*(const uint8_t *)(uintptr_t)b->data == 0x6C);
		} else if (idx == 1) {
			assert(req == SEP_BIO_A9_CATACOMB_LOAD);
			assert(b->kind == SEP_BIO_A9_USER && b->length == g_boot_expect_blob_len);
		} else {
			assert(idx == 2 && req == SEP_BIO_A9_IDENTITIES_SET);
		}
		return 0;
	}
	if (idx == 0) {
		assert(req == SEP_BIO_A9_CATACOMB_LOAD);
		const struct sep_bio_a9_blob_uapi *b = (const struct sep_bio_a9_blob_uapi *)arg;
		assert(b->kind == 0U && b->length == g_boot_expect_blob_len && b->data != 0ULL);
		assert(memcmp((const void *)(uintptr_t)b->data, "LTFC", 4) == 0);
	} else if (idx == 1) {
		assert(req == SEP_BIO_A9_CATACOMB_LOAD);
		const struct sep_bio_a9_blob_uapi *b = (const struct sep_bio_a9_blob_uapi *)arg;
		assert(b->kind == 0U && b->length == 0U && b->data == 0ULL);
	} else if (idx == 2) {
		assert(req == SEP_BIO_A9_IDENTITIES_SET);
		const struct sep_bio_a9_identities_uapi *ids = (const struct sep_bio_a9_identities_uapi *)arg;
		assert(ids->count == 1U);
		int nonzero = 0;
		for (int i = 0; i < 16; i++)
			nonzero |= ids->entries[i];
		assert(nonzero != 0);
	} else {
		assert(!"unexpected extra boot ioctl");
	}
	return 0;
}
static int mock_wait_quiet(int ctrl_fd, char *err, size_t err_cap)
{
	(void)ctrl_fd; (void)err; (void)err_cap;
	return 0;
}

static const struct boot_bio_ops MOCK_BOOT_BIO_OPS = {
	.open_dev   = mock_boot_open,
	.ioctl_fn   = mock_boot_ioctl,
	.close_fn   = mock_boot_close,
	.wait_quiet = mock_wait_quiet,
};

/* ---------- Mocked SKS ioctl ops ---------- */
static uint64_t g_sks_reply_msg = 0;
static int32_t g_sks_result = 0;
static const uint8_t *g_sks_img = NULL;
static size_t g_sks_img_len = 0;

static int mock_sks_ioctl(int fd, unsigned long req, void *arg)
{
	assert(fd == 99);
	assert(req == SEP_A9_SKS_XFER);
	struct sep_a9_sks_xfer_uapi *x = (struct sep_a9_sks_xfer_uapi *)arg;
	assert(x->in_len > 0U && x->in_data != 0ULL);
	assert(x->out_len >= g_sks_img_len && x->out_data != 0ULL);
	x->reply_msg = g_sks_reply_msg;
	x->result = g_sks_result;
	x->out_len = (uint32_t)g_sks_img_len;
	if (g_sks_img_len > 0U)
		memcpy((void *)(uintptr_t)x->out_data, g_sks_img, g_sks_img_len);
	return 0;
}
static const struct boot_sks_ops MOCK_SKS_OPS = {
	.ioctl_fn   = mock_sks_ioctl,
	.wait_quiet = mock_wait_quiet,
};

static uint8_t *make_sks_reply(uint8_t sel, const uint8_t *body, size_t body_len,
			       int8_t st, uint32_t flags, int corrupt_digest, int empty_img,
			       int32_t kerr, uint64_t *msg_out, size_t *img_len_out)
{
	if (empty_img || kerr != 0) {
		uint8_t wb[8] = { SKS_EP, (uint8_t)(sel | 0x80U), 1, (uint8_t)st, 0, 0, 0, 0 };
		*msg_out = kerr ? 0ULL : rd_le64(wb);
		*img_len_out = 0;
		return NULL;
	}
	size_t img_len = 4U + SKS_HDR + body_len;
	uint8_t *img = calloc(1, img_len);
	assert(img != NULL);
	wr_le32(img, SKS_HDR);
	uint8_t *h = img + 4;
	wr_le32(h + 0x10, 2);
	wr_le64(h + 0x14, 1ULL);
	wr_le32(h + 0x1c, flags);
	if (body_len > 0)
		memcpy(img + 4U + SKS_HDR, body, body_len);
	uint8_t full[32];
	struct sha256_ctx ctx;
	sha256_init(&ctx);
	sha256_update(&ctx, h + 0x10, SKS_HDR - 0x10U);
	if (body_len > 0)
		sha256_update(&ctx, body, body_len);
	sha256_final(&ctx, full);
	memcpy(h, full, 16);
	if (corrupt_digest)
		h[0] ^= 0xffU;
	uint8_t wb[8] = { SKS_EP, (uint8_t)(sel | 0x80U), 1, (uint8_t)st, 0, 0, 0, 0 };
	wr_le16(wb + 6, (uint16_t)img_len);
	*msg_out = rd_le64(wb);
	*img_len_out = img_len;
	return img;
}

static void test_save_and_container(const char *root)
{
	char pdir[PATH_MAX], err[512];
	snprintf(pdir, sizeof(pdir), "%s/state", root);
	assert(mkdir(pdir, 0700) == 0);
	assert(chmod(pdir, 0700) == 0);

	memcpy(g_save_blob, "LTFC", 4);
	for (size_t i = 4; i < sizeof(g_save_blob); i++)
		g_save_blob[i] = (uint8_t)(i & 0xffU);

	uint8_t ids[TOUCHID_IDS_SIZE];
	memset(ids, 0, sizeof(ids));
	wr_le32(ids, 1);

	uint8_t *packed = NULL;
	size_t packed_len = 0;
	assert(obio_pack(ids, sizeof(ids), g_save_blob, sizeof(g_save_blob),
			 &packed, &packed_len, err, sizeof(err)) == 0);

	int dfd = open_private_dir(pdir, err, sizeof(err));
	assert(dfd >= 0);
	g_save_dfd = dfd;
	assert(atomic_write_private_at(dfd, TOUCHID_BIOMETRICS_NAME, packed, packed_len, err, sizeof(err)) == 0);
	assert(atomic_write_private_at(dfd, TOUCHID_LEGACY_CATACOMB, g_save_blob, sizeof(g_save_blob), err, sizeof(err)) == 0);
	assert(atomic_write_private_at(dfd, TOUCHID_LEGACY_IDS, ids, sizeof(ids), err, sizeof(err)) == 0);
	struct stat st;
	assert(fstatat(dfd, TOUCHID_BIOMETRICS_NAME, &st, AT_SYMLINK_NOFOLLOW) == 0);
	assert((st.st_mode & 0777) == 0600);

	/* Insecure 0755 dir must be refused */
	assert(chmod(pdir, 0755) == 0);
	assert(open_private_dir(pdir, err, sizeof(err)) < 0);
	assert(strstr(err, "insecure permissions") != NULL);
	assert(chmod(pdir, 0700) == 0);

	/* Unrestored/blocked store (capacity=0) must return 2 and preserve files */
	uint32_t cnt = 99, ln = 99;
	g_save_mode = 0;
	g_save_info_calls = 0;
	assert(persist_from_device_ops(dfd, "/dev/null", 1000, &MOCK_SAVE_OPS, &cnt, &ln, err, sizeof(err)) == 2);
	assert(g_save_info_calls == 1);
	assert(strstr(err, "not live") != NULL);
	assert(exists_nofollow_at(dfd, TOUCHID_BIOMETRICS_NAME, err, sizeof(err)) == 1);
	assert(exists_nofollow_at(dfd, TOUCHID_LEGACY_CATACOMB, err, sizeof(err)) == 1);

	/* Sticky sensor_present=0 with capacity=3 must return 1 (retryable, not 2) and preserve files */
	g_save_mode = 4;
	g_save_info_calls = 0;
	assert(persist_from_device_ops(dfd, "/dev/null", 50, &MOCK_SAVE_OPS, &cnt, &ln, err, sizeof(err)) == 1);
	assert(exists_nofollow_at(dfd, TOUCHID_BIOMETRICS_NAME, err, sizeof(err)) == 1);

	/* Transient sensor_present=0 then 1 with capacity=3 retries and succeeds */
	g_save_mode = 3;
	g_save_trace[0] = '\0';
	g_save_info_calls = 0;
	assert(persist_from_device_ops(dfd, "/dev/null", 2000, &MOCK_SAVE_OPS, &cnt, &ln, err, sizeof(err)) == 0);
	assert(g_save_info_calls == 2 && cnt == 1 && ln == sizeof(g_save_blob));
	assert(exists_nofollow_at(dfd, TOUCHID_BIOMETRICS_NAME, err, sizeof(err)) == 1);
	assert(exists_nofollow_at(dfd, TOUCHID_LEGACY_CATACOMB, err, sizeof(err)) == 0);

	/* Live store with count=0 durably unlinks biometrics.bin and legacy files */
	assert(atomic_write_private_at(dfd, TOUCHID_LEGACY_CATACOMB, g_save_blob, sizeof(g_save_blob), err, sizeof(err)) == 0);
	g_save_mode = 1;
	assert(persist_from_device_ops(dfd, "/dev/null", 1000, &MOCK_SAVE_OPS, &cnt, &ln, err, sizeof(err)) == 0);
	assert(cnt == 0 && ln == 0);
	assert(exists_nofollow_at(dfd, TOUCHID_BIOMETRICS_NAME, err, sizeof(err)) == 0);
	assert(exists_nofollow_at(dfd, TOUCHID_LEGACY_CATACOMB, err, sizeof(err)) == 0);
	assert(exists_nofollow_at(dfd, TOUCHID_LEGACY_IDS, err, sizeof(err)) == 0);

	/* M2 regression: failed unlink (EISDIR works even as root) MUST return 1, never 0 */
	assert(mkdirat(dfd, TOUCHID_BIOMETRICS_NAME, 0700) == 0);
	g_save_mode = 1;
	assert(persist_from_device_ops(dfd, "/dev/null", 1000, &MOCK_SAVE_OPS, &cnt, &ln, err, sizeof(err)) == 1);
	assert(unlinkat(dfd, TOUCHID_BIOMETRICS_NAME, AT_REMOVEDIR) == 0);

	/* M6 regression: atomic_create_private_at must create once and refuse EEXIST without overwriting */
	static const uint8_t K1[] = "DATA-ORIGINAL";
	static const uint8_t K2[] = "DATA-OVERWRITE";
	assert(atomic_create_private_at(dfd, "keybag.bin", K1, sizeof(K1) - 1U, err, sizeof(err)) == 0);
	assert(atomic_create_private_at(dfd, "keybag.bin", K2, sizeof(K2) - 1U, err, sizeof(err)) < 0);
	uint8_t *kread = NULL;
	size_t kread_len = 0;
	assert(read_private_file_at(dfd, "keybag.bin", "keybag.bin", 1024, &kread, &kread_len, err, sizeof(err)) == 0);
	assert(kread_len == sizeof(K1) - 1U && memcmp(kread, K1, kread_len) == 0);
	free(kread);
	assert(unlink_if_exists_at(dfd, "keybag.bin", err, sizeof(err)) == 0);

	/* Live store with count=1 writes verified biometrics.bin and removes legacy */
	assert(atomic_write_private_at(dfd, TOUCHID_LEGACY_CATACOMB, g_save_blob, sizeof(g_save_blob), err, sizeof(err)) == 0);
	g_save_mode = 2;
	g_save_trace[0] = '\0';
	assert(persist_from_device_ops(dfd, "/dev/null", 1000, &MOCK_SAVE_OPS, &cnt, &ln, err, sizeof(err)) == 0);
	assert(cnt == 1 && ln == sizeof(g_save_blob));
	assert(exists_nofollow_at(dfd, TOUCHID_BIOMETRICS_NAME, err, sizeof(err)) == 1);
	assert(exists_nofollow_at(dfd, TOUCHID_LEGACY_CATACOMB, err, sizeof(err)) == 0);

	uint8_t *raw = NULL;
	size_t raw_len = 0;
	assert(read_private_file_at(dfd, TOUCHID_BIOMETRICS_NAME, "biometrics.bin",
				    OBIO_MAX_SIZE, &raw, &raw_len, err, sizeof(err)) == 0);
	uint8_t uids[TOUCHID_IDS_SIZE];
	uint8_t *ublob = NULL;
	size_t ublob_len = 0;
	assert(obio_unpack(raw, raw_len, uids, &ublob, &ublob_len, err, sizeof(err)) == 0);
	assert(rd_le32(uids) == 1U && ublob_len == sizeof(g_save_blob));
	assert(memcmp(ublob, g_save_blob, sizeof(g_save_blob)) == 0);
	free(ublob);
	free(raw);
	/* One part only: the user part, an unsupported confirm, an empty global part and no file for it. */
	assert(strcmp(g_save_trace, "UuG") == 0);
	assert(exists_nofollow_at(dfd, TOUCHID_BIO_GLOBAL_NAME, err, sizeof(err)) == 0);

	/* Two parts: each written, then confirmed, user first; the global part beside biometrics.bin. */
	memset(g_save_global, 0x6C, sizeof(g_save_global));
	g_save_two_part = 1;
	g_save_trace[0] = '\0';
	assert(persist_from_device_ops(dfd, "/dev/null", 1000, &MOCK_SAVE_OPS, &cnt, &ln, err, sizeof(err)) == 0);
	assert(strcmp(g_save_trace, "UuGg") == 0);
	assert(read_private_file_at(dfd, TOUCHID_BIO_GLOBAL_NAME, "biometrics-global.bin",
				    TOUCHID_BLOB_MAX, &raw, &raw_len, err, sizeof(err)) == 0);
	assert(raw_len == sizeof(g_save_global) && memcmp(raw, g_save_global, raw_len) == 0);
	free(raw);
	/* The last finger deleted: both parts go. */
	g_save_mode = 1;
	assert(persist_from_device_ops(dfd, "/dev/null", 1000, &MOCK_SAVE_OPS, &cnt, &ln, err, sizeof(err)) == 0);
	assert(exists_nofollow_at(dfd, TOUCHID_BIOMETRICS_NAME, err, sizeof(err)) == 0);
	assert(exists_nofollow_at(dfd, TOUCHID_BIO_GLOBAL_NAME, err, sizeof(err)) == 0);
	g_save_two_part = 0;
	g_save_dfd = -1;
	free(packed);
	close(dfd);
}

static void reset_fresh_file(const char *path)
{
	int fd = open(path, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
	assert(fd >= 0);
	assert(close(fd) == 0);
}

static size_t file_size_of(const char *path)
{
	struct stat st;
	assert(stat(path, &st) == 0);
	return (size_t)st.st_size;
}

static void test_restore_fail_closed(const char *root)
{
	char sdir[PATH_MAX], mdir[PATH_MAX], fpath[PATH_MAX], err[512];
	snprintf(sdir, sizeof(sdir), "%s/boot-state", root);
	snprintf(mdir, sizeof(mdir), "%s/boot-sensor", root);
	assert(join_path(fpath, sizeof(fpath), mdir, "enroll_fresh_allow") == 0);
	assert(mkdir(sdir, 0700) == 0 && chmod(sdir, 0700) == 0);
	assert(mkdir(mdir, 0700) == 0);
	reset_fresh_file(fpath);

	struct sep_a9_endpoints_uapi eps;
	memset(&eps, 0, sizeof(eps));
	eps.count = 2;
	memcpy(eps.ep[0].name, "sbio", 4);
	memcpy(eps.ep[1].name, "sks ", 4);
	assert(endpoints_has_name(&eps, "sbio"));
	assert(endpoints_has_name(&eps, "sks "));
	assert(!endpoints_has_name(&eps, "arts"));

	int dfd = open_private_dir(sdir, err, sizeof(err));
	assert(dfd >= 0);

	/* M1 regression: fstatat non-ENOENT error (EBADF) MUST fail closed, NEVER write enroll_fresh_allow */
	g_boot_open_should_not_run = 1;
	assert(restore_or_allow_fresh_ops(-1, 99, mdir, "/dev/null", &MOCK_BOOT_BIO_OPS, err, sizeof(err)) < 0);
	assert(file_size_of(fpath) == 0U);

	/* 1. Pristine -> writes enroll_fresh_allow, does not open bio, returns 0 */
	g_boot_open_should_not_run = 1;
	assert(restore_or_allow_fresh_ops(dfd, 99, mdir, "/dev/null", &MOCK_BOOT_BIO_OPS, err, sizeof(err)) == 0);
	assert(file_size_of(fpath) == 2U);
	reset_fresh_file(fpath);

	/* 2. Valid biometrics.bin -> 3 verified ioctls, non-zero UUID, returns 1, no enroll_fresh_allow */
	uint8_t ids[TOUCHID_IDS_SIZE];
	memset(ids, 0, sizeof(ids));
	wr_le32(ids, 1);
	memset(ids + 8, 0x5A, 16);
	uint8_t blob[84];
	memcpy(blob, "LTFC", 4);
	memset(blob + 4, 0x22, sizeof(blob) - 4);
	g_boot_expect_blob_len = sizeof(blob);
	uint8_t *packed = NULL;
	size_t packed_len = 0;
	assert(obio_pack(ids, sizeof(ids), blob, sizeof(blob), &packed, &packed_len, err, sizeof(err)) == 0);
	assert(atomic_write_private_at(dfd, TOUCHID_BIOMETRICS_NAME, packed, packed_len, err, sizeof(err)) == 0);

	g_boot_open_should_not_run = 0;
	g_boot_ioctl_fail = 0;
	g_boot_ioctl_calls = 0;
	assert(restore_or_allow_fresh_ops(dfd, 99, mdir, "/dev/null", &MOCK_BOOT_BIO_OPS, err, sizeof(err)) == 1);
	assert(g_boot_ioctl_calls == 3);
	assert(file_size_of(fpath) == 0U);

	/* 2b. Two-part catacomb -> the global part first, then the user part, then the identities */
	uint8_t gpart[96];
	memset(gpart, 0x6C, sizeof(gpart));
	assert(atomic_write_private_at(dfd, TOUCHID_BIO_GLOBAL_NAME, gpart, sizeof(gpart), err, sizeof(err)) == 0);
	g_boot_expect_global_len = sizeof(gpart);
	g_boot_ioctl_calls = 0;
	assert(restore_or_allow_fresh_ops(dfd, 99, mdir, "/dev/null", &MOCK_BOOT_BIO_OPS, err, sizeof(err)) == 1);
	assert(g_boot_ioctl_calls == 3);
	assert(file_size_of(fpath) == 0U);
	/* A global part too short to be one -> fail closed before the device is opened */
	assert(atomic_write_private_at(dfd, TOUCHID_BIO_GLOBAL_NAME, gpart, 8, err, sizeof(err)) == 0);
	g_boot_open_should_not_run = 1;
	assert(restore_or_allow_fresh_ops(dfd, 99, mdir, "/dev/null", &MOCK_BOOT_BIO_OPS, err, sizeof(err)) < 0);
	assert(file_size_of(fpath) == 0U);
	g_boot_open_should_not_run = 0;
	g_boot_expect_global_len = 0;
	assert(unlink_if_exists_at(dfd, TOUCHID_BIO_GLOBAL_NAME, err, sizeof(err)) == 0);

	/* 3. Failed ioctl -> fail closed, never writes enroll_fresh_allow, preserves biometrics.bin */
	g_boot_ioctl_fail = 1;
	assert(restore_or_allow_fresh_ops(dfd, 99, mdir, "/dev/null", &MOCK_BOOT_BIO_OPS, err, sizeof(err)) < 0);
	assert(file_size_of(fpath) == 0U);
	assert(exists_nofollow_at(dfd, TOUCHID_BIOMETRICS_NAME, err, sizeof(err)) == 1);

	/* 4. Corrupt biometrics.bin -> fail closed */
	g_boot_ioctl_fail = 0;
	packed[packed_len - 1] ^= 0xffU;
	assert(atomic_write_private_at(dfd, TOUCHID_BIOMETRICS_NAME, packed, packed_len, err, sizeof(err)) == 0);
	assert(restore_or_allow_fresh_ops(dfd, 99, mdir, "/dev/null", &MOCK_BOOT_BIO_OPS, err, sizeof(err)) < 0);
	assert(file_size_of(fpath) == 0U);
	assert(unlink_if_exists_at(dfd, TOUCHID_BIOMETRICS_NAME, err, sizeof(err)) == 0);

	/* 5. Incomplete legacy pair -> fail closed */
	assert(atomic_write_private_at(dfd, TOUCHID_LEGACY_CATACOMB, blob, sizeof(blob), err, sizeof(err)) == 0);
	assert(restore_or_allow_fresh_ops(dfd, 99, mdir, "/dev/null", &MOCK_BOOT_BIO_OPS, err, sizeof(err)) < 0);
	assert(file_size_of(fpath) == 0U);

	/* 6. Complete legacy pair -> succeeds with all 3 verified ioctls, no enroll_fresh_allow */
	assert(atomic_write_private_at(dfd, TOUCHID_LEGACY_IDS, ids, sizeof(ids), err, sizeof(err)) == 0);
	g_boot_ioctl_fail = 0;
	g_boot_ioctl_calls = 0;
	assert(restore_or_allow_fresh_ops(dfd, 99, mdir, "/dev/null", &MOCK_BOOT_BIO_OPS, err, sizeof(err)) == 1);
	assert(g_boot_ioctl_calls == 3);
	assert(file_size_of(fpath) == 0U);

	free(packed);
	close(dfd);

	/* A global part left alone is stale: pristine, and the file goes. */
	assert(unlink_if_exists_at(open_private_dir(sdir, err, sizeof(err)), TOUCHID_LEGACY_CATACOMB, err, sizeof(err)) == 0);
	dfd = open_private_dir(sdir, err, sizeof(err));
	assert(unlink_if_exists_at(dfd, TOUCHID_LEGACY_IDS, err, sizeof(err)) == 0);
	assert(atomic_write_private_at(dfd, TOUCHID_BIO_GLOBAL_NAME, gpart, sizeof(gpart), err, sizeof(err)) == 0);
	g_boot_open_should_not_run = 1;
	assert(restore_or_allow_fresh_ops(dfd, 99, mdir, "/dev/null", &MOCK_BOOT_BIO_OPS, err, sizeof(err)) == 0);
	assert(file_size_of(fpath) == 2U);
	assert(exists_nofollow_at(dfd, TOUCHID_BIO_GLOBAL_NAME, err, sizeof(err)) == 0);
	g_boot_open_should_not_run = 0;
	close(dfd);

	/* The xART flow is chosen by the compatible list (NUL-separated) of the driver's device. */
	char ddir[PATH_MAX], cpath[PATH_MAX];
	assert(join_path(ddir, sizeof(ddir), root, "sep-driver") == 0);
	assert(!sep_uses_xart(ddir));
	assert(mkdir(ddir, 0700) == 0);
	/* bind, unbind and the like are files without a node. */
	assert(join_path(cpath, sizeof(cpath), ddir, "bind") == 0);
	reset_fresh_file(cpath);
	assert(!sep_uses_xart(ddir));
	assert(join_path(cpath, sizeof(cpath), ddir, "20da00000.sep") == 0 && mkdir(cpath, 0700) == 0);
	assert(join_path(cpath, sizeof(cpath), ddir, "20da00000.sep/of_node") == 0 && mkdir(cpath, 0700) == 0);
	assert(join_path(cpath, sizeof(cpath), ddir, "20da00000.sep/of_node/compatible") == 0);
	static const char xart_list[] = "apple,s8001-sep\0apple,s8000-sep";
	static const char nvram_list[] = "apple,t7000-sep";
	static const char near_list[] = "apple,s8000-sepx";
	int cfd = open(cpath, O_WRONLY | O_CREAT | O_TRUNC, 0600);
	assert(cfd >= 0 && write(cfd, xart_list, sizeof(xart_list)) == (ssize_t)sizeof(xart_list));
	assert(close(cfd) == 0 && sep_uses_xart(ddir));
	cfd = open(cpath, O_WRONLY | O_TRUNC);
	assert(cfd >= 0 && write(cfd, nvram_list, sizeof(nvram_list)) == (ssize_t)sizeof(nvram_list));
	assert(close(cfd) == 0 && !sep_uses_xart(ddir));
	cfd = open(cpath, O_WRONLY | O_TRUNC);
	assert(cfd >= 0 && write(cfd, near_list, sizeof(near_list)) == (ssize_t)sizeof(near_list));
	assert(close(cfd) == 0 && !sep_uses_xart(ddir));
	assert(unlink(cpath) == 0 && !sep_uses_xart(ddir));
}

static void test_sks_and_drivers(const char *root)
{
	char err[512];
	uint8_t body[2048];
	size_t body_len = 0;
	assert(sks_body_set_env(0, 0, body, sizeof(body), &body_len) == 0);

	struct sks_reply rep;
	uint8_t *raw = NULL;
	size_t raw_len = 0;

	/* Kernel xfer result != 0 */
	g_sks_result = -110;
	uint8_t *r = make_sks_reply(SKS_SET_ENV, NULL, 0, 0, 0, 0, 0, -110,
				    &g_sks_reply_msg, &g_sks_img_len);
	g_sks_img = r;
	assert(sks_exchange_ops(99, "set_env", SKS_SET_ENV, body, body_len, 2, 0,
				&MOCK_SKS_OPS, &rep, &raw, &raw_len, err, sizeof(err)) < 0);
	free(r);

	/* Bad digest */
	g_sks_result = 0;
	uint8_t ok0[4] = { 0, 0, 0, 0 };
	r = make_sks_reply(SKS_SET_ENV, ok0, sizeof(ok0), 0, 0, 1, 0, 0,
			   &g_sks_reply_msg, &g_sks_img_len);
	g_sks_img = r;
	assert(sks_exchange_ops(99, "set_env", SKS_SET_ENV, body, body_len, 2, 0,
				&MOCK_SKS_OPS, &rep, &raw, &raw_len, err, sizeof(err)) < 0);
	free(r);

	/* Unsigned reply (flags=1) */
	r = make_sks_reply(SKS_SET_ENV, ok0, sizeof(ok0), 0, 1, 0, 0, 0,
			   &g_sks_reply_msg, &g_sks_img_len);
	g_sks_img = r;
	assert(sks_exchange_ops(99, "set_env", SKS_SET_ENV, body, body_len, 2, 0,
				&MOCK_SKS_OPS, &rep, &raw, &raw_len, err, sizeof(err)) < 0);
	free(r);

	/* Status-0 empty image */
	r = make_sks_reply(SKS_SET_ENV, NULL, 0, 0, 0, 0, 1, 0,
			   &g_sks_reply_msg, &g_sks_img_len);
	g_sks_img = r;
	assert(sks_exchange_ops(99, "set_env", SKS_SET_ENV, body, body_len, 2, 0,
				&MOCK_SKS_OPS, &rep, &raw, &raw_len, err, sizeof(err)) < 0);
	free(r);

	/* Valid signed set_env reply */
	r = make_sks_reply(SKS_SET_ENV, ok0, sizeof(ok0), 0, 0, 0, 0, 0,
			   &g_sks_reply_msg, &g_sks_img_len);
	g_sks_img = r;
	assert(sks_exchange_ops(99, "set_env", SKS_SET_ENV, body, body_len, 2, 0,
				&MOCK_SKS_OPS, &rep, &raw, &raw_len, err, sizeof(err)) == 0);
	assert(rep.status == 0 && rep.digest_ok == 1 && rep.body_version == 0);
	free(raw);
	free(r);

	/* copy_keybag reply must NEVER log secret bytes */
	static const char SECRET[] = "DATA-SUPER-SECRET-KEYBAG-BYTES-0123456789";
	const size_t slen = sizeof(SECRET) - 1U;
	size_t pad = (4U - (slen & 3U)) & 3U;
	uint8_t cbody[128];
	memset(cbody, 0, sizeof(cbody));
	wr_le32(cbody, 0);
	wr_le32(cbody + 4, (uint32_t)slen);
	memcpy(cbody + 8, SECRET, slen);
	r = make_sks_reply(SKS_COPY, cbody, 8U + slen + pad, 0, 0, 0, 0, 0,
			   &g_sks_reply_msg, &g_sks_img_len);
	g_sks_img = r;
	assert(sks_body_copy_keybag(1, SKS_CLIENT, body, sizeof(body), &body_len) == 0);
	assert(sks_exchange_ops(99, "copy_keybag", SKS_COPY, body, body_len, 2, 0,
				&MOCK_SKS_OPS, &rep, &raw, &raw_len, err, sizeof(err)) == 0);
	assert(rep.blob_len == slen && memcmp(rep.blob, SECRET, slen) == 0);
	free(raw);
	free(r);

	/* check_drivers_present returns 0 when absent */
	char no1[PATH_MAX], no2[PATH_MAX];
	snprintf(no1, sizeof(no1), "%s/no-sep-dev", root);
	snprintf(no2, sizeof(no2), "%s/no-sensor", root);
	assert(check_drivers_present(no1, no2) == 0);

	/* verify_firmware_file accepts regular non-empty file and rejects missing/empty/symlink */
	char fw_ok[PATH_MAX], fw_empty[PATH_MAX], fw_sym[PATH_MAX];
	snprintf(fw_ok, sizeof(fw_ok), "%s/sepos.img4", root);
	snprintf(fw_empty, sizeof(fw_empty), "%s/sepos-empty.img4", root);
	snprintf(fw_sym, sizeof(fw_sym), "%s/sepos-link.img4", root);
	int ffd = open(fw_ok, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
	assert(ffd >= 0 && write(ffd, "IMG4", 4) == 4 && close(ffd) == 0);
	ffd = open(fw_empty, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
	assert(ffd >= 0 && close(ffd) == 0);
	assert(symlink(fw_ok, fw_sym) == 0);
	assert(verify_firmware_file(fw_ok, false, 1024, err, sizeof(err)) == 0);
	assert(verify_firmware_file(fw_ok, false, 2, err, sizeof(err)) < 0);
	assert(verify_firmware_file(fw_empty, false, 1024, err, sizeof(err)) < 0);
	assert(verify_firmware_file(fw_sym, false, 1024, err, sizeof(err)) < 0);
	assert(verify_firmware_file(no1, false, 1024, err, sizeof(err)) < 0);
}

static void test_nvram_cases(const char *root)
{
	const char *im4m = "test-im4m-bytes";
	uint8_t sha1[20];
	sha1_buf((const uint8_t *)im4m, strlen(im4m), sha1);

	char path[PATH_MAX], err[512];
	uint8_t art[MAX_ART_SIZE];
	size_t art_len = 0;

	snprintf(path, sizeof(path), "%s/nv-good", root);
	assert(extract_nvram_art(path, sha1, art, &art_len, err, sizeof(err)) == 0);
	assert(art_len > 40U);

	const char *bad_names[] = {
		"nv-missing", "nv-dup", "nv-unterm", "nv-nonder", "nv-spoof"
	};
	for (size_t i = 0; i < sizeof(bad_names) / sizeof(bad_names[0]); i++) {
		snprintf(path, sizeof(path), "%s/%s", root, bad_names[i]);
		assert(extract_nvram_art(path, sha1, art, &art_len, err, sizeof(err)) < 0);
	}
}

int main(int argc, char **argv)
{
	assert(argc == 2);
	assert(touchid_common_self_test() == 0);
	assert(sks_self_test() == 0);
	test_save_and_container(argv[1]);
	test_restore_fail_closed(argv[1]);
	test_sks_and_drivers(argv[1]);
	test_nvram_cases(argv[1]);
	return 0;
}
'''


class TouchIDNoIOSRuntimePolicy(unittest.TestCase):
    def test_no_python_files_in_runtime(self):
        """CONTRIBUTING.md forbids Python in runtime/ device code."""
        for p in sorted(RT.iterdir()):
            if not p.is_file():
                continue
            self.assertNotEqual(p.suffix, ".py", f"Python file shipped in runtime/: {p.name}")
            head = p.read_bytes()[:64]
            self.assertNotIn(b"python", head.lower(), f"Python shebang shipped in runtime/: {p.name}")

    def test_no_debugfs_in_runtime(self):
        """Production runtime must use /dev/sep-a9, firmware loader, and sysfs — never debugfs."""
        for p in sorted(RT.iterdir()):
            if not p.is_file():
                continue
            text = p.read_text(encoding="utf-8", errors="replace")
            self.assertNotIn("/sys/kernel/debug", text, f"debugfs path in {p.name}")

    def test_optional_package_outside_defaults(self):
        pkg = RT / "PKGBUILD"
        self.assertTrue(pkg.is_file(), "missing optional package PKGBUILD")
        text = pkg.read_text(encoding="utf-8")
        self.assertIn("pkgname=orchard-touchid-noios", text)
        self.assertIn("GPL-2.0-only", text)
        self.assertIn("MIT", text)
        subprocess.check_call(["bash", "-n", str(pkg)])
        defaults = ROOT / "system" / "defaults"
        if defaults.is_dir():
            for p in defaults.rglob("*"):
                if p.is_file():
                    body = p.read_text(encoding="utf-8", errors="replace")
                    self.assertNotIn("orchard-touchid", body, f"default image references {p}")
                    self.assertNotIn("touchid-noios", body, f"default image references {p}")

    def test_systemd_units_and_udev_rule(self):
        def directive_tokens(unit_text, key):
            tokens = set()
            prefix = key + "="
            for raw in unit_text.splitlines():
                line = raw.strip()
                if line.startswith(prefix):
                    tokens.update(line[len(prefix):].split())
            return tokens

        keeper = (RT / "orchard-art-keeper.service").read_text(encoding="utf-8")
        self.assertIn("Type=notify", keeper)
        self.assertIn("shutdown.target", directive_tokens(keeper, "Conflicts"))
        self.assertTrue({"shutdown.target", "fprintd.service"} <= directive_tokens(keeper, "Before"))
        self.assertIn("/var/lib/orchard-sep", directive_tokens(keeper, "RequiresMountsFor"))
        exec_stop = [ln.strip() for ln in keeper.splitlines() if ln.strip().startswith("ExecStop=")]
        self.assertTrue(
            any("orchard-touchid-save" in ln and '--if-pid "${MAINPID}"' in ln for ln in exec_stop),
            f"expected shutdown save flush in ExecStop: {exec_stop}",
        )
        self.assertIn('Environment="ART_ALLOW=c0 c1 c3"', keeper)

        boot = (RT / "orchard-touchid-boot.service").read_text(encoding="utf-8")
        self.assertIn("fprintd.service", directive_tokens(boot, "Before"))
        self.assertIn("/var/lib/orchard-sep", directive_tokens(boot, "RequiresMountsFor"))
        self.assertNotIn("display-manager.service", boot)

        save_unit = (RT / "orchard-touchid-save@.service").read_text(encoding="utf-8")
        self.assertTrue(
            {"local-fs.target", "orchard-touchid-boot.service", "orchard-art-keeper.service"}
            <= directive_tokens(save_unit, "After")
        )
        self.assertIn("/var/lib/orchard-sep", directive_tokens(save_unit, "RequiresMountsFor"))
        self.assertIn("Restart=on-failure", save_unit)
        self.assertIn("2", directive_tokens(save_unit, "RestartPreventExitStatus"))
        self.assertNotIn("StartLimitIntervalSec=0", save_unit)
        self.assertNotIn("RemainAfterExit=yes", save_unit)

        udev = (RT / "90-orchard-touchid-save.rules").read_text(encoding="utf-8")
        self.assertIn('ENV{SEP_BIO_CATACOMB_DIRTY}=="1"', udev)
        self.assertIn("orchard-touchid-save@%E{SEQNUM}.service", udev)
        # The xART store follows every change sepOS makes to it.
        self.assertIn('KERNEL=="sep-bio", ENV{SEP_XART_DIRTY}=="1"', udev)
        self.assertIn("orchard-xart-save@%E{SEQNUM}.service", udev)
        xart_unit = (RT / "orchard-xart-save@.service").read_text(encoding="utf-8")
        self.assertIn("/var/lib/orchard-sep", directive_tokens(xart_unit, "RequiresMountsFor"))
        self.assertIn("Restart=on-failure", xart_unit)
        # It runs while the bring-up is still under way: no ordering after it.
        self.assertNotIn("orchard-touchid-boot.service", directive_tokens(xart_unit, "After"))


@unittest.skipUnless(sys.platform == "linux" and CC, "Linux and C compiler required")
class TouchIDNoIOSBinaries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.guard = cls.tmp / "noios-guard"
        cls.keeper_prod = cls.tmp / "art-keeper-prod"
        cls.keeper_poll_test = cls.tmp / "art-keeper-poll-test"
        cls.keeper = cls.tmp / "art-keeper"
        cls.boot = cls.tmp / "orchard-touchid-boot"
        cls.save = cls.tmp / "orchard-touchid-save"
        cls.harness = cls.tmp / "touchid-unit-harness"

        flags = [CC, "-Wall", "-Wextra", "-Werror", "-O1", "-std=gnu11"]
        subprocess.check_call(flags + ["-o", str(cls.guard), str(RT / "noios-guard.c")])
        subprocess.check_call(flags + ["-o", str(cls.keeper_prod), str(RT / "art-keeper.c")])
        subprocess.check_call(flags + ["-DART_KEEPER_MOCK_DIR", "-o", str(cls.keeper), str(RT / "art-keeper.c")])

        poll_wrap = cls.tmp / "keeper_poll_wrap.c"
        poll_wrap.write_text(r'''
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <poll.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include "touchid-common.h"

extern int __real_ioctl(int fd, unsigned long req, ...);
extern int __real_poll(struct pollfd *fds, nfds_t nfds, int timeout);

static uint8_t g_der[4096];
static size_t g_der_len = 0;
static int g_loaded = 0;
static int g_replied = 0;
static unsigned g_status_calls = 0;
static unsigned g_poll_calls = 0;

static void ensure_der_loaded(void)
{
	if (g_loaded)
		return;
	g_loaded = 1;
	const char *p = getenv("MOCK_SAVE_DER");
	if (!p)
		return;
	int fd = open(p, O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return;
	ssize_t n = read(fd, g_der, sizeof(g_der));
	close(fd);
	if (n > 0)
		g_der_len = (size_t)n;
}

static void record_counts(void)
{
	const char *out = getenv("MOCK_STATS_FILE");
	if (!out)
		return;
	FILE *f = fopen(out, "w");
	if (f) {
		fprintf(f, "status=%u poll=%u replied=%d\n", g_status_calls, g_poll_calls, g_replied);
		fclose(f);
	}
}

int __wrap_ioctl(int fd, unsigned long req, ...)
{
	va_list ap;
	va_start(ap, req);
	void *arg = va_arg(ap, void *);
	va_end(ap);

	ensure_der_loaded();
	if (req == SEP_A9_GET_STATUS) {
		struct sep_a9_status_uapi *st = (struct sep_a9_status_uapi *)arg;
		memset(st, 0, sizeof(*st));
		st->version = SEP_A9_IFACE_VERSION;
		/* Mirrors fixed kernel: pending stays 1 after reply_sent=1. */
		st->flags = SEP_A9_ST_RUNNING | SEP_A9_ST_SAVE_PENDING | SEP_A9_ST_SAVE_VALID;
		if (g_replied)
			st->flags |= SEP_A9_ST_SAVE_REPLY_SENT | SEP_A9_ST_SAVE_REPLY_TRIED;
		st->save_count = 1;
		st->save_stored = g_replied ? 0U : 1U;
		st->save_der_len = (uint32_t)g_der_len;
		st->save_raw_len = 16384U;
		g_status_calls++;
		record_counts();
		return 0;
	}
	if (req == SEP_A9_ART_SAVE_READ) {
		struct sep_a9_art_save_uapi *m = (struct sep_a9_art_save_uapi *)arg;
		if (g_replied) {
			errno = ENODATA;
			return -1;
		}
		if (m->data_len < 16384U) {
			errno = ENOSPC;
			return -1;
		}
		uint8_t *dst = (uint8_t *)(uintptr_t)m->data;
		memset(dst, 0, 16384U);
		memcpy(dst, g_der, g_der_len);
		m->generation = 1;
		m->stored = 1;
		m->der_len = (uint32_t)g_der_len;
		m->raw_len = 16384U;
		m->valid = 1;
		m->data_len = 16384U;
		return 0;
	}
	if (req == SEP_A9_ART_SAVE_REPLY) {
		const struct sep_a9_art_reply_uapi *r = (const struct sep_a9_art_reply_uapi *)arg;
		if (r->action != SEP_A9_ART_REPLY_SAVED || r->generation != 1U) {
			errno = EINVAL;
			return -1;
		}
		g_replied = 1;
		record_counts();
		return 0;
	}
	return __real_ioctl(fd, req, arg);
}

int __wrap_poll(struct pollfd *fds, nfds_t nfds, int timeout)
{
	if (nfds == 1 && fds && (fds[0].events & POLLIN)) {
		g_poll_calls++;
		record_counts();
		/* Mirrors fixed sep_ctrl_poll: readable ONLY while pending && !replied. */
		if (!g_replied) {
			fds[0].revents = POLLIN;
			return 1;
		}
		/* Sleep using __real_poll(NULL, 0, timeout) so SIGTERM interrupts promptly. */
		return __real_poll(NULL, 0, timeout);
	}
	return __real_poll(fds, nfds, timeout);
}
''', encoding="utf-8")
        subprocess.check_call(flags + [
            f"-I{RT}", "-Wl,--wrap=ioctl", "-Wl,--wrap=poll",
            "-o", str(cls.keeper_poll_test),
            str(RT / "art-keeper.c"), str(poll_wrap),
        ])
        subprocess.check_call(flags + [
            "-o", str(cls.boot),
            str(RT / "orchard-touchid-boot.c"),
            str(RT / "sksmsg.c"),
            str(RT / "touchid-common.c"),
        ])
        subprocess.check_call(flags + [
            "-o", str(cls.save),
            str(RT / "orchard-touchid-save.c"),
            str(RT / "touchid-common.c"),
        ])

        harness_src = cls.tmp / "harness.c"
        harness_src.write_text(UNIT_HARNESS_C, encoding="utf-8")
        subprocess.check_call(flags + [
            f"-I{RT}", "-o", str(cls.harness),
            str(harness_src),
            str(RT / "sksmsg.c"),
            str(RT / "touchid-common.c"),
        ])

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def _write_save_state(self, sep: Path, der: bytes, req: int, *,
                          pending=1, stored=1, overflow=0, valid=1,
                          replied=0, aborted=0):
        (sep / "arts-save").write_bytes(der.ljust(16384, b"\x00"))
        (sep / "arts-save-reject").write_text("")
        (sep / "arts-save-status").write_text(
            f"pending={pending} stored={stored} overflow={overflow} last_valid={valid} "
            f"last_exported=0 last_raw_len=16384 last_der_len={len(der)} "
            f"requests={req} faults=0 reply_attempted=0 reply_sent={replied} "
            f"aborted={aborted} reply_ret=0\n"
        )

    def test_makefile_install_and_uninstall(self):
        stage = self.tmp / "install-stage"
        build_copy = self.tmp / "rt-copy"
        shutil.copytree(RT, build_copy)
        subprocess.check_call(["make", "-C", str(build_copy), "install", f"DESTDIR={stage}"])
        expected = [
            stage / "usr/lib/orchard-touchid/noios-guard",
            stage / "usr/lib/orchard-touchid/art-keeper",
            stage / "usr/lib/orchard-touchid/orchard-touchid-boot",
            stage / "usr/lib/orchard-touchid/orchard-touchid-save",
            stage / "usr/lib/systemd/system/orchard-art-keeper.service",
            stage / "usr/lib/systemd/system/orchard-touchid-boot.service",
            stage / "usr/lib/systemd/system/orchard-touchid-save@.service",
            stage / "usr/lib/udev/rules.d/90-orchard-touchid-save.rules",
        ]
        for p in expected:
            self.assertTrue(p.is_file(), f"missing installed file {p}")
        self.assertFalse((stage / "usr/lib/orchard-touchid/sksmsg.py").exists())
        subprocess.check_call(["make", "-C", str(build_copy), "uninstall", f"DESTDIR={stage}"])
        for p in expected:
            self.assertFalse(p.exists(), f"uninstall left {p}")

    def test_boot_self_test_and_cli_guards(self):
        res = subprocess.run([str(self.boot), "--self-test"], capture_output=True, text=True, check=True)
        self.assertIn("20 golden SKS images", res.stdout)

        bad = subprocess.run([str(self.boot), "--bogus"], capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)

        # Without SEP/Mesa drivers, --init-keybag must exit non-zero
        if not Path("/dev/sep-a9").exists():
            no_drv = subprocess.run([str(self.boot), "--init-keybag"], capture_output=True, text=True)
            self.assertNotEqual(no_drv.returncode, 0)

        bad_save = subprocess.run([str(self.save), "--bogus"], capture_output=True, text=True)
        self.assertNotEqual(bad_save.returncode, 0)
        empty_pid = subprocess.run([str(self.save), "--if-pid", ""], capture_output=True, text=True)
        self.assertEqual(empty_pid.returncode, 0)
        bad_pid = subprocess.run([str(self.save), "--if-pid", "notapid"], capture_output=True, text=True)
        self.assertNotEqual(bad_pid.returncode, 0)
        if os.geteuid() != 0:
            non_root = subprocess.run([str(self.save)], capture_output=True, text=True)
            self.assertNotEqual(non_root.returncode, 0)
            self.assertIn("root", non_root.stderr)

    def test_c_boot_and_save_unit_harness(self):
        work = self.tmp / "unit-work"
        work.mkdir()

        im4m = b"test-im4m-bytes"
        im4m_hash = hashlib.sha1(im4m).digest()
        good_art = make_art_der(40000, im4m_hash=im4m_hash)
        wrong_hash = hashlib.sha1(b"other-im4m").digest()
        spoofed_art = make_art_der(40000, im4m_hash=wrong_hash,
                                   extra_octets=b"\x04\x14" + im4m_hash)

        (work / "nv-good").write_bytes(b"foo=bar\x00com.apple.System.sep.art=" + nvram_escape(good_art) + b"\x00")
        (work / "nv-missing").write_bytes(b"foo=bar\x00")
        entry = b"com.apple.System.sep.art=" + nvram_escape(good_art) + b"\x00"
        (work / "nv-dup").write_bytes(entry + entry)
        (work / "nv-unterm").write_bytes(b"com.apple.System.sep.art=" + nvram_escape(good_art))
        (work / "nv-nonder").write_bytes(b"com.apple.System.sep.art=\x30\x05notdr\x00")
        (work / "nv-spoof").write_bytes(b"com.apple.System.sep.art=" + nvram_escape(spoofed_art) + b"\x00")

        res = subprocess.run([str(self.harness), str(work)], capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, f"stdout:\n{res.stdout}\nstderr:\n{res.stderr}")
        self.assertIn("keybag_len=41", res.stdout)
        self.assertNotIn("SUPER-SECRET", res.stdout)
        self.assertNotIn("SUPER-SECRET", res.stderr)

    def test_noios_guard_allowlist_and_layout(self):
        good = self.tmp / "linux-only.img"
        make_gpt_image(good, [(GUID_EFI, 10, 14), (GUID_LINUX_FS, 15, 30)])
        res = subprocess.run([str(self.guard), str(good)], capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("regular file", res.stderr)

        sym = self.tmp / "linux-only-link.img"
        sym.symlink_to(good)
        res = subprocess.run([str(self.guard), "--allow-file", str(sym)], capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)

        all_parts = [(g, 10 + i * 2, 11 + i * 2) for i, g in enumerate(ALL_ALLOWED_GUIDS)]
        all_img = self.tmp / "all-allowed.img"
        make_gpt_image(all_img, all_parts)
        res = subprocess.run([str(self.guard), "--allow-file", str(all_img)],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("ALLOW", res.stdout)

        gpt512 = self.tmp / "gpt512.img"
        make_gpt_image(gpt512, [(GUID_LINUX_FS, 40, 80)], sector=512, total_sectors=128)
        res = subprocess.run([str(self.guard), "--allow-file", "--sector-size", "512", str(gpt512)],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

        mbr_max = self.tmp / "mbr-max.img"
        make_gpt_image(mbr_max, [(GUID_LINUX_FS, 15, 30)], mbr_mode="protective-max")
        res = subprocess.run([str(self.guard), "--allow-file", str(mbr_max)],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

        stale_free = self.tmp / "stale-free.img"
        make_gpt_image(stale_free, [(GUID_LINUX_FS, 15, 30)], part_payloads=[(40, 32, b"NXSB")])
        res = subprocess.run([str(self.guard), "--allow-file", str(stale_free)],
                             capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)

        cases = [
            ("apfs.img", dict(parts=[(GUID_APFS, 10, 30)])),
            ("hfs.img", dict(parts=[(GUID_HFS, 10, 30)])),
            ("unknown.img", dict(parts=[(GUID_UNKNOWN, 10, 30)])),
            ("empty.img", dict(parts=[])),
            ("corrupt-bak.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], corrupt_backup=True)),
            ("nxsb-in-part.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], part_payloads=[(10, 32, b"NXSB")])),
            ("hfs-in-part.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], part_payloads=[(10, 1024, b"H+")])),
            ("overlap.img", dict(parts=[(GUID_EFI, 10, 20), (GUID_LINUX_FS, 20, 30)])),
            ("mbr-no-sig.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], mbr_mode="no-sig")),
            ("mbr-non-prot.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], mbr_mode="non-protective")),
            ("mbr-hybrid.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], mbr_mode="hybrid")),
            ("shared-array.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], pri_ent_lba=2, bak_ent_lba=2)),
            ("pri-arr-in-usable.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], pri_ent_lba=6, first_usable_override=6)),
            ("bak-arr-in-usable.img", dict(parts=[(GUID_LINUX_FS, 10, 30)], bak_ent_lba=50, last_usable_override=55)),
        ]
        for name, kwargs in cases:
            with self.subTest(case=name):
                p = self.tmp / name
                make_gpt_image(p, **kwargs)
                res = subprocess.run([str(self.guard), "--allow-file", str(p)],
                                     capture_output=True, text=True)
                self.assertNotEqual(res.returncode, 0, f"{name} should be refused")

    def test_art_keeper_continuous_multi_save_rejects_disallowed_subcounter_and_hash(self):
        for scenario in ("c2_change", "hash_change"):
            with self.subTest(scenario=scenario):
                base = self.tmp / f"multi-{scenario}"
                base.mkdir()
                store = base / "store"
                sep = base / "sep"
                sep.mkdir()
                init_der = base / "init.der"
                h1 = hashlib.sha1(b"im4m-a").digest()
                h2 = hashlib.sha1(b"im4m-b").digest()
                init_der.write_bytes(make_art_der(40000, c0=500, c1=100, c2=200, c3=300, im4m_hash=h1))
                subprocess.check_call([str(self.keeper), "bootstrap", "--allow-volatile",
                                       "--expect-hash", h1.hex(), str(store), str(init_der)])

                (sep / "arts-save-status").write_text(
                    "pending=0 stored=0 overflow=0 last_valid=0 last_exported=0 "
                    "last_raw_len=0 last_der_len=0 requests=0 faults=0 "
                    "reply_attempted=0 reply_sent=0 aborted=0 reply_ret=0\n"
                )
                (sep / "arts-save-reject").write_text("")

                sock_path = base / "notify.sock"
                srv = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
                srv.bind(str(sock_path))
                srv.settimeout(5.0)
                try:
                    env = {
                        "ART_SEP": str(sep),
                        "NOTIFY_SOCKET": str(sock_path),
                        "PATH": "/usr/bin:/bin",
                    }
                    proc = subprocess.Popen(
                        [str(self.keeper), "serve", "--allow-volatile", str(store), "2"],
                        env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                    )
                    ready_msg, _ = srv.recvfrom(64)
                    self.assertEqual(ready_msg, b"READY=1")

                    cur_live = subprocess.run(
                        [str(self.keeper), "current", "--allow-volatile",
                         "--expect-hash", h1.hex(), str(store)],
                        capture_output=True, text=True, check=True,
                    )
                    self.assertEqual(Path(cur_live.stdout.strip()).name, "art-40000.der")

                    der1 = make_art_der(40001, c0=501, c1=40001, c2=200, c3=300, im4m_hash=h1)
                    self._write_save_state(sep, der1, req=1)
                    deadline = time.monotonic() + 5.0
                    while time.monotonic() < deadline:
                        if (sep / "arts-save-reject").read_text().strip() == "saved 1":
                            break
                        time.sleep(0.02)
                    self.assertEqual((sep / "arts-save-reject").read_text().strip(), "saved 1")
                    self.assertEqual((store / "state").read_text().strip(), "acked 40001 1")

                    if scenario == "c2_change":
                        der2 = make_art_der(40002, c0=501, c1=40001, c2=201, c3=300, im4m_hash=h1)
                    else:
                        der2 = make_art_der(40002, c0=501, c1=40002, c2=200, c3=300, im4m_hash=h2)
                    self.assertEqual(len(der2), len(der1))
                    self._write_save_state(sep, der2, req=2)

                    out, err = proc.communicate(timeout=10)
                    self.assertNotEqual(proc.returncode, 0, f"bad SAVE #2 was accepted: stdout={out}")
                    if scenario == "c2_change":
                        self.assertIn("subcounter 0xc2 may not move", err)
                    else:
                        self.assertIn("ticket hash changed", err)
                    self.assertEqual((sep / "arts-save-reject").read_text().strip(), "")
                    self.assertFalse((store / "art-40002.der").exists())
                finally:
                    srv.close()

    def test_art_keeper_4096_boundary_canonical_der_and_tag0(self):
        base = self.tmp / "bounds"
        base.mkdir()
        store = base / "store"
        sep = base / "sep"
        sep.mkdir()

        tok4096 = make_art_exact_len(40000, 4096, c0=10, c1=40000, c2=30, c3=40)
        self.assertEqual(len(tok4096), 4096)
        init4096 = base / "init4096.der"
        init4096.write_bytes(tok4096)
        subprocess.check_call([str(self.keeper), "bootstrap", "--allow-volatile", str(store), str(init4096)])
        cur = subprocess.run([str(self.keeper), "current", "--allow-volatile", str(store)],
                             capture_output=True, text=True, check=True)
        self.assertEqual(Path(cur.stdout.strip()).name, "art-40000.der")

        tok4096_next = make_art_exact_len(40001, 4096, c0=10, c1=40001, c2=30, c3=40)
        self.assertEqual(len(tok4096_next), 4096)
        self._write_save_state(sep, tok4096_next, req=1)
        env = {"ART_SEP": str(sep), "ART_ALLOW": "c1 c3", "PATH": "/usr/bin:/bin"}
        res = subprocess.run([str(self.keeper), "serve", "--allow-volatile", str(store), "1"],
                             env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, res.stderr)
        cur2 = subprocess.run([str(self.keeper), "current", "--allow-volatile", str(store)],
                              capture_output=True, text=True, check=True)
        self.assertEqual(Path(cur2.stdout.strip()).name, "art-40001.der")

        tok4097 = make_art_exact_len(40002, 4097, c0=10, c1=40002, c2=30, c3=40)
        self.assertEqual(len(tok4097), 4097)
        bad_init = base / "init4097.der"
        bad_init.write_bytes(tok4097)
        res = subprocess.run([str(self.keeper), "bootstrap", "--allow-volatile", str(base / "s4097"), str(bad_init)],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)

        self._write_save_state(sep, tok4097, req=2)
        res = subprocess.run([str(self.keeper), "serve", "--allow-volatile", str(store), "1"],
                             env=env, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(res.returncode, 0)

        nonmin_main = base / "nonmin-main.der"
        nonmin_main.write_bytes(make_art_der(1, raw_main_bytes=b"\x00\x01"))
        res = subprocess.run([str(self.keeper), "bootstrap", "--allow-volatile", str(base / "s-nm1"), str(nonmin_main)],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)

        nonmin_sub = base / "nonmin-sub.der"
        nonmin_sub.write_bytes(make_art_der(1, subcounters=[(0xc0, b"\x00\x01")]))
        res = subprocess.run([str(self.keeper), "bootstrap", "--allow-volatile", str(base / "s-nm2"), str(nonmin_sub)],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)

        store0 = base / "store-tag0"
        sep0 = base / "sep-tag0"
        sep0.mkdir()
        init0 = base / "init-tag0.der"
        init0.write_bytes(make_art_der(10, subcounters=[(0x00, der_uint_bytes(1)), (0xc1, der_uint_bytes(2))]))
        subprocess.check_call([str(self.keeper), "bootstrap", "--allow-volatile", str(store0), str(init0)])
        bad_tag0 = make_art_der(11, subcounters=[(0x00, der_uint_bytes(2)), (0xc1, der_uint_bytes(2))])
        self._write_save_state(sep0, bad_tag0, req=1)
        res = subprocess.run([str(self.keeper), "serve", "--allow-volatile", str(store0), "1"],
                             env={"ART_SEP": str(sep0), "ART_ALLOW": "c1", "PATH": "/usr/bin:/bin"},
                             capture_output=True, text=True, timeout=10)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("subcounter 0x00", res.stderr)

        if Path("/dev/shm").is_dir() and os.access("/dev/shm", os.W_OK):
            with tempfile.TemporaryDirectory(dir="/dev/shm") as shm_td:
                shm_store = Path(shm_td) / "store"
                res = subprocess.run([str(self.keeper), "bootstrap", str(shm_store), str(init0)],
                                     capture_output=True, text=True)
                self.assertNotEqual(res.returncode, 0)
                self.assertIn("volatile", res.stderr)

    def test_art_keeper_recovery_rollback_guard_and_sigterm_drain(self):
        base = self.tmp / "recovery"
        base.mkdir()
        store = base / "store"
        sep = base / "sep"
        sep.mkdir()

        d40000 = make_art_der(40000, c0=500, c1=100, c2=200, c3=300)
        d40001 = make_art_der(40001, c0=500, c1=40001, c2=200, c3=300)
        f40000 = base / "d40000.der"
        f40000.write_bytes(d40000)

        subprocess.check_call([str(self.keeper), "bootstrap", "--allow-volatile", str(store), str(f40000)])

        res = subprocess.run([str(self.keeper), "bootstrap", "--allow-volatile", str(store), str(f40000)],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)

        orphan_40001 = make_art_der(40001, c0=500, c1=100, c2=200, c3=40001)
        (store / "art-40001.der").write_bytes(orphan_40001)
        os.chmod(store / "art-40001.der", 0o600)

        self._write_save_state(sep, d40001, req=1)
        env = {"ART_SEP": str(sep), "ART_ALLOW": "c1 c3", "PATH": "/usr/bin:/bin"}
        subprocess.check_call([str(self.keeper), "serve", "--allow-volatile", str(store), "1"], env=env)
        self.assertEqual((store / "art-40001.der").read_bytes(), d40001)

        (store / "state").unlink()
        res = subprocess.run([str(self.keeper), "bootstrap", "--allow-volatile", str(store), str(f40000)],
                             capture_output=True, text=True)
        self.assertNotEqual(res.returncode, 0)
        self.assertIn("refusing to roll back", res.stderr)

        store_interrupted = base / "store-interrupted"
        store_interrupted.mkdir(mode=0o700)
        os.chmod(store_interrupted, 0o700)
        (store_interrupted / "art-40000.der").write_bytes(d40000)
        os.chmod(store_interrupted / "art-40000.der", 0o600)
        subprocess.check_call([str(self.keeper), "bootstrap", "--allow-volatile",
                               str(store_interrupted), str(f40000)])

        (store / "state").write_text("answering 40001 1\n")
        os.chmod(store / "state", 0o600)
        stale_tmp = store / ".state.tmp.99999.1"
        stale_tmp.write_text("stale")
        self._write_save_state(sep, d40001, req=1)
        res = subprocess.run([str(self.keeper), "serve", "--allow-volatile", str(store), "1"],
                             env=env, capture_output=True, text=True, timeout=10)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("SAVED-RECOVERED", res.stdout)
        self.assertEqual((sep / "arts-save-reject").read_text().strip(), "saved 1")
        self.assertEqual((store / "state").read_text().strip(), "acked 40001 1")
        self.assertFalse(stale_tmp.exists())

        for flag in ("overflow", "aborted"):
            self._write_save_state(sep, d40001, req=2, **{flag: 1})
            res = subprocess.run([str(self.keeper), "serve", "--allow-volatile", str(store), "1"],
                                 env=env, capture_output=True, text=True, timeout=10)
            self.assertNotEqual(res.returncode, 0)
            self.assertEqual((sep / "arts-save-reject").read_text().strip(), "")

        (sep / "arts-save-status").write_text(
            "pending=0 stored=0 overflow=0 last_valid=0 last_exported=0 "
            "last_raw_len=0 last_der_len=0 requests=1 faults=0 "
            "reply_attempted=0 reply_sent=1 aborted=0 reply_ret=0\n"
        )
        proc = subprocess.Popen(
            [str(self.keeper), "serve", "--allow-volatile", str(store), "0"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        line = proc.stdout.readline()
        self.assertIn("READY", line)
        proc.send_signal(signal.SIGTERM)
        out, err = proc.communicate(timeout=5)
        self.assertEqual(proc.returncode, 0, err)

    def test_art_keeper_production_ioctl_poll_idle_after_ack(self):
        """Production /dev/sep-a9 ioctl+poll backend must sleep (not spin) after answering a SAVE."""
        base = self.tmp / "prod-poll"
        base.mkdir()
        store = base / "store"
        h = hashlib.sha1(b"im4m-poll").digest()
        d0 = make_art_der(40000, c0=500, c1=100, c2=200, c3=300, im4m_hash=h)
        d1 = make_art_der(40001, c0=500, c1=40001, c2=200, c3=300, im4m_hash=h)
        f0 = base / "d0.der"
        f1 = base / "d1.der"
        f0.write_bytes(d0)
        f1.write_bytes(d1)
        stats = base / "stats.txt"

        subprocess.check_call([str(self.keeper_prod), "bootstrap", "--allow-volatile",
                               "--expect-hash", h.hex(), str(store), str(f0)])
        env = {
            "ART_SEP_DEV": "/dev/null",
            "ART_ALLOW": "c1 c3",
            "MOCK_SAVE_DER": str(f1),
            "MOCK_STATS_FILE": str(stats),
            "PATH": "/usr/bin:/bin",
        }
        proc = subprocess.Popen(
            [str(self.keeper_poll_test), "serve", "--allow-volatile", str(store), "0"],
            env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if (store / "state").read_text().strip() == "acked 40001 1":
                    break
                time.sleep(0.02)
            self.assertEqual((store / "state").read_text().strip(), "acked 40001 1")
            # Stay idle for 400 ms after acknowledgement to verify poll() sleeps instead of spinning.
            time.sleep(0.4)
            proc.send_signal(signal.SIGTERM)
            out, err = proc.communicate(timeout=5)
            self.assertEqual(proc.returncode, 0, f"stdout={out}\nstderr={err}")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()

        text = stats.read_text(encoding="utf-8")
        kv = dict(tok.split("=", 1) for tok in text.strip().split())
        self.assertEqual(int(kv["replied"]), 1)
        self.assertGreaterEqual(int(kv["poll"]), 1)
        self.assertLessEqual(int(kv["status"]), 10, f"idle poll spun unexpectedly: {text}")
        self.assertEqual((store / "art-40001.der").read_bytes(), d1)


if __name__ == "__main__":
    unittest.main()
