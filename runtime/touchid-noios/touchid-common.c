/* SPDX-License-Identifier: MIT */
/*
 * Shared crypto (SHA-256, SHA-1), OBIO biometrics container, private directory
 * enforcement, atomic file writes, and /dev/sep-bio helpers.
 */
#define _GNU_SOURCE
#include "touchid-common.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/random.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

static inline uint32_t rotr32(uint32_t x, unsigned int n)
{
	return (x >> n) | (x << (32U - n));
}

static inline uint32_t rotl32(uint32_t x, unsigned int n)
{
	return (x << n) | (x >> (32U - n));
}

static inline uint32_t rd_be32(const uint8_t *p)
{
	return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
	       ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static inline void wr_be32(uint8_t *p, uint32_t v)
{
	p[0] = (uint8_t)((v >> 24) & 0xffU);
	p[1] = (uint8_t)((v >> 16) & 0xffU);
	p[2] = (uint8_t)((v >> 8) & 0xffU);
	p[3] = (uint8_t)(v & 0xffU);
}

static inline void wr_be64(uint8_t *p, uint64_t v)
{
	wr_be32(p, (uint32_t)(v >> 32));
	wr_be32(p + 4, (uint32_t)(v & 0xffffffffU));
}

void touchid_wipe(void *ptr, size_t len)
{
	if (!ptr || len == 0)
		return;
	volatile uint8_t *p = (volatile uint8_t *)ptr;
	while (len--)
		*p++ = 0;
}

bool ct_memeq(const uint8_t *a, const uint8_t *b, size_t len)
{
	uint8_t diff = 0;
	for (size_t i = 0; i < len; i++)
		diff |= (uint8_t)(a[i] ^ b[i]);
	return diff == 0;
}

void hex_encode_lower(const uint8_t *in, size_t len, char *out)
{
	static const char hex[] = "0123456789abcdef";
	for (size_t i = 0; i < len; i++) {
		out[i * 2]     = hex[in[i] >> 4];
		out[i * 2 + 1] = hex[in[i] & 0x0fU];
	}
	out[len * 2] = '\0';
}

/* ---------- SHA-256 (FIPS 180-4) ---------- */

static const uint32_t SHA256_K[64] = {
	0x428a2f98U, 0x71374491U, 0xb5c0fbcfU, 0xe9b5dba5U,
	0x3956c25bU, 0x59f111f1U, 0x923f82a4U, 0xab1c5ed5U,
	0xd807aa98U, 0x12835b01U, 0x243185beU, 0x550c7dc3U,
	0x72be5d74U, 0x80deb1feU, 0x9bdc06a7U, 0xc19bf174U,
	0xe49b69c1U, 0xefbe4786U, 0x0fc19dc6U, 0x240ca1ccU,
	0x2de92c6fU, 0x4a7484aaU, 0x5cb0a9dcU, 0x76f988daU,
	0x983e5152U, 0xa831c66dU, 0xb00327c8U, 0xbf597fc7U,
	0xc6e00bf3U, 0xd5a79147U, 0x06ca6351U, 0x14292967U,
	0x27b70a85U, 0x2e1b2138U, 0x4d2c6dfcU, 0x53380d13U,
	0x650a7354U, 0x766a0abbU, 0x81c2c92eU, 0x92722c85U,
	0xa2bfe8a1U, 0xa81a664bU, 0xc24b8b70U, 0xc76c51a3U,
	0xd192e819U, 0xd6990624U, 0xf40e3585U, 0x106aa070U,
	0x19a4c116U, 0x1e376c08U, 0x2748774cU, 0x34b0bcb5U,
	0x391c0cb3U, 0x4ed8aa4aU, 0x5b9cca4fU, 0x682e6ff3U,
	0x748f82eeU, 0x78a5636fU, 0x84c87814U, 0x8cc70208U,
	0x90befffaU, 0xa4506cebU, 0xbef9a3f7U, 0xc67178f2U
};

static void sha256_transform(uint32_t state[8], const uint8_t block[64])
{
	uint32_t w[64];
	for (int i = 0; i < 16; i++)
		w[i] = rd_be32(block + (size_t)i * 4U);
	for (int i = 16; i < 64; i++) {
		uint32_t s0 = rotr32(w[i - 15], 7) ^ rotr32(w[i - 15], 18) ^ (w[i - 15] >> 3);
		uint32_t s1 = rotr32(w[i - 2], 17) ^ rotr32(w[i - 2], 19) ^ (w[i - 2] >> 10);
		w[i] = w[i - 16] + s0 + w[i - 7] + s1;
	}

	uint32_t a = state[0], b = state[1], c = state[2], d = state[3];
	uint32_t e = state[4], f = state[5], g = state[6], h = state[7];

	for (int i = 0; i < 64; i++) {
		uint32_t S1 = rotr32(e, 6) ^ rotr32(e, 11) ^ rotr32(e, 25);
		uint32_t ch = (e & f) ^ ((~e) & g);
		uint32_t t1 = h + S1 + ch + SHA256_K[i] + w[i];
		uint32_t S0 = rotr32(a, 2) ^ rotr32(a, 13) ^ rotr32(a, 22);
		uint32_t maj = (a & b) ^ (a & c) ^ (b & c);
		uint32_t t2 = S0 + maj;

		h = g; g = f; f = e; e = d + t1;
		d = c; c = b; b = a; a = t1 + t2;
	}

	state[0] += a; state[1] += b; state[2] += c; state[3] += d;
	state[4] += e; state[5] += f; state[6] += g; state[7] += h;
	touchid_wipe(w, sizeof(w));
}

void sha256_init(struct sha256_ctx *ctx)
{
	ctx->state[0] = 0x6a09e667U;
	ctx->state[1] = 0xbb67ae85U;
	ctx->state[2] = 0x3c6ef372U;
	ctx->state[3] = 0xa54ff53aU;
	ctx->state[4] = 0x510e527fU;
	ctx->state[5] = 0x9b05688cU;
	ctx->state[6] = 0x1f83d9abU;
	ctx->state[7] = 0x5be0cd19U;
	ctx->count = 0;
}

void sha256_update(struct sha256_ctx *ctx, const uint8_t *data, size_t len)
{
	size_t idx = (size_t)(ctx->count & 63U);
	ctx->count += len;

	if (idx > 0 && idx + len >= 64U) {
		size_t take = 64U - idx;
		memcpy(ctx->buf + idx, data, take);
		sha256_transform(ctx->state, ctx->buf);
		data += take;
		len -= take;
		idx = 0;
	}
	while (len >= 64U) {
		sha256_transform(ctx->state, data);
		data += 64U;
		len -= 64U;
	}
	if (len > 0)
		memcpy(ctx->buf + idx, data, len);
}

void sha256_final(struct sha256_ctx *ctx, uint8_t out[32])
{
	uint64_t bitlen = ctx->count * 8ULL;
	size_t idx = (size_t)(ctx->count & 63U);
	ctx->buf[idx++] = 0x80U;
	if (idx > 56U) {
		memset(ctx->buf + idx, 0, 64U - idx);
		sha256_transform(ctx->state, ctx->buf);
		idx = 0;
	}
	memset(ctx->buf + idx, 0, 56U - idx);
	wr_be64(ctx->buf + 56, bitlen);
	sha256_transform(ctx->state, ctx->buf);
	for (int i = 0; i < 8; i++)
		wr_be32(out + (size_t)i * 4U, ctx->state[i]);
	touchid_wipe(ctx, sizeof(*ctx));
}

void sha256_buf(const uint8_t *data, size_t len, uint8_t out[32])
{
	struct sha256_ctx ctx;
	sha256_init(&ctx);
	if (len > 0)
		sha256_update(&ctx, data, len);
	sha256_final(&ctx, out);
}

/* ---------- SHA-1 (FIPS 180-4) ---------- */

static void sha1_transform(uint32_t state[5], const uint8_t block[64])
{
	uint32_t w[80];
	for (int i = 0; i < 16; i++)
		w[i] = rd_be32(block + (size_t)i * 4U);
	for (int i = 16; i < 80; i++)
		w[i] = rotl32(w[i - 3] ^ w[i - 8] ^ w[i - 14] ^ w[i - 16], 1);

	uint32_t a = state[0], b = state[1], c = state[2], d = state[3], e = state[4];
	for (int i = 0; i < 80; i++) {
		uint32_t f, k;
		if (i < 20) {
			f = (b & c) | ((~b) & d);
			k = 0x5a827999U;
		} else if (i < 40) {
			f = b ^ c ^ d;
			k = 0x6ed9eba1U;
		} else if (i < 60) {
			f = (b & c) | (b & d) | (c & d);
			k = 0x8f1bbcdcU;
		} else {
			f = b ^ c ^ d;
			k = 0xca62c1d6U;
		}
		uint32_t tmp = rotl32(a, 5) + f + e + k + w[i];
		e = d; d = c; c = rotl32(b, 30); b = a; a = tmp;
	}
	state[0] += a; state[1] += b; state[2] += c; state[3] += d; state[4] += e;
}

void sha1_buf(const uint8_t *data, size_t len, uint8_t out[20])
{
	uint32_t state[5] = {
		0x67452301U, 0xefcdab89U, 0x98badcfeU, 0x10325476U, 0xc3d2e1f0U
	};
	uint64_t bitlen = (uint64_t)len * 8ULL;
	size_t off = 0;
	while (len - off >= 64U) {
		sha1_transform(state, data + off);
		off += 64U;
	}
	uint8_t tail[64];
	size_t rem = len - off;
	if (rem > 0)
		memcpy(tail, data + off, rem);
	tail[rem++] = 0x80U;
	if (rem > 56U) {
		memset(tail + rem, 0, 64U - rem);
		sha1_transform(state, tail);
		rem = 0;
	}
	memset(tail + rem, 0, 56U - rem);
	wr_be64(tail + 56, bitlen);
	sha1_transform(state, tail);
	for (int i = 0; i < 5; i++)
		wr_be32(out + (size_t)i * 4U, state[i]);
}

/* ---------- OBIO biometrics container ---------- */

int obio_pack(const uint8_t *ids, size_t ids_len,
	      const uint8_t *blob, size_t blob_len,
	      uint8_t **out, size_t *out_len,
	      char *err, size_t err_cap)
{
	if (ids_len != TOUCHID_IDS_SIZE) {
		snprintf(err, err_cap, "unexpected identities length %zu", ids_len);
		return -1;
	}
	uint32_t count = rd_le32(ids);
	if (count == 0 || count > TOUCHID_MAX_IDENTITIES) {
		snprintf(err, err_cap, "unexpected identity count %u", count);
		return -1;
	}
	if (blob_len < TOUCHID_BLOB_MIN || blob_len > TOUCHID_BLOB_MAX) {
		snprintf(err, err_cap, "unexpected catacomb length %zu", blob_len);
		return -1;
	}
	if (memcmp(blob, "LTFC", 4) != 0) {
		snprintf(err, err_cap, "unexpected catacomb magic");
		return -1;
	}

	size_t total = OBIO_HDR_SIZE + ids_len + blob_len;
	uint8_t *buf = malloc(total);
	if (!buf) {
		snprintf(err, err_cap, "out of memory packing biometrics");
		return -1;
	}

	memcpy(buf, OBIO_MAGIC, 4);
	wr_le32(buf + 4, OBIO_VERSION);
	wr_le32(buf + 8, (uint32_t)ids_len);
	wr_le32(buf + 12, (uint32_t)blob_len);

	struct sha256_ctx ctx;
	sha256_init(&ctx);
	sha256_update(&ctx, buf, 16);
	sha256_update(&ctx, ids, ids_len);
	sha256_update(&ctx, blob, blob_len);
	sha256_final(&ctx, buf + 16);

	memcpy(buf + OBIO_HDR_SIZE, ids, ids_len);
	memcpy(buf + OBIO_HDR_SIZE + ids_len, blob, blob_len);

	*out = buf;
	*out_len = total;
	return 0;
}

int obio_unpack(const uint8_t *data, size_t len,
		uint8_t ids_out[TOUCHID_IDS_SIZE],
		uint8_t **blob_out, size_t *blob_len,
		char *err, size_t err_cap)
{
	if (len < OBIO_HDR_SIZE) {
		snprintf(err, err_cap, "biometrics container shorter than header");
		return -1;
	}
	uint32_t ver = rd_le32(data + 4);
	uint32_t ids_len = rd_le32(data + 8);
	uint32_t blen = rd_le32(data + 12);
	if (memcmp(data, OBIO_MAGIC, 4) != 0 || ver != OBIO_VERSION) {
		snprintf(err, err_cap, "unsupported biometrics container (v%u)", ver);
		return -1;
	}
	if (ids_len != TOUCHID_IDS_SIZE || blen < TOUCHID_BLOB_MIN || blen > TOUCHID_BLOB_MAX) {
		snprintf(err, err_cap, "invalid biometrics lengths (ids=%u, blob=%u)", ids_len, blen);
		return -1;
	}
	if (len != OBIO_HDR_SIZE + (size_t)ids_len + (size_t)blen) {
		snprintf(err, err_cap, "biometrics container length mismatch");
		return -1;
	}

	const uint8_t *ids = data + OBIO_HDR_SIZE;
	const uint8_t *blob = data + OBIO_HDR_SIZE + ids_len;

	uint8_t calc[32];
	struct sha256_ctx ctx;
	sha256_init(&ctx);
	sha256_update(&ctx, data, 16);
	sha256_update(&ctx, ids, ids_len);
	sha256_update(&ctx, blob, blen);
	sha256_final(&ctx, calc);

	if (!ct_memeq(calc, data + 16, 32)) {
		snprintf(err, err_cap, "biometrics container SHA-256 mismatch");
		return -1;
	}

	uint32_t count = rd_le32(ids);
	if (count == 0 || count > TOUCHID_MAX_IDENTITIES) {
		snprintf(err, err_cap, "invalid identity count %u", count);
		return -1;
	}
	if (memcmp(blob, "LTFC", 4) != 0) {
		snprintf(err, err_cap, "unexpected catacomb magic");
		return -1;
	}

	uint8_t *bcopy = malloc(blen);
	if (!bcopy) {
		snprintf(err, err_cap, "out of memory unpacking biometrics");
		return -1;
	}
	memcpy(ids_out, ids, TOUCHID_IDS_SIZE);
	memcpy(bcopy, blob, blen);
	*blob_out = bcopy;
	*blob_len = blen;
	return 0;
}

/* ---------- Clock & sleep ---------- */

uint64_t monotonic_ms(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_MONOTONIC, &ts) != 0)
		return 0;
	return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)(ts.tv_nsec / 1000000L);
}

