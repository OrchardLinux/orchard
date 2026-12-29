// SPDX-License-Identifier: GPL-2.0-only
/*
 * Fail-closed GPT/APFS/HFS+ guard for Orchard no-iOS Touch ID.
 *
 * Verifies that the target whole block device (typically /dev/asp0n1) has an
 * exclusively protective MBR at LBA 0, valid and mutually consistent primary
 * and backup GPT headers with independent entry arrays strictly outside the
 * usable LBA range, at least one partition, ONLY allowlisted Linux/EFI
 * partition type GUIDs (explicitly rejecting APFS, HFS+, CoreStorage, Apple
 * Boot, and any unknown type), non-overlapping usable ranges, and no APFS
 * ("NXSB") or HFS+ ("H+"/"HX") superblock inside any active partition.
 * Unallocated free space is intentionally not scanned because `sfdisk --delete`
 * leaves old filesystem bytes behind.
 *
 * Default mode exits 0 only when the disk is verified Linux-only; exit 1 on
 * any refusal or I/O error. With --mode-detect, exits 0 for Linux-only,
 * exits 2 for a verified dual-boot layout (valid Apple APFS with NXSB
 * superblock + qualifying Linux storage partition, no HFS+/CoreStorage/unknown
 * types), and exits 1 on any refusal or I/O error.
 *
 * Usage: noios-guard [--mode-detect] [--allow-file] [--sector-size N] <block-device>
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/fs.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/sysmacros.h>
#include <unistd.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef uint64_t u64;

struct guid {
	u8 b[16];
};

/* Little-endian mixed-endian GPT GUID encoding (RFC 4122 / UEFI spec). */
#define GUID(a, b, c, d0, d1, e0, e1, e2, e3, e4, e5) {{ \
	(u8)((a) & 0xff), (u8)(((a) >> 8) & 0xff), \
	(u8)(((a) >> 16) & 0xff), (u8)(((a) >> 24) & 0xff), \
	(u8)((b) & 0xff), (u8)(((b) >> 8) & 0xff), \
	(u8)((c) & 0xff), (u8)(((c) >> 8) & 0xff), \
	(d0), (d1), (e0), (e1), (e2), (e3), (e4), (e5) }}

static const struct {
	const char *name;
	bool is_linux_storage;
	struct guid guid;
} allowed_types[] = {
	{ "EFI System",       false, GUID(0xC12A7328, 0xF81F, 0x11D2, 0xBA, 0x4B, 0x00, 0xA0, 0xC9, 0x3E, 0xC9, 0x3B) },
	{ "XBOOTLDR",         false, GUID(0xBC13C2FF, 0x59E6, 0x4262, 0xA3, 0x52, 0xB2, 0x75, 0xFD, 0x6F, 0x71, 0x72) },
	{ "Linux data",       true,  GUID(0x0FC63DAF, 0x8483, 0x4772, 0x8E, 0x79, 0x3D, 0x69, 0xD8, 0x47, 0x7D, 0xE4) },
	{ "Linux arm64 root", true,  GUID(0xB921B045, 0x1DF0, 0x41C3, 0xAF, 0x44, 0x4C, 0x6F, 0x28, 0x0D, 0x3F, 0xAE) },
	{ "Linux swap",       true,  GUID(0x0657FD6D, 0xA4AB, 0x43C4, 0x84, 0xE5, 0x09, 0x33, 0xC8, 0x4B, 0x4F, 0x4F) },
	{ "Linux home",       true,  GUID(0x933AC7E1, 0x2EB4, 0x4F13, 0xB8, 0x44, 0x0E, 0x14, 0xE2, 0xAE, 0xF9, 0x15) },
	{ "Linux var",        true,  GUID(0x4D21B016, 0xB534, 0x45C2, 0xA9, 0xFB, 0x5C, 0x16, 0xE0, 0x91, 0xFD, 0x2D) },
	{ "Linux LVM",        true,  GUID(0xE6D6D379, 0xF507, 0x44C2, 0xA2, 0x3C, 0x23, 0x8F, 0x2A, 0x3D, 0xF9, 0x28) },
	{ "Linux LUKS",       true,  GUID(0xCA7D7CCB, 0x63ED, 0x4C53, 0x86, 0x1C, 0x17, 0x42, 0x53, 0x60, 0x59, 0xCC) },
};

