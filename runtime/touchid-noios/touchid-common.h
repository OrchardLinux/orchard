/* SPDX-License-Identifier: MIT */
/*
 * Shared crypto, OBIO container, UAPI ioctl, and private-file durability
 * primitives for orchard-touchid-boot and orchard-touchid-save.
 */
#ifndef ORCHARD_TOUCHID_COMMON_H
#define ORCHARD_TOUCHID_COMMON_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <sys/ioctl.h>

#define TOUCHID_STATE_DIR       "/var/lib/orchard-sep"
#define TOUCHID_CTRL_DEV        "/dev/sep-a9"
#define TOUCHID_BIO_DEV         "/dev/sep-bio"
#define TOUCHID_FW_SEPOS_PATH   "/lib/firmware/apple/sep/sepos.img4"
#define TOUCHID_BIOMETRICS_NAME "biometrics.bin"
#define TOUCHID_LEGACY_CATACOMB "catacomb.bin"
#define TOUCHID_LEGACY_IDS      "identities.bin"
#define TOUCHID_FAULT_LATCH     "dualboot-fault.latch"

#define TOUCHID_BLOB_MIN        64U
#define TOUCHID_BLOB_MAX        65536U
#define TOUCHID_IDS_SIZE        440U
#define TOUCHID_MAX_IDENTITIES  3U

#define OBIO_MAGIC              "OBIO"
#define OBIO_VERSION            1U
#define OBIO_HDR_SIZE           48U /* 4s + u32 + u32 + u32 + 32-byte SHA-256 */
#define OBIO_MAX_SIZE           (OBIO_HDR_SIZE + TOUCHID_IDS_SIZE + TOUCHID_BLOB_MAX)

/* SEP bio UAPI definitions matching OrchardLinux/linux include/uapi/linux/apple-sep.h */
#define SEP_BIO_IOC_MAGIC       0xB1

struct sep_bio_info_uapi {
	uint32_t version;
	uint32_t sensor_present;
	uint32_t enrolled;
	uint32_t capacity;
	uint32_t enroll_stages;
	uint32_t reserved[3];
};

struct sep_bio_a9_blob_uapi {
	uint32_t kind;
	uint32_t length;
	uint64_t data;
};

struct sep_bio_a9_identities_uapi {
	uint32_t count;
	uint32_t reserved;
	uint8_t  entries[TOUCHID_IDS_SIZE - 8U];
};

struct sep_bio_a9_live_entry_uapi {
	uint32_t user;
	uint8_t  uuid[16];
};

struct sep_bio_a9_live_identities_uapi {
	uint32_t count;
	uint32_t sep_status;
	struct sep_bio_a9_live_entry_uapi id[32];
};

_Static_assert(sizeof(struct sep_bio_info_uapi) == 32, "sep_bio_info size");
_Static_assert(sizeof(struct sep_bio_a9_blob_uapi) == 16, "sep_bio_a9_blob size");
_Static_assert(sizeof(struct sep_bio_a9_identities_uapi) == 440, "sep_bio_a9_identities size");
_Static_assert(sizeof(struct sep_bio_a9_live_entry_uapi) == 20, "sep_bio_a9_live_entry size");
_Static_assert(sizeof(struct sep_bio_a9_live_identities_uapi) == 648, "sep_bio_a9_live_identities size");

#define SEP_BIO_GET_INFO            _IOR(SEP_BIO_IOC_MAGIC, 0x01, struct sep_bio_info_uapi)
#define SEP_BIO_A9_CATACOMB_PREPARE _IOWR(SEP_BIO_IOC_MAGIC, 0x40, struct sep_bio_a9_blob_uapi)
#define SEP_BIO_A9_CATACOMB_LOAD    _IOW(SEP_BIO_IOC_MAGIC, 0x42, struct sep_bio_a9_blob_uapi)
#define SEP_BIO_A9_IDENTITIES_GET   _IOR(SEP_BIO_IOC_MAGIC, 0x43, struct sep_bio_a9_identities_uapi)
#define SEP_BIO_A9_IDENTITIES_SET   _IOW(SEP_BIO_IOC_MAGIC, 0x43, struct sep_bio_a9_identities_uapi)
#define SEP_BIO_A9_IDENTITIES_LIVE  _IOR(SEP_BIO_IOC_MAGIC, 0x44, struct sep_bio_a9_live_identities_uapi)