void sleep_ms(unsigned int ms)
{
	struct timespec req;
	req.tv_sec = (time_t)(ms / 1000U);
	req.tv_nsec = (long)(ms % 1000U) * 1000000L;
	while (nanosleep(&req, &req) != 0 && errno == EINTR)
		;
}

/* ---------- Private directory & atomic file helpers ---------- */

int open_private_dir(const char *path, char *err, size_t err_cap)
{
	int dfd = open(path, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
	if (dfd < 0) {
		snprintf(err, err_cap, "cannot open private dir %s: %s", path, strerror(errno));
		return -1;
	}
	struct stat st;
	if (fstat(dfd, &st) != 0) {
		snprintf(err, err_cap, "fstat %s failed: %s", path, strerror(errno));
		close(dfd);
		return -1;
	}
	if (!S_ISDIR(st.st_mode)) {
		snprintf(err, err_cap, "%s is not a directory", path);
		close(dfd);
		return -1;
	}
	if (st.st_uid != geteuid()) {
		snprintf(err, err_cap, "%s owner uid %u != euid %u",
			 path, (unsigned)st.st_uid, (unsigned)geteuid());
		close(dfd);
		return -1;
	}
	if ((st.st_mode & 0077) != 0) {
		snprintf(err, err_cap, "%s has insecure permissions %04o (require 0700)",
			 path, (unsigned)(st.st_mode & 0777));
		close(dfd);
		return -1;
	}
	return dfd;
}

uint8_t *touchid_grow_buf(uint8_t *old_buf, size_t old_len, size_t new_cap)
{
	uint8_t *nb = malloc(new_cap);
	if (!nb)
		return NULL;
	if (old_buf && old_len > 0)
		memcpy(nb, old_buf, old_len);
	if (old_buf) {
		touchid_wipe(old_buf, old_len);
		free(old_buf);
	}
	return nb;
}

static int read_fd_exact_bounded(int fd, const char *label, size_t max_size,
				 uint8_t **out, size_t *out_len,
				 char *err, size_t err_cap)
{
	size_t cap = 4096;
	struct stat st;
	if (fstat(fd, &st) == 0 && st.st_size > 0) {
		if ((uint64_t)st.st_size > (uint64_t)max_size) {
			snprintf(err, err_cap, "%s exceeds max size (%zu bytes)", label, max_size);
			return -1;
		}
		cap = (size_t)st.st_size;
	}
	uint8_t *buf = malloc(cap + 1U);
	if (!buf) {
		snprintf(err, err_cap, "out of memory reading %s", label);
		return -1;
	}
	size_t len = 0;
	for (;;) {
		if (len == cap) {
			/* Probe one extra byte so exact-sized files finish without reallocating. */
			uint8_t extra;
			ssize_t r;
			do {
				r = read(fd, &extra, 1);
			} while (r < 0 && errno == EINTR);
			if (r < 0) {
				touchid_wipe(buf, len);
				free(buf);
				snprintf(err, err_cap, "read %s failed: %s", label, strerror(errno));
				return -1;
			}
			if (r == 0)
				break;
			if (cap >= max_size) {
				touchid_wipe(&extra, 1);
				touchid_wipe(buf, len);
				free(buf);
				snprintf(err, err_cap, "%s exceeds max size (%zu bytes)", label, max_size);
				return -1;
			}
			size_t ncap = cap * 2U;
			if (ncap < cap || ncap > max_size)
				ncap = max_size;
			uint8_t *nb = touchid_grow_buf(buf, len, ncap + 1U);
			if (!nb) {
				touchid_wipe(&extra, 1);
				touchid_wipe(buf, len);
				free(buf);
				snprintf(err, err_cap, "out of memory reading %s", label);
				return -1;
			}
			buf = nb;
			cap = ncap;
			buf[len++] = extra;
			touchid_wipe(&extra, 1);
			continue;
		}
		ssize_t n = read(fd, buf + len, cap - len);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			touchid_wipe(buf, len);
			free(buf);
			snprintf(err, err_cap, "read %s failed: %s", label, strerror(errno));
			return -1;
		}
		if (n == 0)
			break;
		len += (size_t)n;
	}
	if (len == 0) {
		free(buf);
		snprintf(err, err_cap, "asset %s is empty", label);
		return -1;
	}
	buf[len] = '\0';
	*out = buf;
	*out_len = len;
	return 0;
}