static const struct {
	const char *name;
	struct guid guid;
} apple_types[] = {
	{ "Apple APFS",        GUID(0x7C3457EF, 0x0000, 0x11AA, 0xAA, 0x11, 0x00, 0x30, 0x65, 0x43, 0xEC, 0xAC) },
	{ "Apple HFS+",        GUID(0x48465300, 0x0000, 0x11AA, 0xAA, 0x11, 0x00, 0x30, 0x65, 0x43, 0xEC, 0xAC) },
	{ "Apple Boot",        GUID(0x426F6F74, 0x0000, 0x11AA, 0xAA, 0x11, 0x00, 0x30, 0x65, 0x43, 0xEC, 0xAC) },
	{ "Apple CoreStorage", GUID(0x53746F72, 0x6167, 0x11AA, 0xAA, 0x11, 0x00, 0x30, 0x65, 0x43, 0xEC, 0xAC) },
};

static u32 le32(const u8 *p)
{
	return (u32)p[0] | ((u32)p[1] << 8) | ((u32)p[2] << 16) | ((u32)p[3] << 24);
}

static u64 le64(const u8 *p)
{
	return (u64)le32(p) | ((u64)le32(p + 4) << 32);
}

static u32 crc32_ieee(const u8 *buf, size_t len)
{
	u32 crc = 0xffffffffU;

	for (size_t i = 0; i < len; i++) {
		crc ^= buf[i];
		for (int b = 0; b < 8; b++)
			crc = (crc >> 1) ^ (0xedb88320U & -(crc & 1U));
	}
	return ~crc;
}

static int pread_full(int fd, void *buf, size_t len, off_t off)
{
	u8 *p = buf;

	while (len) {
		ssize_t n = pread(fd, p, len, off);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			return -1;
		}
		if (n == 0)
			return -1;
		p += n;
		off += n;
		len -= (size_t)n;
	}
	return 0;
}

static bool is_all_zero(const u8 *p, size_t n)
{
	for (size_t i = 0; i < n; i++)
		if (p[i])
			return false;
	return true;
}

/*
 * Require an exclusively protective MBR at LBA 0 (UEFI spec / Linux efi.c):
 * valid 0x55AA signature, exactly one non-zero entry with boot_indicator=0x00,
 * type=0xEE, start_lba=1, size_lba>=1, and the other three entries all zero.
 */
static int verify_protective_mbr(const u8 *mbr, u64 total_lbas)
{
	int found = 0;

	if (mbr[510] != 0x55 || mbr[511] != 0xAA) {
		fprintf(stderr, "REFUSE: LBA 0 missing MBR 0x55AA signature\n");
		return -1;
	}

	for (int i = 0; i < 4; i++) {
		const u8 *e = mbr + 446 + i * 16;
		u32 start_lba, size_lba;

		if (is_all_zero(e, 16))
			continue;
		if (e[0] != 0x00 || e[4] != 0xEE) {
			fprintf(stderr,
				"REFUSE: LBA 0 has non-protective MBR entry %d (boot=%#x type=%#x)\n",
				i + 1, e[0], e[4]);
			return -1;
		}
		start_lba = le32(e + 8);
		size_lba = le32(e + 12);
		if (start_lba != 1 || size_lba == 0) {
			fprintf(stderr,
				"REFUSE: LBA 0 protective MBR entry %d has invalid range (start=%u size=%u)\n",
				i + 1, start_lba, size_lba);
			return -1;
		}
		if (size_lba != 0xFFFFFFFFU &&
		    total_lbas - 1 <= 0xFFFFFFFFULL && size_lba > total_lbas - 1) {
			fprintf(stderr,
				"REFUSE: LBA 0 protective MBR size %u exceeds disk LBAs %llu\n",
				size_lba, (unsigned long long)(total_lbas - 1));
			return -1;
		}
		found++;
	}

	if (found != 1) {
		fprintf(stderr, "REFUSE: LBA 0 must have exactly one protective MBR entry (found %d)\n",
			found);
		return -1;
	}
	return 0;
}

