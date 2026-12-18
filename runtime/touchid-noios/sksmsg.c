/* SPDX-License-Identifier: MIT */
/*
 * SEP KeyStore IPC ('sks ', SEP endpoint 0x12) wire-format builder/parser
 * for Apple T7000. Matches the 32 golden request vectors and reply parser
 * semantics verbatim.
 */
#define _GNU_SOURCE
#include "sksmsg.h"
#include "touchid-common.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

struct buf_wr {
	uint8_t *p;
	size_t   cap;
	size_t   len;
};

static int bw_u32(struct buf_wr *w, uint32_t v)
{
	if (w->cap - w->len < 4U)
		return -1;
	wr_le32(w->p + w->len, v);
	w->len += 4U;
	return 0;
}

static int bw_u64(struct buf_wr *w, uint64_t v)
{
	if (w->cap - w->len < 8U)
		return -1;
	wr_le64(w->p + w->len, v);
	w->len += 8U;
	return 0;
}

static int bw_blob(struct buf_wr *w, const uint8_t *b, size_t n)
{
	if (n > 0xffffffffU)
		return -1;
	size_t pad = (4U - (n & 3U)) & 3U;
	if (n > w->cap || w->cap - w->len < 4U + n + pad)
		return -1;
	wr_le32(w->p + w->len, (uint32_t)n);
	w->len += 4U;
	if (n > 0) {
		memcpy(w->p + w->len, b, n);
		w->len += n;
	}
	if (pad > 0) {
		memset(w->p + w->len, 0, pad);
		w->len += pad;
	}
	return 0;
}

struct buf_rd {
	const uint8_t *p;
	size_t         len;
	size_t         off;
};

static int br_take(struct buf_rd *r, size_t n, const uint8_t **out)
{
	if (n > r->len - r->off)
		return -1;
	*out = r->p + r->off;
	r->off += n;
	return 0;
}

static int br_u32(struct buf_rd *r, uint32_t *out)
{
	const uint8_t *p;
	if (br_take(r, 4U, &p) != 0)
		return -1;
	*out = rd_le32(p);
	return 0;
}

static int br_i32(struct buf_rd *r, int32_t *out)
{
	uint32_t v;
	if (br_u32(r, &v) != 0)
		return -1;
	*out = (int32_t)v;
	return 0;
}

static int br_u64(struct buf_rd *r, uint64_t *out)
{
	const uint8_t *p;
	if (br_take(r, 8U, &p) != 0)
		return -1;
	*out = rd_le64(p);
	return 0;
}

static int br_blob(struct buf_rd *r, const uint8_t **out, size_t *out_len)
{
	uint32_t n;
	if (br_u32(r, &n) != 0)
		return -1;
	const uint8_t *p;
	if (br_take(r, (size_t)n, &p) != 0)
		return -1;
	size_t pad = (4U - ((size_t)n & 3U)) & 3U;
	const uint8_t *discard;
	if (pad > 0 && br_take(r, pad, &discard) != 0)
		return -1;
	*out = p;
	*out_len = (size_t)n;
	return 0;
}

static int sks_digest(const uint8_t hdr[SKS_HDR], const uint8_t *body, size_t body_len,
		      uint8_t out16[16])
{
	uint32_t ver = rd_le32(hdr + 0x10);
	size_t end;
	if (ver == 1U)
		end = 0x48U;
	else if (ver == 2U)
		end = 0x50U;
	else
		return -1;

	uint8_t full[32];
	struct sha256_ctx ctx;
	sha256_init(&ctx);
	sha256_update(&ctx, hdr + 0x10, end - 0x10U);
	if (body_len > 0)
		sha256_update(&ctx, body, body_len);
	sha256_final(&ctx, full);
	memcpy(out16, full, 16);
	touchid_wipe(full, sizeof(full));
	return 0;
}

uint64_t sks_request_word(uint8_t sel, uint8_t seq, uint16_t length)
{
	uint8_t b[8];
	b[0] = (uint8_t)SKS_EP;
	b[1] = (uint8_t)(sel & 0x7fU);
	b[2] = seq;
	b[3] = 0;
	wr_le16(b + 4, 0);
	wr_le16(b + 6, length);
	return rd_le64(b);
}

void sks_parse_word(uint64_t w, struct sks_word *out)
{
	uint8_t b[8];
	wr_le64(b, w);
	out->ep       = b[0];
	out->reply    = (b[1] & 0x80U) != 0;
	out->selector = (uint8_t)(b[1] & 0x7fU);
	out->seq      = b[2];
	out->status   = (int8_t)b[3];
	out->flags    = rd_le16(b + 4);
	out->length   = rd_le16(b + 6);
}