int read_private_file_at(int dfd, const char *name, const char *label,
			 size_t max_size, uint8_t **out, size_t *out_len,
			 char *err, size_t err_cap)
{
	int fd = openat(dfd, name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) {
		snprintf(err, err_cap, "missing or unreadable private asset %s: %s",
			 label, strerror(errno));
		return -1;
	}
	struct stat st;
	if (fstat(fd, &st) != 0) {
		snprintf(err, err_cap, "fstat private asset %s failed: %s", label, strerror(errno));
		close(fd);
		return -1;
	}
	if (!S_ISREG(st.st_mode)) {
		snprintf(err, err_cap, "private asset %s is not a regular file", label);
		close(fd);
		return -1;
	}
	if (st.st_uid != geteuid()) {
		snprintf(err, err_cap, "private asset %s owner uid %u != euid %u",
			 label, (unsigned)st.st_uid, (unsigned)geteuid());
		close(fd);
		return -1;
	}
	if ((st.st_mode & 0077) != 0) {
		snprintf(err, err_cap, "private asset %s has insecure permissions %04o (require 0600)",
			 label, (unsigned)(st.st_mode & 0777));
		close(fd);
		return -1;
	}
	if (st.st_size <= 0) {
		snprintf(err, err_cap, "private asset %s is empty", label);
		close(fd);
		return -1;
	}
	int rc = read_fd_exact_bounded(fd, label, max_size, out, out_len, err, err_cap);
	close(fd);
	return rc;
}