/* SEP control UAPI (/dev/sep-a9) matching OrchardLinux/linux include/uapi/linux/apple-sep.h */
#define SEP_A9_IFACE_VERSION   1U
#define SEP_A9_IOC_MAGIC       0xB2

#define SEP_A9_MAX_ENDPOINTS   32U
#define SEP_A9_ART_MAX         4096U
#define SEP_A9_IM4M_MAX        16384U
#define SEP_A9_SKS_MAX         65536U
#define SEP_A9_XART_STORE_MAX  (1024U * 1024U)
#define SEP_A9_NO_IOS_CONFIRM        "this-device-has-no-ios"
#define SEP_A9_NO_IOS_LEN            22U
#define SEP_A9_SHARED_NVRAM_CONFIRM  "this-device-shares-ios-nvram"
#define SEP_A9_SHARED_NVRAM_LEN      28U

#define SEP_A9_BOOT_USE_NVRAM_ART    (1U << 0)

#define SEP_A9_ST_RUNNING            (1U << 0)
#define SEP_A9_ST_BOOT_ATTEMPTED     (1U << 1)
#define SEP_A9_ST_BOOT_OK            (1U << 2)
#define SEP_A9_ST_SBIO_READY         (1U << 3)
#define SEP_A9_ST_XART_NO_IOS        (1U << 4)
#define SEP_A9_ST_ARTS_MANIFEST_OK   (1U << 5)
#define SEP_A9_ST_ARTS_LOADED        (1U << 6)
#define SEP_A9_ST_SAVE_PENDING       (1U << 7)
#define SEP_A9_ST_SAVE_ABORTED       (1U << 8)
#define SEP_A9_ST_SAVE_OVERFLOW      (1U << 9)
#define SEP_A9_ST_SAVE_VALID         (1U << 10)
#define SEP_A9_ST_SAVE_EXPORTED      (1U << 11)
#define SEP_A9_ST_SAVE_REPLY_SENT    (1U << 12)
#define SEP_A9_ST_SAVE_REPLY_TRIED   (1U << 13)
#define SEP_A9_ST_SHARED_NVRAM       (1U << 14)
#define SEP_A9_ST_NVRAM_FAULTED      (1U << 15)
#define SEP_A9_ST_NVRAM_OPT_IN       (1U << 16)
#define SEP_A9_ST_NVRAM_BRIDGE_READY (1U << 17)

struct sep_a9_status_uapi {
	uint32_t version;
	uint32_t flags;
	int32_t  boot_result;
	uint32_t endpoint_count;
	uint32_t save_count;
	uint32_t save_stored;
	uint32_t save_faults;
	uint32_t save_der_len;
	uint32_t save_raw_len;
	int32_t  save_reply_ret;
	uint32_t nvram_commits;
	int32_t  nvram_last_err;
	uint32_t nvram_moved_mask;
	uint32_t nvram_last_stage;
	uint32_t reserved[2];
};

struct sep_a9_endpoint_info_uapi {
	uint32_t ep;
	uint8_t  name[4];
	uint32_t published;
	uint32_t reserved;
};

struct sep_a9_endpoints_uapi {
	uint32_t count;
	uint32_t reserved;
	struct sep_a9_endpoint_info_uapi ep[SEP_A9_MAX_ENDPOINTS];
};

struct sep_a9_boot_uapi {
	uint32_t art_len;
	uint32_t flags;
	uint64_t art_data;
};

struct sep_a9_blob_uapi {
	uint32_t length;
	uint32_t flags;
	uint64_t data;
};

struct sep_a9_no_ios_uapi {
	uint8_t confirm[SEP_A9_NO_IOS_LEN];
	uint8_t reserved[2];
};

struct sep_a9_shared_nvram_uapi {
	uint8_t confirm[SEP_A9_SHARED_NVRAM_LEN];
	uint8_t reserved[4];
};