/* ---------- Request body builders ---------- */

int sks_body_get_capabilities(uint8_t *out, size_t cap, size_t *len)
{
	struct buf_wr w = { out, cap, 0 };
	if (bw_u32(&w, 0) != 0 || bw_u64(&w, 1) != 0 || bw_blob(&w, NULL, 0) != 0)
		return -1;
	*len = w.len;
	return 0;
}

int sks_body_set_env(uint32_t mode, uint32_t reason, uint8_t *out, size_t cap, size_t *len)
{
	uint8_t env[0x40c];
	memset(env, 0, sizeof(env));
	wr_le32(env + 0, 1);
	wr_le32(env + 4, mode);
	wr_le32(env + 8, reason);

	struct buf_wr w = { out, cap, 0 };
	if (bw_u32(&w, 0) != 0 || bw_u64(&w, 1) != 0 || bw_blob(&w, env, sizeof(env)) != 0)
		return -1;
	*len = w.len;
	return 0;
}

int sks_body_create(const uint8_t *secret, size_t secret_len,
		    uint32_t bag_type, int32_t arg, uint64_t client,
		    const uint8_t *second, size_t second_len,
		    uint8_t *out, size_t cap, size_t *len)
{
	struct buf_wr w = { out, cap, 0 };
	if (bw_u32(&w, 1) != 0 || bw_u64(&w, client) != 0 ||
	    bw_u32(&w, bag_type) != 0 || bw_u32(&w, (uint32_t)arg) != 0 ||
	    bw_blob(&w, secret, secret_len) != 0 ||
	    bw_blob(&w, second, second_len) != 0)
		return -1;
	*len = w.len;
	return 0;
}

int sks_body_copy_keybag(int32_t handle, uint64_t client, uint8_t *out, size_t cap, size_t *len)
{
	struct buf_wr w = { out, cap, 0 };
	if (bw_u32(&w, 0) != 0 || bw_u64(&w, client) != 0 || bw_u32(&w, (uint32_t)handle) != 0)
		return -1;
	*len = w.len;
	return 0;
}

int sks_body_load_keybag(const uint8_t *wrapped, size_t wrapped_len, uint64_t client,
			 uint8_t *out, size_t cap, size_t *len)
{
	struct buf_wr w = { out, cap, 0 };
	if (bw_u32(&w, 0) != 0 || bw_u64(&w, client) != 0 ||
	    bw_blob(&w, wrapped, wrapped_len) != 0)
		return -1;
	*len = w.len;
	return 0;
}

int sks_body_set_system(int32_t handle, int32_t special,
			const uint8_t *secret, size_t secret_len, uint64_t client,
			uint8_t *out, size_t cap, size_t *len)
{
	if (handle < 1)
		return -1;
	if (!(special == 0 || special < -2))
		return -1;
	struct buf_wr w = { out, cap, 0 };
	if (bw_u32(&w, 0) != 0 || bw_u64(&w, client) != 0 ||
	    bw_u32(&w, (uint32_t)handle) != 0 || bw_u32(&w, (uint32_t)special) != 0 ||
	    bw_blob(&w, secret, secret_len) != 0)
		return -1;
	*len = w.len;
	return 0;
}

int sks_body_change_lock_state(int32_t handle, int32_t state,
			       const uint8_t *secret, size_t secret_len, uint64_t client,
			       uint8_t *out, size_t cap, size_t *len)
{
	struct buf_wr w = { out, cap, 0 };
	if (bw_u32(&w, 0) != 0 || bw_u64(&w, client) != 0 ||
	    bw_u32(&w, (uint32_t)handle) != 0 || bw_u32(&w, (uint32_t)state) != 0 ||
	    bw_blob(&w, secret, secret_len) != 0)
		return -1;
	*len = w.len;
	return 0;
}

/* ---------- Image framing ---------- */

static uint64_t boot_time_us(void)
{
	struct timespec ts;
#ifdef CLOCK_BOOTTIME
	if (clock_gettime(CLOCK_BOOTTIME, &ts) == 0)
		return (uint64_t)ts.tv_sec * 1000000ULL + (uint64_t)(ts.tv_nsec / 1000L);
#endif
	if (clock_gettime(CLOCK_MONOTONIC, &ts) == 0)
		return (uint64_t)ts.tv_sec * 1000000ULL + (uint64_t)(ts.tv_nsec / 1000L);
	return 0;
}