int read_regular_file(const char *path, bool require_root,
		      size_t max_size, uint8_t **out, size_t *out_len,
		      char *err, size_t err_cap)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) {
		snprintf(err, err_cap, "missing or unreadable asset %s: %s", path, strerror(errno));
		return -1;
	}
	struct stat st;
	if (fstat(fd, &st) != 0) {
		snprintf(err, err_cap, "fstat %s failed: %s", path, strerror(errno));
		close(fd);
		return -1;
	}
	if (!S_ISREG(st.st_mode)) {
		snprintf(err, err_cap, "asset %s is not a regular file", path);
		close(fd);
		return -1;
	}
	if (require_root && st.st_uid != 0) {
		snprintf(err, err_cap, "asset %s must be owned by root", path);
		close(fd);
		return -1;
	}
	if (st.st_size <= 0) {
		snprintf(err, err_cap, "asset %s is empty", path);
		close(fd);
		return -1;
	}
	int rc = read_fd_exact_bounded(fd, path, max_size, out, out_len, err, err_cap);
	close(fd);
	return rc;
}

int touchid_random_hex(char out[13])
{
	uint8_t r[6];
	size_t got = 0;
	while (got < sizeof(r)) {
		ssize_t n = getrandom(r + got, sizeof(r) - got, 0);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			return -1;
		}
		got += (size_t)n;
	}
	hex_encode_lower(r, sizeof(r), out);
	return 0;
}