struct sep_a9_sks_xfer_uapi {
	uint32_t tag;
	uint32_t in_len;
	uint32_t out_len;
	int32_t  result;
	uint64_t reply_msg;
	uint64_t in_data;
	uint64_t out_data;
};

struct sep_a9_art_save_uapi {
	uint32_t generation;
	uint32_t stored;
	uint32_t der_len;
	uint32_t raw_len;
	uint32_t valid;
	uint32_t data_len;
	uint64_t data;
};

enum {
	SEP_A9_ART_REPLY_SAVED  = 1,
	SEP_A9_ART_REPLY_REJECT = 2,
	SEP_A9_ART_REPLY_ABORT  = 3,
};

struct sep_a9_art_reply_uapi {
	uint32_t action;
	uint32_t generation;
};

_Static_assert(sizeof(struct sep_a9_status_uapi) == 64, "sep_a9_status size");
_Static_assert(sizeof(struct sep_a9_endpoint_info_uapi) == 16, "sep_a9_ep_info size");
_Static_assert(sizeof(struct sep_a9_endpoints_uapi) == 8 + 32 * 16, "sep_a9_endpoints size");
_Static_assert(sizeof(struct sep_a9_boot_uapi) == 16, "sep_a9_boot size");
_Static_assert(sizeof(struct sep_a9_blob_uapi) == 16, "sep_a9_blob size");
_Static_assert(sizeof(struct sep_a9_no_ios_uapi) == 24, "sep_a9_no_ios size");
_Static_assert(sizeof(struct sep_a9_shared_nvram_uapi) == 32, "sep_a9_shared_nvram size");
_Static_assert(sizeof(struct sep_a9_sks_xfer_uapi) == 40, "sep_a9_sks_xfer size");
_Static_assert(sizeof(struct sep_a9_art_save_uapi) == 32, "sep_a9_art_save size");
_Static_assert(sizeof(struct sep_a9_art_reply_uapi) == 8, "sep_a9_art_reply size");

#define SEP_A9_GET_STATUS        _IOR(SEP_A9_IOC_MAGIC, 0x01, struct sep_a9_status_uapi)
#define SEP_A9_GET_ENDPOINTS     _IOR(SEP_A9_IOC_MAGIC, 0x02, struct sep_a9_endpoints_uapi)
#define SEP_A9_BOOT              _IOW(SEP_A9_IOC_MAGIC, 0x03, struct sep_a9_boot_uapi)
#define SEP_A9_START             _IO(SEP_A9_IOC_MAGIC,  0x04)
#define SEP_A9_ARTS_INIT         _IOW(SEP_A9_IOC_MAGIC, 0x05, struct sep_a9_blob_uapi)
#define SEP_A9_SBIO_INIT         _IO(SEP_A9_IOC_MAGIC,  0x06)
#define SEP_A9_SET_NO_IOS        _IOW(SEP_A9_IOC_MAGIC, 0x07, struct sep_a9_no_ios_uapi)
#define SEP_A9_SKS_XFER          _IOWR(SEP_A9_IOC_MAGIC, 0x08, struct sep_a9_sks_xfer_uapi)
#define SEP_A9_ART_SAVE_READ     _IOWR(SEP_A9_IOC_MAGIC, 0x09, struct sep_a9_art_save_uapi)
#define SEP_A9_ART_SAVE_REPLY    _IOW(SEP_A9_IOC_MAGIC, 0x0a, struct sep_a9_art_reply_uapi)
#define SEP_A9_SET_SHARED_NVRAM  _IOW(SEP_A9_IOC_MAGIC, 0x0e, struct sep_a9_shared_nvram_uapi)

/* Endian helpers */
static inline uint16_t rd_le16(const uint8_t *p)
{
	return (uint16_t)p[0] | ((uint16_t)p[1] << 8);
}