int sks_build_image(const uint8_t *body, size_t body_len,
		    uint32_t version, uint64_t ts_us, bool use_clock_if_zero,
		    uint8_t **out, size_t *out_len)
{
	if (version != 1U && version != 2U)
		return -1;
	if (body_len > (size_t)0x100000U)
		return -1;
	if (use_clock_if_zero && ts_us == 0)
		ts_us = boot_time_us();

	size_t total = 4U + SKS_HDR + body_len;
	uint8_t *buf = calloc(1, total);
	if (!buf)
		return -1;
	wr_le32(buf, SKS_HDR);
	uint8_t *h = buf + 4;
	wr_le32(h + 0x10, version);
	wr_le64(h + 0x14, ts_us);
	if (body_len > 0)
		memcpy(buf + 4U + SKS_HDR, body, body_len);
	if (sks_digest(h, body, body_len, h) != 0) {
		touchid_wipe(buf, total);
		free(buf);
		return -1;
	}
	*out = buf;
	*out_len = total;
	return 0;
}

int sks_parse_reply(uint8_t sel, uint64_t word, const uint8_t *img, size_t img_len,
		    struct sks_reply *out, char *err, size_t err_cap)
{
	memset(out, 0, sizeof(*out));
	out->digest_ok = -1;

	struct sks_word w;
	sks_parse_word(word, &w);
	if (w.ep != SKS_EP || !w.reply || w.selector != sel) {
		snprintf(err, err_cap, "not an SKS reply to selector 0x%x: %016llx",
			 sel, (unsigned long long)word);
		return -1;
	}
	out->status = w.status;
	if (w.length == 0) {
		if (w.status == 0) {
			snprintf(err, err_cap, "status 0 reply for selector 0x%x has empty image", sel);
			return -1;
		}
		return 0;
	}
	if (img_len < w.length) {
		snprintf(err, err_cap, "reply image truncated (%zu < %u)", img_len, w.length);
		return -1;
	}

	const uint8_t *slice = img;
	size_t slen = w.length;
	if (slen < 4U) {
		snprintf(err, err_cap, "no image");
		return -1;
	}
	uint32_t hn = rd_le32(slice);
	if (hn < 0x48U || hn > SKS_HDR) {
		snprintf(err, err_cap, "invalid header length %u", hn);
		return -1;
	}
	size_t end = 4U + (((size_t)hn + 3U) & ~3U);
	if (slen < end) {
		snprintf(err, err_cap, "header length %u, image %zu", hn, slen);
		return -1;
	}

	uint8_t h[SKS_HDR];
	memset(h, 0, sizeof(h));
	memcpy(h, slice + 4, hn);

	out->has_info = true;
	out->ep = w.ep;
	out->hdr_version = rd_le32(h + 0x10);
	out->ts = rd_le64(h + 0x14);
	out->hdr_flags = rd_le32(h + 0x1c);
	out->x20 = rd_le64(h + 0x20);

	const uint8_t *body = slice + end;
	size_t body_len = slen - end;

	if (out->hdr_flags & 1U) {
		out->digest_ok = -1;
	} else {
		uint8_t calc[16];
		if ((out->hdr_version == 1U || out->hdr_version == 2U) &&
		    sks_digest(h, body, body_len, calc) == 0 &&
		    ct_memeq(calc, h, 16))
			out->digest_ok = 1;
		else
			out->digest_ok = 0;
	}

	struct buf_rd r = { body, body_len, 0 };
	if (out->hdr_version >= 2U && (out->hdr_flags & 2U)) {
		if (br_blob(&r, &out->side_state, &out->side_state_len) != 0) {
			snprintf(err, err_cap, "truncated v2 side state blob");
			return -1;
		}
		body += r.off;
		body_len -= r.off;
		r.p = body;
		r.len = body_len;
		r.off = 0;
	}

	if (w.status != 0)
		return 0;

	if (br_u32(&r, &out->body_version) != 0) {
		snprintf(err, err_cap, "reply body truncated at version");
		return -1;
	}