int write_new_private_at(int dfd, const char *name,
			 const uint8_t *data, size_t len,
			 char *err, size_t err_cap)
{
	int fd = openat(dfd, name, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
	if (fd < 0) {
		snprintf(err, err_cap, "openat %s failed: %s", name, strerror(errno));
		return -1;
	}
	size_t written = 0;
	while (written < len) {
		ssize_t n = write(fd, data + written, len - written);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			snprintf(err, err_cap, "write %s failed: %s", name, strerror(errno));
			close(fd);
			unlinkat(dfd, name, 0);
			return -1;
		}
		if (n == 0) {
			snprintf(err, err_cap, "short write on %s", name);
			close(fd);
			unlinkat(dfd, name, 0);
			return -1;
		}
		written += (size_t)n;
	}
	if (fsync(fd) != 0) {
		snprintf(err, err_cap, "fsync %s failed: %s", name, strerror(errno));
		close(fd);
		unlinkat(dfd, name, 0);
		return -1;
	}
	if (close(fd) != 0) {
		snprintf(err, err_cap, "close %s failed: %s", name, strerror(errno));
		unlinkat(dfd, name, 0);
		return -1;
	}
	return 0;
}

static int atomic_publish_private_at(int dfd, const char *name,
				     const uint8_t *data, size_t len,
				     bool allow_replace,
				     char *err, size_t err_cap)
{
	char suf[13];
	if (touchid_random_hex(suf) != 0) {
		snprintf(err, err_cap, "getrandom failed: %s", strerror(errno));
		return -1;
	}
	char tmp[256];
	int tn = snprintf(tmp, sizeof(tmp), ".%s.tmp.%ld.%s", name, (long)getpid(), suf);
	if (tn < 0 || (size_t)tn >= sizeof(tmp)) {
		snprintf(err, err_cap, "temp filename too long for %s", name);
		return -1;
	}
	if (write_new_private_at(dfd, tmp, data, len, err, err_cap) != 0)
		return -1;

	if (allow_replace) {
		if (renameat(dfd, tmp, dfd, name) != 0) {
			snprintf(err, err_cap, "renameat %s -> %s failed: %s", tmp, name, strerror(errno));
			unlinkat(dfd, tmp, 0);
			return -1;
		}
	} else {
		/* linkat() never overwrites an existing target (fails with EEXIST). */
		if (linkat(dfd, tmp, dfd, name, 0) != 0) {
			int e = errno;
			snprintf(err, err_cap, "create %s failed (refusing overwrite): %s",
				 name, strerror(e));
			unlinkat(dfd, tmp, 0);
			errno = e;
			return -1;
		}
		if (unlinkat(dfd, tmp, 0) != 0 && errno != ENOENT) {
			snprintf(err, err_cap, "unlink temp %s failed: %s", tmp, strerror(errno));
			return -1;
		}
	}
	if (fsync(dfd) != 0) {
		snprintf(err, err_cap, "fsync dir after %s failed: %s", name, strerror(errno));
		return -1;
	}
	return 0;
}