static inline uint32_t rd_le32(const uint8_t *p)
{
	return (uint32_t)p[0] | ((uint32_t)p[1] << 8) |
	       ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

static inline uint64_t rd_le64(const uint8_t *p)
{
	return (uint64_t)rd_le32(p) | ((uint64_t)rd_le32(p + 4) << 32);
}

static inline void wr_le16(uint8_t *p, uint16_t v)
{
	p[0] = (uint8_t)(v & 0xffU);
	p[1] = (uint8_t)((v >> 8) & 0xffU);
}

static inline void wr_le32(uint8_t *p, uint32_t v)
{
	p[0] = (uint8_t)(v & 0xffU);
	p[1] = (uint8_t)((v >> 8) & 0xffU);
	p[2] = (uint8_t)((v >> 16) & 0xffU);
	p[3] = (uint8_t)((v >> 24) & 0xffU);
}

static inline void wr_le64(uint8_t *p, uint64_t v)
{
	wr_le32(p, (uint32_t)(v & 0xffffffffU));
	wr_le32(p + 4, (uint32_t)(v >> 32));
}

/* SHA-256 (FIPS 180-4) */
struct sha256_ctx {
	uint32_t state[8];
	uint64_t count;
	uint8_t  buf[64];
};

void sha256_init(struct sha256_ctx *ctx);
void sha256_update(struct sha256_ctx *ctx, const uint8_t *data, size_t len);
void sha256_final(struct sha256_ctx *ctx, uint8_t out[32]);
void sha256_buf(const uint8_t *data, size_t len, uint8_t out[32]);

/* SHA-1 (FIPS 180-4, used only to verify Apple IM4M ticket hash in ART DER) */
void sha1_buf(const uint8_t *data, size_t len, uint8_t out[20]);

void touchid_wipe(void *ptr, size_t len);
bool ct_memeq(const uint8_t *a, const uint8_t *b, size_t len);
void hex_encode_lower(const uint8_t *in, size_t len, char *out);
int touchid_random_hex(char out[13]);

/* OBIO biometrics container */
int obio_pack(const uint8_t *ids, size_t ids_len,
	      const uint8_t *blob, size_t blob_len,
	      uint8_t **out, size_t *out_len,
	      char *err, size_t err_cap);
int obio_unpack(const uint8_t *data, size_t len,
		uint8_t ids_out[TOUCHID_IDS_SIZE],
		uint8_t **blob_out, size_t *blob_len,
		char *err, size_t err_cap);

/* Monotonic clock & sleep */
uint64_t monotonic_ms(void);
void sleep_ms(unsigned int ms);

/* Private directory & atomic file helpers */
int open_private_dir(const char *path, char *err, size_t err_cap);
int read_private_file_at(int dfd, const char *name, const char *label,
			 size_t max_size, uint8_t **out, size_t *out_len,
			 char *err, size_t err_cap);
int read_regular_file(const char *path, bool require_root,
		      size_t max_size, uint8_t **out, size_t *out_len,
		      char *err, size_t err_cap);
int atomic_write_private_at(int dfd, const char *name,
			    const uint8_t *data, size_t len,
			    char *err, size_t err_cap);
int atomic_create_private_at(int dfd, const char *name,
			     const uint8_t *data, size_t len,
			     char *err, size_t err_cap);
int write_new_private_at(int dfd, const char *name,
			 const uint8_t *data, size_t len,
			 char *err, size_t err_cap);
void cleanup_stale_tmps_at(int dfd, const char *const *prefixes, size_t n_prefixes);
int unlink_if_exists_at(int dfd, const char *name, char *err, size_t err_cap);
/* Returns 1 if present, 0 if ENOENT, -1 on any other error (sets err). */
int exists_nofollow_at(int dfd, const char *name, char *err, size_t err_cap);
uint8_t *touchid_grow_buf(uint8_t *old_buf, size_t old_len, size_t new_cap);

/* SEP bio device open & ioctl retry */
int open_sep_bio_retry(const char *dev_path, uint64_t deadline_ms,
		       char *err, size_t err_cap);
int ioctl_retry_ebusy(int fd, unsigned long req, void *arg, uint64_t deadline_ms);

/* Self-test for crypto and OBIO container */
int touchid_common_self_test(void);

#endif /* ORCHARD_TOUCHID_COMMON_H */