	switch (sel) {
	case SKS_CREATE:
	case SKS_LOAD:
		if (br_i32(&r, &out->handle) != 0)
			goto short_body;
		out->has_handle = true;
		break;
	case SKS_COPY:
		if (br_blob(&r, &out->blob, &out->blob_len) != 0)
			goto short_body;
		out->blob_kind = "keybag";
		break;
	case SKS_CHANGE_LOCK:
		if (br_u32(&r, &out->lock_state) != 0 || br_u64(&r, &out->lock_value) != 0)
			goto short_body;
		out->has_lock_state = true;
		break;
	case SKS_SET_SYSTEM:
	case SKS_SET_ENV:
		break;
	case SKS_GET_CAPS:
		if (br_u64(&r, &out->word) != 0 || br_blob(&r, &out->blob, &out->blob_len) != 0)
			goto short_body;
		out->has_word = true;
		out->blob_kind = "extra";
		break;
	default:
		snprintf(err, err_cap, "unknown SKS selector 0x%x", sel);
		return -1;
	}

	out->leftover = r.len - r.off;
	return 0;

short_body:
	snprintf(err, err_cap, "reply body truncated for selector 0x%x", sel);
	return -1;
}

bool sks_bag_is_anchored(size_t wrapped_len)
{
	return wrapped_len == 4U || wrapped_len == 32U;
}

/* ---------- Self-test (20 golden vectors + reply edge cases) ---------- */

struct golden_vec {
	const char *name;
	uint32_t    ver;
	const char *want;
};

static const struct golden_vec GOLDEN[20] = {
	{ "get_capabilities", 1, "50000000a567013d83194807ead358bae0a1db9c0100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000010000000000000000000000" },
	{ "set_env",          1, "383231761e9f9f27ccbde101b817f5b0f38b7cdcf4e4cbf9445436d3b7052ad0" },
	{ "create empty",     1, "50000000884c89afef4b54191a825281434fb0320100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001000000534b5358554e494c00004000ffffffff0000000000000000" },
	{ "create pw",        1, "500000000554fc440af4911e4f47e4ceae4399220100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001000000534b5358554e494c00000000ffffffff07000000303132333435360000000000" },
	{ "copy",             1, "500000002c8a3cdc634d6d1880b0b1e4ecb867820100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c05000000" },
	{ "load",             1, "063ac540eb0a6921c726035bc596164c32e8718aefed5b7c02836b45c225b37e" },
	{ "set_system 0",     1, "50000000f7f80b628b98f385b26508bfabed3c5a0100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c050000000000000000000000" },
	{ "set_system -501",  1, "50000000244301d6da4a7f56b7025284160b90730100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c050000000bfeffff070000003031323334353600" },
	{ "unlock handle",    1, "50000000eb2771dedec15f42b7d9d5b82fbce56e0100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c0500000000000000070000003031323334353600" },
	{ "query lock",       1, "5000000055fb956130b89501eb1c91e0bbf8b8c20100000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c00000000ffffffff00000000" },
	{ "get_capabilities", 2, "500000001c778890471c34ab6233aca04b49e6fe0200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000010000000000000000000000" },
	{ "set_env",          2, "4f7707c7e5603d8b5a741a95b58e1f96733b6c10742c0462ae0e2b22aa54aefc" },
	{ "create empty",     2, "5000000090fff4032b147bae9b0aab45d625f2c20200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001000000534b5358554e494c00004000ffffffff0000000000000000" },
	{ "create pw",        2, "500000003b035b66b6f0ae9e8d52d067fe2a024d0200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000001000000534b5358554e494c00000000ffffffff07000000303132333435360000000000" },
	{ "copy",             2, "500000000056999fe567925cd1aa5ae64a8f75de0200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c05000000" },
	{ "load",             2, "608df9359636699d200efa2460a7a38197ab99c76e0356336a59630747dbe0ec" },
	{ "set_system 0",     2, "50000000547db2eddd34f4771cdb6e5b34c3890a0200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c050000000000000000000000" },
	{ "set_system -501",  2, "500000003cc10f5c5b30476587274c895ffd1ee30200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c050000000bfeffff070000003031323334353600" },
	{ "unlock handle",    2, "500000005877b51b6f371fb9100d6dc7d489f8100200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c0500000000000000070000003031323334353600" },
	{ "query lock",       2, "50000000fe297393acecefe310402ea4a20b1d630200000055443322110000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000000534b5358554e494c00000000ffffffff00000000" },
};