int atomic_write_private_at(int dfd, const char *name,
			    const uint8_t *data, size_t len,
			    char *err, size_t err_cap)
{
	return atomic_publish_private_at(dfd, name, data, len, true, err, err_cap);
}

int atomic_create_private_at(int dfd, const char *name,
			     const uint8_t *data, size_t len,
			     char *err, size_t err_cap)
{
	return atomic_publish_private_at(dfd, name, data, len, false, err, err_cap);
}

void cleanup_stale_tmps_at(int dfd, const char *const *prefixes, size_t n_prefixes)
{
	int dupfd = fcntl(dfd, F_DUPFD_CLOEXEC, 0);
	if (dupfd < 0)
		return;
	DIR *dir = fdopendir(dupfd);
	if (!dir) {
		close(dupfd);
		return;
	}
	rewinddir(dir);
	struct dirent *ent;
	while ((ent = readdir(dir)) != NULL) {
		for (size_t i = 0; i < n_prefixes; i++) {
			size_t plen = strlen(prefixes[i]);
			if (strncmp(ent->d_name, prefixes[i], plen) == 0) {
				unlinkat(dfd, ent->d_name, 0);
				break;
			}
		}
	}
	closedir(dir);
}

int unlink_if_exists_at(int dfd, const char *name, char *err, size_t err_cap)
{
	if (unlinkat(dfd, name, 0) == 0 || errno == ENOENT)
		return 0;
	snprintf(err, err_cap, "unlink %s failed: %s", name, strerror(errno));
	return -1;
}