static int verify_whole_block_device(const struct stat *st)
{
	char dev_path[128], part_path[128];
	struct stat dst, pst;

	snprintf(dev_path, sizeof(dev_path), "/sys/dev/block/%u:%u",
		 major(st->st_rdev), minor(st->st_rdev));
	if (lstat(dev_path, &dst) < 0) {
		fprintf(stderr, "REFUSE: cannot verify block device in sysfs (%s): %s\n",
			dev_path, strerror(errno));
		return -1;
	}
	snprintf(part_path, sizeof(part_path), "/sys/dev/block/%u:%u/partition",
		 major(st->st_rdev), minor(st->st_rdev));
	if (lstat(part_path, &pst) == 0) {
		fprintf(stderr, "REFUSE: target is a partition, not a whole block device\n");
		return -1;
	}
	if (errno != ENOENT) {
		fprintf(stderr, "REFUSE: cannot verify whole-disk identity (%s): %s\n",
			part_path, strerror(errno));
		return -1;
	}
	return 0;
}

struct gpt_hdr {
	u32 hdr_size;
	u64 my_lba;
	u64 alt_lba;
	u64 first_usable;
	u64 last_usable;
	u8 disk_guid[16];
	u64 part_lba;
	u32 num_parts;
	u32 part_size;
	u32 part_crc;
};

static int parse_gpt_header(const u8 *sec, u32 sec_size, u64 expected_lba,
			    struct gpt_hdr *out, const char *which)
{
	u8 copy[512];
	u32 rev, hdr_size, want_crc, got_crc;

	if (memcmp(sec, "EFI PART", 8) != 0) {
		fprintf(stderr, "REFUSE: %s GPT missing EFI PART signature\n", which);
		return -1;
	}
	rev = le32(sec + 8);
	if (rev != 0x00010000U) {
		fprintf(stderr, "REFUSE: %s GPT unsupported revision %#x\n", which, rev);
		return -1;
	}
	hdr_size = le32(sec + 12);
	if (hdr_size < 92 || hdr_size > sec_size || hdr_size > sizeof(copy)) {
		fprintf(stderr, "REFUSE: %s GPT invalid header size %u\n", which, hdr_size);
		return -1;
	}
	want_crc = le32(sec + 16);
	memcpy(copy, sec, hdr_size);
	memset(copy + 16, 0, 4);
	got_crc = crc32_ieee(copy, hdr_size);
	if (got_crc != want_crc) {
		fprintf(stderr, "REFUSE: %s GPT header CRC mismatch (%#x != %#x)\n",
			which, got_crc, want_crc);
		return -1;
	}
	out->hdr_size = hdr_size;
	out->my_lba = le64(sec + 24);
	out->alt_lba = le64(sec + 32);
	out->first_usable = le64(sec + 40);
	out->last_usable = le64(sec + 48);
	memcpy(out->disk_guid, sec + 56, 16);
	out->part_lba = le64(sec + 72);
	out->num_parts = le32(sec + 80);
	out->part_size = le32(sec + 84);
	out->part_crc = le32(sec + 88);

	if (out->my_lba != expected_lba) {
		fprintf(stderr, "REFUSE: %s GPT my_lba=%llu expected %llu\n",
			which, (unsigned long long)out->my_lba,
			(unsigned long long)expected_lba);
		return -1;
	}
	if (out->part_size < 128 || out->part_size > 1024 ||
	    (out->part_size & (out->part_size - 1)) != 0 ||
	    out->num_parts == 0 || out->num_parts > 4096) {
		fprintf(stderr, "REFUSE: %s GPT invalid partition array geometry (%u x %u)\n",
			which, out->num_parts, out->part_size);
		return -1;
	}
	return 0;
}

static const char *match_apple_guid(const u8 g[16])
{
	for (size_t i = 0; i < sizeof(apple_types) / sizeof(apple_types[0]); i++)
		if (!memcmp(g, apple_types[i].guid.b, 16))
			return apple_types[i].name;
	return NULL;
}