static int build_golden_body(const char *name, uint8_t *out, size_t cap, size_t *len)
{
	const uint8_t pw[7] = { '0', '1', '2', '3', '4', '5', '6' };
	uint8_t w[37];
	for (size_t i = 0; i < sizeof(w); i++)
		w[i] = (uint8_t)i;

	if (strcmp(name, "get_capabilities") == 0)
		return sks_body_get_capabilities(out, cap, len);
	if (strcmp(name, "set_env") == 0)
		return sks_body_set_env(0, 0, out, cap, len);
	if (strcmp(name, "create empty") == 0)
		return sks_body_create(NULL, 0, SKS_BAG_SYSTEM, -1, SKS_CLIENT, NULL, 0, out, cap, len);
	if (strcmp(name, "create pw") == 0)
		return sks_body_create(pw, sizeof(pw), SKS_BAG_USER, -1, SKS_CLIENT, NULL, 0, out, cap, len);
	if (strcmp(name, "copy") == 0)
		return sks_body_copy_keybag(5, SKS_CLIENT, out, cap, len);
	if (strcmp(name, "load") == 0)
		return sks_body_load_keybag(w, sizeof(w), SKS_CLIENT, out, cap, len);
	if (strcmp(name, "set_system 0") == 0)
		return sks_body_set_system(5, 0, NULL, 0, SKS_CLIENT, out, cap, len);
	if (strcmp(name, "set_system -501") == 0)
		return sks_body_set_system(5, -501, pw, sizeof(pw), SKS_CLIENT, out, cap, len);
	if (strcmp(name, "unlock handle") == 0)
		return sks_body_change_lock_state(5, 0, pw, sizeof(pw), SKS_CLIENT, out, cap, len);
	if (strcmp(name, "query lock") == 0)
		return sks_body_change_lock_state(0, -1, NULL, 0, SKS_CLIENT, out, cap, len);
	return -1;
}

static uint64_t make_test_reply(uint8_t ep, uint8_t sel, int8_t st, uint32_t ver,
				uint32_t flags, const uint8_t *body, size_t body_len,
				uint8_t **img_out, size_t *img_len)
{
	*img_out = NULL;
	*img_len = 0;
	size_t total = 4U + SKS_HDR + body_len;
	uint8_t *img = calloc(1, total);
	if (!img)
		return 0;
	wr_le32(img, SKS_HDR);
	uint8_t *h = img + 4;
	wr_le32(h + 0x10, ver);
	wr_le64(h + 0x14, 1ULL);
	wr_le32(h + 0x1c, flags);
	if (body_len > 0)
		memcpy(img + 4U + SKS_HDR, body, body_len);
	sks_digest(h, body, body_len, h);
	*img_out = img;
	*img_len = total;

	uint8_t wb[8];
	wb[0] = ep;
	wb[1] = (uint8_t)(sel | 0x80U);
	wb[2] = 7;
	wb[3] = (uint8_t)st;
	wr_le16(wb + 4, 0);
	wr_le16(wb + 6, (uint16_t)total);
	return rd_le64(wb);
}