int exists_nofollow_at(int dfd, const char *name, char *err, size_t err_cap)
{
	struct stat st;
	if (fstatat(dfd, name, &st, AT_SYMLINK_NOFOLLOW) == 0)
		return 1;
	if (errno == ENOENT)
		return 0;
	snprintf(err, err_cap, "stat %s failed: %s", name, strerror(errno));
	return -1;
}

int open_sep_bio_retry(const char *dev_path, uint64_t deadline_ms,
		       char *err, size_t err_cap)
{
	for (;;) {
		int fd = open(dev_path, O_RDWR | O_CLOEXEC | O_NOFOLLOW);
		if (fd < 0) {
			if (errno == EINTR)
				continue;
			if (errno == EBUSY && monotonic_ms() < deadline_ms) {
				sleep_ms(250);
				continue;
			}
			snprintf(err, err_cap, "open %s failed: %s", dev_path, strerror(errno));
			return -1;
		}
		struct stat st;
		if (fstat(fd, &st) != 0 || !S_ISCHR(st.st_mode)) {
			snprintf(err, err_cap, "%s is not a character device", dev_path);
			close(fd);
			return -1;
		}
		return fd;
	}
}

int ioctl_retry_ebusy(int fd, unsigned long req, void *arg, uint64_t deadline_ms)
{
	for (;;) {
		if (ioctl(fd, req, arg) == 0)
			return 0;
		/* Never retry EINTR: kernel returns -EINTR only after submission. */
		if (errno == EBUSY && monotonic_ms() < deadline_ms) {
			sleep_ms(250);
			continue;
		}
		return -1;
	}
}

/* ---------- Self-test ---------- */

