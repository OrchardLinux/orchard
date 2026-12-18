/* SPDX-License-Identifier: MIT */
/*
 * SEP KeyStore IPC ('sks ', SEP endpoint 0x12) wire-format builder/parser
 * for Apple T7000. Operates purely on byte buffers; performs no device I/O.
 */
#ifndef ORCHARD_SKSMSG_H
#define ORCHARD_SKSMSG_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define SKS_EP          0x12U
#define SKS_HDR         0x50U
#define SKS_CLIENT      0x4c494e5558534b53ULL /* 'LINUXSKS' */

/* SKS selectors */
#define SKS_CREATE                  0x01U
#define SKS_COPY                    0x02U
#define SKS_LOAD                    0x03U
#define SKS_CHANGE_LOCK             0x04U
#define SKS_SET_SYSTEM              0x0dU
#define SKS_SET_ENV                 0x2aU
#define SKS_GET_CAPS                0x4dU

#define SKS_BAG_SYSTEM  0x400000U
#define SKS_BAG_USER    0x000000U

struct sks_word {
	uint8_t  ep;
	bool     reply;
	uint8_t  selector;
	uint8_t  seq;
	int8_t   status;
	uint16_t flags;
	uint16_t length;
};

struct sks_reply {
	int8_t   status;
	bool     has_info;
	uint8_t  ep;
	uint32_t hdr_version;
	uint64_t ts;
	uint32_t hdr_flags;
	uint64_t x20;
	int      digest_ok; /* 1 = ok, 0 = bad, -1 = unsigned (flags & 1) */
	const uint8_t *side_state;
	size_t   side_state_len;

	/* Decoded fields (valid when status == 0) */
	uint32_t body_version;
	bool     has_handle;
	int32_t  handle;
	bool     has_lock_state;
	uint32_t lock_state;
	uint64_t lock_value;
	bool     has_word;
	uint64_t word;
	const uint8_t *blob;     /* keybag / extra */
	size_t   blob_len;
	const char *blob_kind;   /* "keybag", "extra", or NULL */
	size_t   leftover;
};

uint64_t sks_request_word(uint8_t sel, uint8_t seq, uint16_t length);
void sks_parse_word(uint64_t w, struct sks_word *out);

/* Build request bodies into caller-supplied buffer. Returns 0 on success. */
int sks_body_get_capabilities(uint8_t *out, size_t cap, size_t *len);
int sks_body_set_env(uint32_t mode, uint32_t reason, uint8_t *out, size_t cap, size_t *len);
int sks_body_create(const uint8_t *secret, size_t secret_len,
		    uint32_t bag_type, int32_t arg, uint64_t client,
		    const uint8_t *second, size_t second_len,
		    uint8_t *out, size_t cap, size_t *len);
int sks_body_copy_keybag(int32_t handle, uint64_t client, uint8_t *out, size_t cap, size_t *len);
int sks_body_load_keybag(const uint8_t *wrapped, size_t wrapped_len, uint64_t client,
			 uint8_t *out, size_t cap, size_t *len);
int sks_body_set_system(int32_t handle, int32_t special,
			const uint8_t *secret, size_t secret_len, uint64_t client,
			uint8_t *out, size_t cap, size_t *len);
int sks_body_change_lock_state(int32_t handle, int32_t state,
			       const uint8_t *secret, size_t secret_len, uint64_t client,
			       uint8_t *out, size_t cap, size_t *len);

/* Image framing */
int sks_build_image(const uint8_t *body, size_t body_len,
		    uint32_t version, uint64_t ts_us, bool use_clock_if_zero,
		    uint8_t **out, size_t *out_len);
int sks_parse_reply(uint8_t sel, uint64_t word, const uint8_t *img, size_t img_len,
		    struct sks_reply *out, char *err, size_t err_cap);

bool sks_bag_is_anchored(size_t wrapped_len);
int sks_self_test(void);

#endif /* ORCHARD_SKSMSG_H */