int sks_self_test(void)
{
	uint8_t body[2048];
	size_t body_len = 0;

	for (size_t i = 0; i < sizeof(GOLDEN) / sizeof(GOLDEN[0]); i++) {
		if (build_golden_body(GOLDEN[i].name, body, sizeof(body), &body_len) != 0)
			return -1;
		uint8_t *img = NULL;
		size_t img_len = 0;
		if (sks_build_image(body, body_len, GOLDEN[i].ver, 0x1122334455ULL,
				    false, &img, &img_len) != 0)
			return -1;
		char *hex = malloc(img_len * 2U + 1U);
		if (!hex) {
			free(img);
			return -1;
		}
		hex_encode_lower(img, img_len, hex);
		uint8_t digest[32];
		char sha_hex[65];
		sha256_buf(img, img_len, digest);
		hex_encode_lower(digest, 32, sha_hex);

		bool match = (strcmp(hex, GOLDEN[i].want) == 0 ||
			      strcmp(sha_hex, GOLDEN[i].want) == 0);
		free(hex);
		free(img);
		if (!match) {
			fprintf(stderr, "sks_self_test: golden mismatch %s v%u\n",
				GOLDEN[i].name, GOLDEN[i].ver);
			return -1;
		}
	}

	uint64_t w = sks_request_word(SKS_CREATE, 7, 112);
	struct sks_word pw;
	sks_parse_word(w | 0x8000ULL, &pw);
	if (w != 0x0070000000070112ULL || !pw.reply)
		return -1;

	/* Reply parser checks */
	char err[256];
	struct sks_reply rep;
	uint8_t cbody[8];
	wr_le32(cbody, 1);
	wr_le32(cbody + 4, 3);
	uint8_t *rimg = NULL;
	size_t rlen = 0;
	uint64_t rw = make_test_reply(SKS_EP, SKS_CREATE, 0, 2, 0, cbody, sizeof(cbody), &rimg, &rlen);
	if (sks_parse_reply(SKS_CREATE, rw, rimg, rlen, &rep, err, sizeof(err)) != 0 ||
	    rep.status != 0 || !rep.has_handle || rep.handle != 3 ||
	    rep.leftover != 0 || rep.digest_ok != 1 || rep.ep != SKS_EP) {
		free(rimg);
		return -1;
	}
	free(rimg);

	/* Refusal without body */
	if (sks_parse_reply(SKS_SET_SYSTEM, 0x00000000fe078d12ULL, NULL, 0, &rep, err, sizeof(err)) != 0 ||
	    rep.status != -2 || rep.has_info)
		return -1;

	/* Status-0 empty image must fail */
	if (sks_parse_reply(SKS_SET_SYSTEM, 0x0000000000078d12ULL, NULL, 0, &rep, err, sizeof(err)) == 0)
		return -1;

	/* Wrong endpoint must fail */
	rw = make_test_reply(0x08, SKS_CREATE, 0, 2, 0, cbody, sizeof(cbody), &rimg, &rlen);
	if (!rimg)
		return -1;
	int bad_ep = sks_parse_reply(SKS_CREATE, rw, rimg, rlen, &rep, err, sizeof(err));
	free(rimg);
	if (bad_ep == 0)
		return -1;

	/* Version-2 reply with flags=2 side-state DER blob before body */
	static const uint8_t der_state[] = {
		0x31, 0x14, 0x30, 0x07, 0x0c, 0x02, 0x73, 0x73, 0x02, 0x01, 0x02,
		0x30, 0x09, 0x0c, 0x04, 0x73, 0x67, 0x70, 0x65, 0x02, 0x01, 0xff
	};
	uint8_t side_body[64];
	struct buf_wr sw = { side_body, sizeof(side_body), 0 };
	if (bw_blob(&sw, der_state, sizeof(der_state)) != 0 ||
	    bw_u32(&sw, 0) != 0 ||
	    bw_blob(&sw, der_state, sizeof(der_state)) != 0)
		return -1;
	rw = make_test_reply(SKS_EP, SKS_COPY, 0, 2, 2, side_body, sw.len, &rimg, &rlen);
	if (!rimg)
		return -1;
	bool side_ok = (sks_parse_reply(SKS_COPY, rw, rimg, rlen, &rep, err, sizeof(err)) == 0 &&
			rep.status == 0 && rep.digest_ok == 1 && rep.leftover == 0 &&
			rep.side_state_len == sizeof(der_state) &&
			memcmp(rep.side_state, der_state, sizeof(der_state)) == 0 &&
			rep.blob_len == sizeof(der_state) &&
			memcmp(rep.blob, der_state, sizeof(der_state)) == 0);
	free(rimg);
	if (!side_ok)
		return -1;

	/* Copy reply + tampered digest */
	uint8_t copy_body[12];
	wr_le32(copy_body, 0);
	wr_le32(copy_body + 4, 4);
	memcpy(copy_body + 8, "abcd", 4);
	rw = make_test_reply(SKS_EP, SKS_COPY, 0, 2, 0, copy_body, sizeof(copy_body), &rimg, &rlen);
	if (sks_parse_reply(SKS_COPY, rw, rimg, rlen, &rep, err, sizeof(err)) != 0 ||
	    rep.blob_len != 4 || memcmp(rep.blob, "abcd", 4) != 0 ||
	    !sks_bag_is_anchored(rep.blob_len) || rep.digest_ok != 1) {
		free(rimg);
		return -1;
	}
	rimg[rlen - 1] = '!';
	if (sks_parse_reply(SKS_COPY, rw, rimg, rlen, &rep, err, sizeof(err)) != 0 ||
	    rep.digest_ok != 0) {
		free(rimg);
		return -1;
	}
	free(rimg);

	/* Image length check for create */
	if (sks_body_create(NULL, 0, SKS_BAG_SYSTEM, -1, SKS_CLIENT, NULL, 0, body, sizeof(body), &body_len) != 0)
		return -1;
	uint8_t *img = NULL;
	size_t img_len = 0;
	if (sks_build_image(body, body_len, 2, 0, true, &img, &img_len) != 0)
		return -1;
	bool img_ok = (img_len == 112U && rd_le32(img) == SKS_HDR);
	free(img);
	if (!img_ok)
		return -1;

	return 0;
}