int xart_store_save_at(int state_dfd, int ctrl_fd, size_t *out_len,
		       char *err, size_t err_cap)
{
	struct sep_a9_blob_uapi arg;
	uint8_t *buf = NULL;
	int rc = -1;
	int lock_fd = openat(state_dfd, ".xart.lock",
			     O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);

	if (lock_fd < 0) {
		snprintf(err, err_cap, "open .xart.lock failed: %s", strerror(errno));
		return -1;
	}
	while (flock(lock_fd, LOCK_EX) != 0) {
		if (errno == EINTR)
			continue;
		snprintf(err, err_cap, "flock .xart.lock failed: %s", strerror(errno));
		goto out;
	}
	buf = calloc(1, SEP_A9_XART_STORE_MAX);
	if (!buf) {
		snprintf(err, err_cap, "out of memory allocating the xART store buffer");
		goto out;
	}
	memset(&arg, 0, sizeof(arg));
	arg.length = SEP_A9_XART_STORE_MAX;
	arg.data = (uint64_t)(uintptr_t)buf;
	if (ioctl(ctrl_fd, SEP_A9_XART_STORE_SAVE, &arg) != 0) {
		snprintf(err, err_cap, "SEP_A9_XART_STORE_SAVE failed: %s", strerror(errno));
		goto out;
	}
	if (arg.length < 4U || arg.length > SEP_A9_XART_STORE_MAX ||
	    memcmp(buf, "XAS1", 4) != 0) {
		snprintf(err, err_cap, "unexpected xART store export (len=%u)", arg.length);
		goto out;
	}
	if (atomic_write_private_at(state_dfd, TOUCHID_XART_STORE_NAME, buf, arg.length,
				    err, err_cap) != 0)
		goto out;
	if (fsync(state_dfd) != 0) {
		snprintf(err, err_cap, "fsync state dir failed: %s", strerror(errno));
		goto out;
	}
	if (out_len)
		*out_len = arg.length;
	rc = 0;
out:
	if (buf) {
		touchid_wipe(buf, SEP_A9_XART_STORE_MAX);
		free(buf);
	}
	close(lock_fd);
	return rc;
}

int touchid_common_self_test(void)
{
	uint8_t d256[32], d1[20];
	char hex256[65], hex1[41];

	/* NIST FIPS 180-4 test vectors: "abc" and "" */
	sha256_buf((const uint8_t *)"abc", 3, d256);
	hex_encode_lower(d256, 32, hex256);
	if (strcmp(hex256, "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad") != 0)
		return -1;
	sha256_buf((const uint8_t *)"", 0, d256);
	hex_encode_lower(d256, 32, hex256);
	if (strcmp(hex256, "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855") != 0)
		return -1;

	sha1_buf((const uint8_t *)"abc", 3, d1);
	hex_encode_lower(d1, 20, hex1);
	if (strcmp(hex1, "a9993e364706816aba3e25717850c26c9cd0d89d") != 0)
		return -1;
	sha1_buf((const uint8_t *)"", 0, d1);
	hex_encode_lower(d1, 20, hex1);
	if (strcmp(hex1, "da39a3ee5e6b4b0d3255bfef95601890afd80709") != 0)
		return -1;

	/* OBIO pack / unpack / tamper */
	uint8_t ids[TOUCHID_IDS_SIZE];
	memset(ids, 0, sizeof(ids));
	wr_le32(ids, 1);
	uint8_t blob[84];
	memcpy(blob, "LTFC", 4);
	for (size_t i = 4; i < sizeof(blob); i++)
		blob[i] = (uint8_t)i;

	uint8_t *packed = NULL;
	size_t packed_len = 0;
	char err[256];
	if (obio_pack(ids, sizeof(ids), blob, sizeof(blob), &packed, &packed_len, err, sizeof(err)) != 0)
		return -1;

	uint8_t u_ids[TOUCHID_IDS_SIZE];
	uint8_t *u_blob = NULL;
	size_t u_blob_len = 0;
	if (obio_unpack(packed, packed_len, u_ids, &u_blob, &u_blob_len, err, sizeof(err)) != 0) {
		free(packed);
		return -1;
	}
	bool ok = (memcmp(u_ids, ids, sizeof(ids)) == 0 &&
		   u_blob_len == sizeof(blob) &&
		   memcmp(u_blob, blob, sizeof(blob)) == 0);
	free(u_blob);
	if (!ok) {
		free(packed);
		return -1;
	}

	/* Single-bit tamper must fail */
	packed[packed_len - 1] ^= 0x01U;
	u_blob = NULL;
	if (obio_unpack(packed, packed_len, u_ids, &u_blob, &u_blob_len, err, sizeof(err)) == 0) {
		free(u_blob);
		free(packed);
		return -1;
	}
	free(packed);
	return 0;
}