static const char *match_allowed_guid(const u8 g[16], bool *is_linux_storage)
{
	if (is_linux_storage)
		*is_linux_storage = false;
	for (size_t i = 0; i < sizeof(allowed_types) / sizeof(allowed_types[0]); i++)
		if (!memcmp(g, allowed_types[i].guid.b, 16)) {
			if (is_linux_storage)
				*is_linux_storage = allowed_types[i].is_linux_storage;
			return allowed_types[i].name;
		}
	return NULL;
}

struct span {
	u64 first;
	u64 last;
};

static int cmp_span(const void *a, const void *b)
{
	const struct span *x = a, *y = b;

	if (x->first < y->first)
		return -1;
	if (x->first > y->first)
		return 1;
	return 0;
}

static void usage(const char *argv0)
{
	fprintf(stderr, "usage: %s [--mode-detect] [--allow-file] [--sector-size N] <block-device>\n", argv0);
}

int main(int argc, char **argv)
{
	bool allow_file = false;
	bool mode_detect = false;
	u32 sec_size = 0;
	const char *path = NULL;
	int fd = -1, rc = 1;
	u64 total_bytes = 0, total_lbas, last_lba, ent_sectors;
	u8 *sec_mbr = NULL, *sec_pri = NULL, *sec_bak = NULL;
	u8 *arr_pri = NULL, *arr_bak = NULL;
	struct gpt_hdr pri, bak;
	struct stat st;
	size_t arr_bytes;
	struct span *spans = NULL;
	size_t active = 0, apfs_parts = 0, linux_parts = 0;

	for (int i = 1; i < argc; i++) {
		if (!strcmp(argv[i], "--allow-file")) {
			allow_file = true;
		} else if (!strcmp(argv[i], "--mode-detect")) {
			mode_detect = true;
		} else if (!strcmp(argv[i], "--sector-size") && i + 1 < argc) {
			char *end = NULL;
			unsigned long v;

			errno = 0;
			v = strtoul(argv[++i], &end, 0);
			if (errno || !end || *end || v == 0 || v > UINT32_MAX) {
				fprintf(stderr, "REFUSE: invalid --sector-size value\n");
				return 1;
			}
			sec_size = (u32)v;
		} else if (!path && argv[i][0] != '-') {
			path = argv[i];
		} else {
			usage(argv[0]);
			return 1;
		}
	}
	if (!path) {
		usage(argv[0]);
		return 1;
	}

	fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) {
		fprintf(stderr, "REFUSE: cannot open %s: %s\n", path, strerror(errno));
		return 1;
	}
	if (fstat(fd, &st) < 0) {
		fprintf(stderr, "REFUSE: fstat %s failed: %s\n", path, strerror(errno));
		goto out;
	}
	if (S_ISBLK(st.st_mode)) {
		int ss = 0;

		if (verify_whole_block_device(&st) < 0)
			goto out;
		if (ioctl(fd, BLKGETSIZE64, &total_bytes) < 0) {
			fprintf(stderr, "REFUSE: BLKGETSIZE64 failed: %s\n", strerror(errno));
			goto out;
		}
		if (!sec_size) {
			if (ioctl(fd, BLKSSZGET, &ss) < 0 || ss <= 0) {
				fprintf(stderr, "REFUSE: BLKSSZGET failed: %s\n", strerror(errno));
				goto out;
			}
			sec_size = (u32)ss;
		}
	} else if (allow_file && S_ISREG(st.st_mode)) {
		if (st.st_size < 0) {
			fprintf(stderr, "REFUSE: negative file size\n");
			goto out;
		}
		total_bytes = (u64)st.st_size;
		if (!sec_size)
			sec_size = 4096;
	} else if (S_ISREG(st.st_mode)) {
		fprintf(stderr, "REFUSE: %s is a regular file (pass --allow-file only for offline image tests)\n",
			path);
		goto out;
	} else {
		fprintf(stderr, "REFUSE: %s is not a whole block device\n", path);
		goto out;
	}

	if (sec_size != 512 && sec_size != 4096) {
		fprintf(stderr, "REFUSE: unsupported sector size %u\n", sec_size);
		goto out;
	}
	if (total_bytes < (u64)sec_size * 64 || (total_bytes % sec_size) != 0 ||
	    total_bytes > (u64)INT64_MAX) {
		fprintf(stderr, "REFUSE: disk size %llu not aligned, out of range, or too small\n",
			(unsigned long long)total_bytes);
		goto out;
	}
	total_lbas = total_bytes / sec_size;
	last_lba = total_lbas - 1;

	sec_mbr = malloc(sec_size);
	sec_pri = malloc(sec_size);
	sec_bak = malloc(sec_size);
	if (!sec_mbr || !sec_pri || !sec_bak) {
		fprintf(stderr, "REFUSE: out of memory\n");
		goto out;
	}
	if (pread_full(fd, sec_mbr, sec_size, 0) < 0 ||
	    pread_full(fd, sec_pri, sec_size, (off_t)sec_size) < 0 ||
	    pread_full(fd, sec_bak, sec_size, (off_t)(last_lba * sec_size)) < 0) {
		fprintf(stderr, "REFUSE: failed to read MBR or primary/backup GPT headers\n");
		goto out;
	}
	if (verify_protective_mbr(sec_mbr, total_lbas) < 0)
		goto out;
	if (parse_gpt_header(sec_pri, sec_size, 1, &pri, "primary") < 0 ||
	    parse_gpt_header(sec_bak, sec_size, last_lba, &bak, "backup") < 0)
		goto out;

	if (pri.alt_lba != last_lba || bak.alt_lba != 1 ||
	    pri.first_usable != bak.first_usable ||
	    pri.last_usable != bak.last_usable ||
	    pri.num_parts != bak.num_parts ||
	    pri.part_size != bak.part_size ||
	    pri.part_crc != bak.part_crc ||
	    memcmp(pri.disk_guid, bak.disk_guid, 16) != 0) {
		fprintf(stderr, "REFUSE: primary and backup GPT headers disagree\n");
		goto out;
	}
	if (pri.first_usable < 2 || pri.last_usable >= last_lba ||
	    pri.first_usable > pri.last_usable) {
		fprintf(stderr, "REFUSE: invalid GPT usable LBA range\n");
		goto out;
	}

	arr_bytes = (size_t)pri.num_parts * pri.part_size;
	ent_sectors = ((u64)arr_bytes + sec_size - 1) / sec_size;
	/*
	 * Require independent primary and backup entry arrays strictly outside
	 * usable space on their respective sides (subtraction-based bounds).
	 */
	if (pri.part_lba < 2 || pri.first_usable <= pri.part_lba ||
	    pri.first_usable - pri.part_lba < ent_sectors ||
	    bak.part_lba <= pri.last_usable || last_lba <= bak.part_lba ||
	    last_lba - bak.part_lba < ent_sectors) {
		fprintf(stderr, "REFUSE: GPT partition arrays overlap usable space, headers, or each other\n");
		goto out;
	}

	arr_pri = malloc(arr_bytes);
	arr_bak = malloc(arr_bytes);
	spans = calloc(pri.num_parts, sizeof(*spans));
	if (!arr_pri || !arr_bak || !spans) {
		fprintf(stderr, "REFUSE: out of memory\n");
		goto out;
	}
	if (pread_full(fd, arr_pri, arr_bytes, (off_t)(pri.part_lba * sec_size)) < 0 ||
	    pread_full(fd, arr_bak, arr_bytes, (off_t)(bak.part_lba * sec_size)) < 0) {
		fprintf(stderr, "REFUSE: failed to read GPT partition arrays\n");
		goto out;
	}
	if (crc32_ieee(arr_pri, arr_bytes) != pri.part_crc ||
	    crc32_ieee(arr_bak, arr_bytes) != bak.part_crc ||
	    memcmp(arr_pri, arr_bak, arr_bytes) != 0) {
		fprintf(stderr, "REFUSE: GPT partition array CRC or primary/backup mismatch\n");
		goto out;
	}

	for (u32 i = 0; i < pri.num_parts; i++) {
		const u8 *e = arr_pri + (size_t)i * pri.part_size;
		u64 first, last, psectors;
		const char *apple, *allowed = NULL;
		bool is_apfs = false, is_linux_storage = false;
		u8 head[4096];
		size_t to_read;

		if (is_all_zero(e, 16))
			continue;
		apple = match_apple_guid(e);
		if (apple) {
			if (!mode_detect || strcmp(apple, "Apple APFS") != 0) {
				fprintf(stderr, "REFUSE: partition %u has Apple type '%s' (iOS/iPadOS present)\n",
					i + 1, apple);
				goto out;
			}
			is_apfs = true;
		} else {
			allowed = match_allowed_guid(e, &is_linux_storage);
			if (!allowed) {
				fprintf(stderr, "REFUSE: partition %u has non-allowlisted GPT type GUID\n",
					i + 1);
				goto out;
			}
		}
		first = le64(e + 32);
		last = le64(e + 40);
		if (first < pri.first_usable || last > pri.last_usable || first > last) {
			fprintf(stderr, "REFUSE: partition %u LBA range %llu..%llu out of usable bounds\n",
				i + 1, (unsigned long long)first, (unsigned long long)last);
			goto out;
		}
		memset(head, 0, sizeof(head));
		psectors = last - first + 1;
		if (psectors >= sizeof(head) / sec_size)
			to_read = sizeof(head);
		else
			to_read = (size_t)(psectors * sec_size);
		if (pread_full(fd, head, to_read, (off_t)(first * sec_size)) < 0) {
			fprintf(stderr, "REFUSE: failed to read header of partition %u\n", i + 1);
			goto out;
		}
		if (is_apfs) {
			if (to_read < 36 || memcmp(head + 32, "NXSB", 4) != 0) {
				fprintf(stderr, "REFUSE: APFS partition %u lacks valid NXSB superblock\n",
					i + 1);
				goto out;
			}
			apfs_parts++;
		} else {
			/* Check active Linux partition header for hidden APFS/HFS+ superblock. */
			if (to_read >= 36 && !memcmp(head + 32, "NXSB", 4)) {
				fprintf(stderr, "REFUSE: partition %u (%s) contains APFS NXSB superblock\n",
					i + 1, allowed);
				goto out;
			}
			if (to_read >= 1026 &&
			    (!memcmp(head + 1024, "H+", 2) || !memcmp(head + 1024, "HX", 2))) {
				fprintf(stderr, "REFUSE: partition %u (%s) contains HFS+ superblock\n",
					i + 1, allowed);
				goto out;
			}
			if (is_linux_storage)
				linux_parts++;
		}
		spans[active++] = (struct span){ .first = first, .last = last };
	}

	if (active == 0) {
		fprintf(stderr, "REFUSE: GPT has zero partitions (no installed Linux system)\n");
		goto out;
	}
	qsort(spans, active, sizeof(*spans), cmp_span);
	for (size_t i = 1; i < active; i++) {
		if (spans[i].first <= spans[i - 1].last) {
			fprintf(stderr, "REFUSE: overlapping GPT partitions detected\n");
			goto out;
		}
	}

	if (mode_detect && apfs_parts > 0) {
		if (linux_parts == 0) {
			fprintf(stderr, "REFUSE: Apple APFS present without any qualifying Linux storage partition\n");
			goto out;
		}
		printf("DUALBOOT: Apple APFS (%zu) + Linux (%zu) GPT verified on %s (sector=%u)\n",
		       apfs_parts, linux_parts, path, sec_size);
		rc = 2;
	} else {
		printf("ALLOW: Linux-only GPT verified on %s (%zu partition%s, sector=%u)\n",
		       path, active, active == 1 ? "" : "s", sec_size);
		rc = 0;
	}

out:
	free(spans);
	free(arr_bak);
	free(arr_pri);
	free(sec_bak);
	free(sec_pri);
	free(sec_mbr);
	if (fd >= 0)
		close(fd);
	return rc;
}
