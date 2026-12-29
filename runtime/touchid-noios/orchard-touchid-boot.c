/* SPDX-License-Identifier: MIT */
/*
 * orchard-touchid-boot: boot-time Touch ID bring-up for Apple A8 (T7000)
 * under Orchard Linux, supporting two mutually exclusive modes:
 *
 * - Default (no-iOS): zero NVRAM writes and zero debugfs dependencies; verifies
 *   /dev/asp0n1 is Linux-only via noios-guard, loads/bootstraps the ext4 ART
 *   via art-keeper, cold-boots sepOS through /dev/sep-a9, prepares Mesa via
 *   sysfs, unlocks the Linux SKS keybag, and restores saved biometrics via
 *   SBIO 0x55.
 * - Dual-boot Mode A (--dualboot, sep_a9.dualboot_nvram_art=1): verifies an
 *   APFS + Linux GPT via noios-guard --mode-detect, keeps /dev/asp0n8
 *   read-only to userspace (BLKROGET=1), delegates strictly scoped c1/c3 ART
 *   commits to the kernel NVRAM bridge, maintains a persistent fault latch,
 *   and opens session-only Touch ID on tmpfs /var/lib/fprint (0x55/0x56/0x0d/c0
 *   blocked).
 */
#define _GNU_SOURCE
#include "sksmsg.h"
#include "touchid-common.h"

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/fs.h>
#include <linux/magic.h>
#include <poll.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/stat.h>
#include <sys/vfs.h>
#include <sys/wait.h>
#include <unistd.h>

#define LIB_DIR             "/usr/lib/orchard-touchid"
#define ART_STORE_DIR       TOUCHID_STATE_DIR "/art-store"
#define SENSOR_SPI_DIR      "/sys/bus/spi/devices/spi0.0"
#define NVRAM_DEV_PATH      "/dev/asp0n8"
#define DISK_DEV_PATH       "/dev/asp0n1"
#define FSCL_PATH           "/lib/firmware/apple/mesa/FSCl.bin"
#define SEP_BIO_SYSFS_DIR   "/sys/class/misc/sep-bio"
#define FPRINT_STATE_DIR    "/var/lib/fprint"

#define MAX_SEP_FW_SIZE     (16U * 1024U * 1024U)
#define MAX_IM4M_SIZE       SEP_A9_IM4M_MAX
#define MAX_KEYBAG_SIZE     (1024U * 1024U)
#define MAX_FSCL_SIZE       (4U * 1024U * 1024U)
#define MAX_ART_SIZE        SEP_A9_ART_MAX
#define NVRAM_READ_SIZE     8192U
#define MAX_SYSFS_READ      4096U

static void log_msg(const char *fmt, ...)
{
	va_list ap;
	fputs("orchard-touchid-boot: ", stdout);
	va_start(ap, fmt);
	vfprintf(stdout, fmt, ap);
	va_end(ap);
	fputc('\n', stdout);
	fflush(stdout);
}

#ifndef TOUCHID_UNIT_TEST
static void trim_trailing(char *s)
{
	size_t n = strlen(s);
	while (n > 0 && (s[n - 1] == '\n' || s[n - 1] == '\r' || s[n - 1] == ' ' || s[n - 1] == '\t'))
		s[--n] = '\0';
}
#endif

/* ---------- Canonical ART DER parser & read-only NVRAM extraction ---------- */

static int der_take(const uint8_t *buf, size_t pos, size_t end, uint8_t tag,
		    const uint8_t **val, size_t *val_len, size_t *next_pos,
		    char *err, size_t err_cap)
{
	if (end - pos < 2U || buf[pos] != tag) {
		snprintf(err, err_cap, "expected DER tag 0x%x at offset %zu", tag, pos);
		return -1;
	}
	size_t n = buf[pos + 1];
	pos += 2U;
	if (n == 0x81U) {
		if (end - pos < 1U || buf[pos] < 0x80U) {
			snprintf(err, err_cap, "invalid 1-byte DER length");
			return -1;
		}
		n = buf[pos];
		pos += 1U;
	} else if (n == 0x82U) {
		if (end - pos < 2U || buf[pos] == 0U) {
			snprintf(err, err_cap, "invalid 2-byte DER length");
			return -1;
		}
		n = ((size_t)buf[pos] << 8) | (size_t)buf[pos + 1];
		pos += 2U;
	} else if (n >= 0x80U) {
		snprintf(err, err_cap, "unsupported DER length");
		return -1;
	}
	if (end - pos < n) {
		snprintf(err, err_cap, "truncated DER value");
		return -1;
	}
	*val = buf + pos;
	*val_len = n;
	*next_pos = pos + n;
	return 0;
}

static int parse_art_ticket_hash(const uint8_t *der, size_t der_len,
				 uint8_t hash_out[20], char *err, size_t err_cap)
{
	if (der_len < 10U || der_len > MAX_ART_SIZE) {
		snprintf(err, err_cap, "ART DER length out of range");
		return -1;
	}

	const uint8_t *outer, *ver, *inner, *mac, *ctr, *h, *unused;
	size_t outer_len, ver_len, inner_len, mac_len, ctr_len, h_len, unused_len;
	size_t pos = 0, p = 0, q = 0;

	if (der_take(der, 0, der_len, 0x30, &outer, &outer_len, &pos, err, err_cap) != 0)
		return -1;
	if (pos != der_len) {
		snprintf(err, err_cap, "trailing bytes after ART outer SEQUENCE");
		return -1;
	}
	if (der_take(outer, p, outer_len, 0x02, &ver, &ver_len, &p, err, err_cap) != 0)
		return -1;
	if (ver_len != 1U || ver[0] != 0x00U) {
		snprintf(err, err_cap, "unsupported ART version");
		return -1;
	}
	if (der_take(outer, p, outer_len, 0x30, &inner, &inner_len, &p, err, err_cap) != 0)
		return -1;
	if (der_take(outer, p, outer_len, 0x04, &mac, &mac_len, &p, err, err_cap) != 0)
		return -1;
	if (mac_len != 32U || p != outer_len) {
		snprintf(err, err_cap, "invalid ART MAC field");
		return -1;
	}

	if (der_take(inner, q, inner_len, 0x02, &ctr, &ctr_len, &q, err, err_cap) != 0)
		return -1;
	if (ctr_len == 0U || ctr_len > 9U || (ctr[0] & 0x80U) != 0U ||
	    (ctr_len > 1U && ctr[0] == 0U && (ctr[1] & 0x80U) == 0U)) {
		snprintf(err, err_cap, "invalid ART main counter");
		return -1;
	}
	if (der_take(inner, q, inner_len, 0x04, &h, &h_len, &q, err, err_cap) != 0)
		return -1;
	if (h_len != 20U) {
		snprintf(err, err_cap, "invalid ART ticket hash length");
		return -1;
	}
	if (der_take(inner, q, inner_len, 0x04, &unused, &unused_len, &q, err, err_cap) != 0)
		return -1;
	if (der_take(inner, q, inner_len, 0x04, &unused, &unused_len, &q, err, err_cap) != 0)
		return -1;
	if (der_take(inner, q, inner_len, 0x31, &unused, &unused_len, &q, err, err_cap) != 0)
		return -1;
	if (q != inner_len) {
		snprintf(err, err_cap, "trailing bytes inside ART inner SEQUENCE");
		return -1;
	}

	memcpy(hash_out, h, 20);
	return 0;
}

static int extract_nvram_art(const char *nvram_path, const uint8_t im4m_sha1[20],
			     uint8_t art_out[MAX_ART_SIZE], size_t *art_len_out,
			     char *err, size_t err_cap)
{
	int fd = open(nvram_path, O_RDONLY | O_CLOEXEC);
	if (fd < 0) {
		snprintf(err, err_cap, "cannot open NVRAM %s: %s", nvram_path, strerror(errno));
		return -1;
	}
	struct stat nvst;
	if (fstat(fd, &nvst) != 0) {
		snprintf(err, err_cap, "fstat NVRAM %s failed: %s", nvram_path, strerror(errno));
		close(fd);
		return -1;
	}
	if (S_ISBLK(nvst.st_mode)) {
		int ro = 0;
		if (ioctl(fd, BLKROGET, &ro) != 0 || ro != 1) {
			snprintf(err, err_cap,
				 "NVRAM block device %s is not read-only (BLKROGET=%d)",
				 nvram_path, ro);
			close(fd);
			return -1;
		}
	}
	uint8_t raw[NVRAM_READ_SIZE];
	size_t raw_len = 0;
	while (raw_len < sizeof(raw)) {
		ssize_t n = read(fd, raw + raw_len, sizeof(raw) - raw_len);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			snprintf(err, err_cap, "read NVRAM %s failed: %s", nvram_path, strerror(errno));
			close(fd);
			return -1;
		}
		if (n == 0)
			break;
		raw_len += (size_t)n;
	}
	close(fd);

	static const char KEY[] = "com.apple.System.sep.art=";
	const size_t key_len = sizeof(KEY) - 1U;

	size_t match_pos = 0;
	size_t count = 0;
	for (size_t i = 0; i + key_len <= raw_len; i++) {
		if (memcmp(raw + i, KEY, key_len) == 0) {
			if (count == 0)
				match_pos = i;
			count++;
			i += key_len - 1U;
		}
	}
	if (count == 0) {
		snprintf(err, err_cap, "com.apple.System.sep.art not found in NVRAM");
		return -1;
	}
	if (count > 1) {
		snprintf(err, err_cap, "duplicate com.apple.System.sep.art entries in NVRAM");
		return -1;
	}

	size_t val_start = match_pos + key_len;
	const uint8_t *nul = memchr(raw + val_start, 0, raw_len - val_start);
	if (!nul) {
		snprintf(err, err_cap, "unterminated com.apple.System.sep.art entry in NVRAM");
		return -1;
	}
	size_t val_len = (size_t)(nul - (raw + val_start));
	const uint8_t *val = raw + val_start;

	size_t out_len = 0;
	for (size_t i = 0; i < val_len; ) {
		if (val[i] == 0xffU) {
			if (i + 1U >= val_len) {
				snprintf(err, err_cap, "truncated NVRAM escape");
				return -1;
			}
			size_t run = val[i + 1U] & 0x7fU;
			uint8_t byte = (val[i + 1U] & 0x80U) ? 0xffU : 0x00U;
			if (run > MAX_ART_SIZE - out_len) {
				snprintf(err, err_cap, "NVRAM ART exceeds %u bytes", MAX_ART_SIZE);
				return -1;
			}
			memset(art_out + out_len, byte, run);
			out_len += run;
			i += 2U;
		} else {
			if (out_len >= MAX_ART_SIZE) {
				snprintf(err, err_cap, "NVRAM ART exceeds %u bytes", MAX_ART_SIZE);
				return -1;
			}
			art_out[out_len++] = val[i++];
		}
	}

	uint8_t art_hash[20];
	char derr[160];
	if (parse_art_ticket_hash(art_out, out_len, art_hash, derr, sizeof(derr)) != 0) {
		snprintf(err, err_cap, "NVRAM ART is not valid canonical DER (%s)", derr);
		return -1;
	}
	if (!ct_memeq(art_hash, im4m_sha1, 20)) {
		snprintf(err, err_cap, "NVRAM ART parsed ticket hash does not match im4m.der");
		return -1;
	}
	*art_len_out = out_len;
	return 0;
}

/* ---------- Simple file, sysfs & process helpers ---------- */

#ifndef TOUCHID_UNIT_TEST
static int read_small_file(const char *path, uint8_t **out, size_t *out_len,
			   size_t max_size, char *err, size_t err_cap)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0) {
		snprintf(err, err_cap, "open %.200s failed: %s", path, strerror(errno));
		return -1;
	}
	size_t cap = 4096;
	uint8_t *buf = malloc(cap + 1U);
	if (!buf) {
		close(fd);
		snprintf(err, err_cap, "out of memory reading %.200s", path);
		return -1;
	}
	size_t len = 0;
	for (;;) {
		if (len == cap) {
			uint8_t extra;
			ssize_t r;
			do {
				r = read(fd, &extra, 1);
			} while (r < 0 && errno == EINTR);
			if (r < 0) {
				touchid_wipe(buf, len);
				free(buf);
				close(fd);
				snprintf(err, err_cap, "read %.200s failed: %s", path, strerror(errno));
				return -1;
			}
			if (r == 0)
				break;
			if (cap >= max_size) {
				touchid_wipe(&extra, 1);
				touchid_wipe(buf, len);
				free(buf);
				close(fd);
				snprintf(err, err_cap, "%.200s exceeds max read size (%zu)", path, max_size);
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
				close(fd);
				snprintf(err, err_cap, "out of memory reading %.200s", path);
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
			close(fd);
			snprintf(err, err_cap, "read %.200s failed: %s", path, strerror(errno));
			return -1;
		}
		if (n == 0)
			break;
		len += (size_t)n;
	}
	close(fd);
	buf[len] = '\0';
	*out = buf;
	*out_len = len;
	return 0;
}
#endif

static int write_all_file(const char *path, const uint8_t *data, size_t len,
			  char *err, size_t err_cap)
{
	int fd = open(path, O_WRONLY | O_CLOEXEC);
	if (fd < 0) {
		snprintf(err, err_cap, "open %.200s for write failed: %s", path, strerror(errno));
		return -1;
	}
	size_t written = 0;
	while (written < len) {
		ssize_t n = write(fd, data + written, len - written);
		if (n < 0) {
			snprintf(err, err_cap, "write %.200s failed: %s", path, strerror(errno));
			close(fd);
			return -1;
		}
		if (n == 0) {
			snprintf(err, err_cap, "short write on %.200s", path);
			close(fd);
			return -1;
		}
		written += (size_t)n;
	}
	if (close(fd) != 0) {
		snprintf(err, err_cap, "close %.200s failed: %s", path, strerror(errno));
		return -1;
	}
	return 0;
}

static int write_text_file(const char *path, const char *text,
			   char *err, size_t err_cap)
{
	return write_all_file(path, (const uint8_t *)text, strlen(text), err, err_cap);
}

static int join_path(char *out, size_t cap, const char *dir, const char *name)
{
	int n = snprintf(out, cap, "%s/%s", dir, name);
	return (n >= 0 && (size_t)n < cap) ? 0 : -1;
}

static int verify_firmware_file(const char *path, bool require_root,
				size_t max_size, char *err, size_t err_cap)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) {
		snprintf(err, err_cap, "missing required firmware %s: %s", path, strerror(errno));
		return -1;
	}
	struct stat st;
	if (fstat(fd, &st) != 0) {
		snprintf(err, err_cap, "fstat %s failed: %s", path, strerror(errno));
		close(fd);
		return -1;
	}
	close(fd);
	if (!S_ISREG(st.st_mode)) {
		snprintf(err, err_cap, "%s is not a regular file", path);
		return -1;
	}
	if (require_root && st.st_uid != 0) {
		snprintf(err, err_cap, "%s must be owned by root", path);
		return -1;
	}
	if (st.st_size <= 0 || (uint64_t)st.st_size > max_size) {
		snprintf(err, err_cap, "%s size out of range (%lld)",
			 path, (long long)st.st_size);
		return -1;
	}
	return 0;
}

static int run_cmd_capture(const char *const argv[],
			   char *out_buf, size_t out_cap,
			   char *err_buf, size_t err_cap,
			   int *exit_code)
{
	if (out_buf && out_cap > 0)
		out_buf[0] = '\0';
	if (err_buf && err_cap > 0)
		err_buf[0] = '\0';
	if (exit_code)
		*exit_code = -1;

	int out_pipe[2] = { -1, -1 };
	int err_pipe[2] = { -1, -1 };
	if (pipe2(out_pipe, O_CLOEXEC) != 0)
		return -1;
	if (pipe2(err_pipe, O_CLOEXEC) != 0) {
		close(out_pipe[0]);
		close(out_pipe[1]);
		return -1;
	}

	pid_t pid = fork();
	if (pid < 0) {
		close(out_pipe[0]); close(out_pipe[1]);
		close(err_pipe[0]); close(err_pipe[1]);
		return -1;
	}
	if (pid == 0) {
		dup2(out_pipe[1], STDOUT_FILENO);
		dup2(err_pipe[1], STDERR_FILENO);
		close(out_pipe[0]); close(out_pipe[1]);
		close(err_pipe[0]); close(err_pipe[1]);
		execv(argv[0], (char *const *)argv);
		_exit(127);
	}

	close(out_pipe[1]);
	close(err_pipe[1]);

	size_t out_len = 0, err_len = 0;

	struct pollfd fds[2];
	fds[0].fd = out_pipe[0];
	fds[0].events = POLLIN;
	fds[1].fd = err_pipe[0];
	fds[1].events = POLLIN;

	int open_cnt = 2;
	while (open_cnt > 0) {
		int pr = poll(fds, 2, -1);
		if (pr < 0) {
			if (errno == EINTR)
				continue;
			break;
		}
		for (int i = 0; i < 2; i++) {
			if (fds[i].fd < 0 || fds[i].revents == 0)
				continue;
			char tmp[512];
			ssize_t n = read(fds[i].fd, tmp, sizeof(tmp));
			if (n < 0 && errno == EINTR)
				continue;
			if (n <= 0) {
				close(fds[i].fd);
				fds[i].fd = -1;
				open_cnt--;
				continue;
			}
			char *dst = (i == 0) ? out_buf : err_buf;
			size_t cap = (i == 0) ? out_cap : err_cap;
			size_t *dlen = (i == 0) ? &out_len : &err_len;
			if (dst && cap > 1U && *dlen < cap - 1U) {
				size_t take = (size_t)n;
				if (take > cap - 1U - *dlen)
					take = cap - 1U - *dlen;
				memcpy(dst + *dlen, tmp, take);
				*dlen += take;
				dst[*dlen] = '\0';
			}
		}
	}
	if (fds[0].fd >= 0) close(fds[0].fd);
	if (fds[1].fd >= 0) close(fds[1].fd);

	int status = 0;
	while (waitpid(pid, &status, 0) < 0) {
		if (errno != EINTR)
			return -1;
	}
	if (WIFEXITED(status))
		*exit_code = WEXITSTATUS(status);
	else
		*exit_code = 128 + (WIFSIGNALED(status) ? WTERMSIG(status) : 1);
	return 0;
}

static const char *systemctl_bin(void)
{
	if (access("/usr/bin/systemctl", X_OK) == 0)
		return "/usr/bin/systemctl";
	return "/bin/systemctl";
}

static int run_systemctl(const char *arg1, const char *arg2, const char *arg3)
{
	const char *argv[5];
	int i = 0;
	argv[i++] = systemctl_bin();
	argv[i++] = arg1;
	if (arg2) argv[i++] = arg2;
	if (arg3) argv[i++] = arg3;
	argv[i] = NULL;

	int rc = 1;
	char obuf[256], ebuf[256];
	if (run_cmd_capture(argv, obuf, sizeof(obuf), ebuf, sizeof(ebuf), &rc) != 0)
		return -1;
	return rc;
}

/* ---------- /dev/sep-a9 control helpers ---------- */

static int sep_ctrl_get_status(int ctrl_fd, struct sep_a9_status_uapi *st,
			       char *err, size_t err_cap)
{
	memset(st, 0, sizeof(*st));
	while (ioctl(ctrl_fd, SEP_A9_GET_STATUS, st) != 0) {
		if (errno == EINTR)
			continue;
		snprintf(err, err_cap, "SEP_A9_GET_STATUS failed: %s", strerror(errno));
		return -1;
	}
	if (st->version != SEP_A9_IFACE_VERSION) {
		snprintf(err, err_cap, "unsupported /dev/sep-a9 interface version %u", st->version);
		return -1;
	}
	return 0;
}

static int wait_keeper_quiet_fd(int ctrl_fd, uint64_t timeout_ms,
				char *err, size_t err_cap)
{
	uint64_t deadline = monotonic_ms() + timeout_ms;
	int stable = 0;
	bool have_last = false;
	uint32_t last_flags = 0, last_cnt = 0, last_stored = 0, last_faults = 0;

	while (monotonic_ms() < deadline) {
		if (run_systemctl("is-active", "--quiet", "orchard-art-keeper.service") != 0) {
			snprintf(err, err_cap, "orchard-art-keeper.service is not active");
			return -1;
		}
		struct sep_a9_status_uapi st;
		if (sep_ctrl_get_status(ctrl_fd, &st, err, err_cap) != 0)
			return -1;

		if (st.flags & (SEP_A9_ST_SAVE_ABORTED | SEP_A9_ST_SAVE_OVERFLOW)) {
			snprintf(err, err_cap,
				 "SEP SAVE fault (flags=0x%x save_count=%u faults=%u)",
				 st.flags, st.save_count, st.save_faults);
			return -1;
		}
		if ((st.flags & SEP_A9_ST_SAVE_PENDING) &&
		    !(st.flags & SEP_A9_ST_SAVE_REPLY_SENT)) {
			stable = 0;
		} else if (have_last &&
			   st.flags == last_flags &&
			   st.save_count == last_cnt &&
			   st.save_stored == last_stored &&
			   st.save_faults == last_faults) {
			stable++;
			if (stable >= 6)
				return 0;
		} else {
			stable = 0;
		}
		last_flags = st.flags;
		last_cnt = st.save_count;
		last_stored = st.save_stored;
		last_faults = st.save_faults;
		have_last = true;

		uint64_t now = monotonic_ms();
		if (now >= deadline)
			break;
		uint64_t rem = deadline - now;
		sleep_ms(rem < 250ULL ? (unsigned int)rem : 250U);
	}
	snprintf(err, err_cap, "timed out waiting for art-keeper to finish pending SAVE");
	return -1;
}

static int wait_shared_nvram_quiet_fd(int ctrl_fd, uint64_t timeout_ms,
				      char *err, size_t err_cap)
{
	uint64_t deadline = monotonic_ms() + timeout_ms;
	uint64_t stable_since = 0;
	bool have_last = false;
	uint32_t last_flags = 0, last_cnt = 0, last_stored = 0;
	uint32_t last_faults = 0, last_commits = 0;

	while (monotonic_ms() < deadline) {
		struct sep_a9_status_uapi st;
		if (sep_ctrl_get_status(ctrl_fd, &st, err, err_cap) != 0)
			return -1;

		if (st.flags & (SEP_A9_ST_NVRAM_FAULTED |
				SEP_A9_ST_SAVE_ABORTED |
				SEP_A9_ST_SAVE_OVERFLOW)) {
			snprintf(err, err_cap,
				 "shared-NVRAM ART commit faulted (flags=0x%x err=%d stage=%u moved=0x%x)",
				 st.flags, st.nvram_last_err,
				 st.nvram_last_stage, st.nvram_moved_mask);
			return -1;
		}
		if (!(st.flags & SEP_A9_ST_SHARED_NVRAM)) {
			snprintf(err, err_cap,
				 "shared-NVRAM mode is not active (flags=0x%x)", st.flags);
			return -1;
		}
		uint64_t now = monotonic_ms();
		if ((st.flags & SEP_A9_ST_SAVE_PENDING) &&
		    !(st.flags & SEP_A9_ST_SAVE_REPLY_SENT)) {
			stable_since = 0;
		} else if (have_last &&
			   st.flags == last_flags &&
			   st.save_count == last_cnt &&
			   st.save_stored == last_stored &&
			   st.save_faults == last_faults &&
			   st.nvram_commits == last_commits) {
			if (stable_since == 0)
				stable_since = now;
			if (now >= stable_since && (now - stable_since) >= 2000ULL)
				return 0;
		} else {
			stable_since = 0;
		}
		last_flags = st.flags;
		last_cnt = st.save_count;
		last_stored = st.save_stored;
		last_faults = st.save_faults;
		last_commits = st.nvram_commits;
		have_last = true;

		if (now >= deadline)
			break;
		uint64_t rem = deadline - now;
		sleep_ms(rem < 150ULL ? (unsigned int)rem : 150U);
	}
	snprintf(err, err_cap, "timed out waiting for kernel shared-NVRAM SAVE commit");
	return -1;
}

static bool endpoints_has_name(const struct sep_a9_endpoints_uapi *eps, const char name[4])
{
	uint32_t n = eps->count;
	if (n > SEP_A9_MAX_ENDPOINTS)
		n = SEP_A9_MAX_ENDPOINTS;
	for (uint32_t i = 0; i < n; i++) {
		if (memcmp(eps->ep[i].name, name, 4) == 0)
			return true;
	}
	return false;
}

/* ---------- SKS exchange via SEP_A9_SKS_XFER with strict integrity ---------- */

struct boot_sks_ops {
	int (*ioctl_fn)(int fd, unsigned long req, void *arg);
	int (*wait_quiet)(int ctrl_fd, char *err, size_t err_cap);
};

static int default_ctrl_ioctl(int fd, unsigned long req, void *arg)
{
	/* Never retry EINTR: kernel returns -EINTR only after SEP submission. */
	return ioctl(fd, req, arg);
}

static int default_wait_quiet(int ctrl_fd, char *err, size_t err_cap)
{
	return wait_keeper_quiet_fd(ctrl_fd, 30000ULL, err, err_cap);
}

static int dualboot_wait_quiet(int ctrl_fd, char *err, size_t err_cap)
{
	return wait_shared_nvram_quiet_fd(ctrl_fd, 30000ULL, err, err_cap);
}

static const struct boot_sks_ops DEFAULT_SKS_OPS = {
	.ioctl_fn   = default_ctrl_ioctl,
	.wait_quiet = default_wait_quiet,
};

static const struct boot_sks_ops DEFAULT_DUALBOOT_SKS_OPS = {
	.ioctl_fn   = default_ctrl_ioctl,
	.wait_quiet = dualboot_wait_quiet,
};

static void format_safe_sks_summary(const struct sks_reply *rep, char *out, size_t cap)
{
	size_t off = 0;
	out[0] = '\0';
	if (rep->status != 0) {
		snprintf(out, cap, "none");
		return;
	}
	off += (size_t)snprintf(out + off, cap - off, "version=%u", rep->body_version);
	if (rep->has_handle && off < cap)
		off += (size_t)snprintf(out + off, cap - off, " handle=%d", rep->handle);
	if (rep->has_lock_state && off < cap)
		off += (size_t)snprintf(out + off, cap - off, " lock_state=%u", rep->lock_state);
	if (rep->has_word && off < cap)
		off += (size_t)snprintf(out + off, cap - off, " word=%llu",
					(unsigned long long)rep->word);
	if (rep->blob_kind && off < cap)
		(void)snprintf(out + off, cap - off, " %s_len=%zu", rep->blob_kind, rep->blob_len);
}

/*
 * Performs one SKS round-trip via SEP_A9_SKS_XFER. On success, caller owns
 * *reply_buf_out (which backs rep_out->blob) and MUST wipe + free it.
 */
static int sks_exchange_ops(int ctrl_fd, const char *label,
			    uint8_t sel, const uint8_t *body, size_t body_len,
			    uint32_t ver, int8_t want_st,
			    const struct boot_sks_ops *ops,
			    struct sks_reply *rep_out,
			    uint8_t **reply_buf_out, size_t *reply_len_out,
			    char *err, size_t err_cap)
{
	*reply_buf_out = NULL;
	*reply_len_out = 0;

	uint8_t *img = NULL;
	size_t img_len = 0;
	if (sks_build_image(body, body_len, ver, 0, true, &img, &img_len) != 0) {
		snprintf(err, err_cap, "sks %s failed to build image", label);
		return -1;
	}
	if (img_len > SEP_A9_SKS_MAX) {
		touchid_wipe(img, img_len);
		free(img);
		snprintf(err, err_cap, "sks %s request exceeds max size (%zu)", label, img_len);
		return -1;
	}

	uint8_t *out_buf = calloc(1, SEP_A9_SKS_MAX);
	if (!out_buf) {
		touchid_wipe(img, img_len);
		free(img);
		snprintf(err, err_cap, "out of memory allocating SKS reply buffer");
		return -1;
	}

	struct sep_a9_sks_xfer_uapi x;
	memset(&x, 0, sizeof(x));
	x.tag = sel;
	x.in_len = (uint32_t)img_len;
	x.out_len = SEP_A9_SKS_MAX;
	x.in_data = (uint64_t)(uintptr_t)img;
	x.out_data = (uint64_t)(uintptr_t)out_buf;

	int irc = ops->ioctl_fn(ctrl_fd, SEP_A9_SKS_XFER, &x);
	int saved_errno = errno;
	touchid_wipe(img, img_len);
	free(img);

	if (irc != 0) {
		snprintf(err, err_cap, "sks %s SEP_A9_SKS_XFER failed: %s",
			 label, strerror(saved_errno));
		touchid_wipe(out_buf, SEP_A9_SKS_MAX);
		free(out_buf);
		return -1;
	}

	if (ops->wait_quiet(ctrl_fd, err, err_cap) != 0) {
		touchid_wipe(out_buf, SEP_A9_SKS_MAX);
		free(out_buf);
		return -1;
	}

	if (x.result != 0) {
		snprintf(err, err_cap, "sks %s kernel xfer error=%d", label, x.result);
		touchid_wipe(out_buf, SEP_A9_SKS_MAX);
		free(out_buf);
		return -1;
	}
	if (x.out_len > SEP_A9_SKS_MAX) {
		snprintf(err, err_cap, "sks %s reply length out of range (%u)", label, x.out_len);
		touchid_wipe(out_buf, SEP_A9_SKS_MAX);
		free(out_buf);
		return -1;
	}

	char perr[256];
	if (sks_parse_reply(sel, x.reply_msg, out_buf, x.out_len, rep_out, perr, sizeof(perr)) != 0) {
		snprintf(err, err_cap, "sks %s invalid SKS reply: %s", label, perr);
		touchid_wipe(out_buf, SEP_A9_SKS_MAX);
		free(out_buf);
		return -1;
	}

	char summary[256];
	format_safe_sks_summary(rep_out, summary, sizeof(summary));
	log_msg("sks %s: status=%d %s", label, (int)rep_out->status, summary);

	if (rep_out->status != want_st) {
		snprintf(err, err_cap, "sks %s failed (st=%d want=%d)",
			 label, (int)rep_out->status, (int)want_st);
		touchid_wipe(out_buf, SEP_A9_SKS_MAX);
		free(out_buf);
		return -1;
	}
	if (rep_out->status == 0) {
		if (!rep_out->has_info || rep_out->digest_ok != 1) {
			snprintf(err, err_cap,
				 "sks %s reply failed integrity digest check (digest_ok=%d)",
				 label, rep_out->digest_ok);
			touchid_wipe(out_buf, SEP_A9_SKS_MAX);
			free(out_buf);
			return -1;
		}
		if (rep_out->ep != SKS_EP) {
			snprintf(err, err_cap, "sks %s reply from unexpected endpoint 0x%x",
				 label, rep_out->ep);
			touchid_wipe(out_buf, SEP_A9_SKS_MAX);
			free(out_buf);
			return -1;
		}
	}

	*reply_buf_out = out_buf;
	*reply_len_out = SEP_A9_SKS_MAX;
	return 0;
}

/* ---------- Fail-closed biometric restore or pristine fresh-allow ---------- */

struct boot_bio_ops {
	int (*open_dev)(const char *path, uint64_t deadline_ms, char *err, size_t err_cap);
	int (*ioctl_fn)(int fd, unsigned long req, void *arg);
	int (*close_fn)(int fd);
	int (*wait_quiet)(int ctrl_fd, char *err, size_t err_cap);
};

static int default_boot_ioctl(int fd, unsigned long req, void *arg)
{
	/* Never retry EINTR: kernel returns -EINTR only after SBIO submission. */
	return ioctl(fd, req, arg);
}

static int default_boot_close(int fd)
{
	return close(fd);
}

static const struct boot_bio_ops DEFAULT_BOOT_BIO_OPS = {
	.open_dev   = open_sep_bio_retry,
	.ioctl_fn   = default_boot_ioctl,
	.close_fn   = default_boot_close,
	.wait_quiet = default_wait_quiet,
};

/*
 * Pure disk-guard policy decision:
 *   - no-iOS mode:                     requires guard_rc == 0 (Linux-only GPT)
 *   - production --dualboot:           requires guard_rc == 2 (verified APFS+Linux)
 *   - CLI --dualboot --qualify-linux-only: requires guard_rc == 0 (Linux-only GPT)
 */
static __attribute__((unused)) bool
dualboot_guard_rc_allowed(int guard_rc, bool dualboot, bool qualify_linux_only)
{
	if (!dualboot)
		return !qualify_linux_only && guard_rc == 0;
	if (qualify_linux_only)
		return guard_rc == 0;
	return guard_rc == 2;
}

static __attribute__((unused)) bool
sep_status_has_dualboot_fault(uint32_t flags)
{
	if (flags & (SEP_A9_ST_NVRAM_FAULTED |
		     SEP_A9_ST_SAVE_ABORTED |
		     SEP_A9_ST_SAVE_OVERFLOW))
		return true;
	if ((flags & SEP_A9_ST_SAVE_PENDING) &&
	    !(flags & SEP_A9_ST_SAVE_REPLY_SENT))
		return true;
	return false;
}

static __attribute__((unused)) int
verify_dir_is_tmpfs(const char *path, char *err, size_t err_cap)
{
	int fd = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
	if (fd < 0) {
		snprintf(err, err_cap,
			 "dualboot requires session-only tmpfs mounted at %s (open failed: %s)",
			 path, strerror(errno));
		return -1;
	}
	struct stat st;
	if (fstat(fd, &st) != 0 || !S_ISDIR(st.st_mode)) {
		snprintf(err, err_cap, "%s is not a valid directory", path);
		close(fd);
		return -1;
	}
	struct statfs sfs;
	if (fstatfs(fd, &sfs) != 0) {
		snprintf(err, err_cap, "fstatfs %s failed: %s", path, strerror(errno));
		close(fd);
		return -1;
	}
	close(fd);
	if ((unsigned long)sfs.f_type != (unsigned long)TMPFS_MAGIC) {
		snprintf(err, err_cap,
			 "dualboot requires tmpfs at %s to keep fprintd session-only (got fs type 0x%lx; start var-lib-fprint.mount)",
			 path, (unsigned long)sfs.f_type);
		return -1;
	}
	return 0;
}

static __attribute__((unused)) int
dualboot_fault_latch_present(int state_dfd, char *err, size_t err_cap)
{
	return exists_nofollow_at(state_dfd, TOUCHID_FAULT_LATCH, err, err_cap);
}

static __attribute__((unused)) int
dualboot_fault_latch_set(int state_dfd, const char *reason,
			 char *err, size_t err_cap)
{
	const char *msg = (reason && reason[0]) ? reason : "dualboot-fault\n";
	return atomic_write_private_at(state_dfd, TOUCHID_FAULT_LATCH,
				       (const uint8_t *)msg, strlen(msg),
				       err, err_cap);
}

static __attribute__((unused)) int
dualboot_fault_latch_clear(int state_dfd, char *err, size_t err_cap)
{
	if (unlink_if_exists_at(state_dfd, TOUCHID_FAULT_LATCH, err, err_cap) != 0)
		return -1;
	if (fsync(state_dfd) != 0) {
		snprintf(err, err_cap, "fsync state dir clearing %s failed: %s",
			 TOUCHID_FAULT_LATCH, strerror(errno));
		return -1;
	}
	return 0;
}

/*
 * Dual-boot Mode A session enablement: verifies live SEP identity table is
 * empty via SBIO 0x6e and opens the single session-only fresh-enrolment window
 * without ever reading, writing, or deleting biometrics.bin.
 */
static __attribute__((unused)) int
dualboot_enable_fresh_session_ops(int ctrl_fd,
				  const char *sensor_dir,
				  const char *bio_dev,
				  const struct boot_bio_ops *ops,
				  char *err, size_t err_cap)
{
	uint64_t deadline = monotonic_ms() + 10000ULL;
	int bfd = ops->open_dev(bio_dev, deadline, err, err_cap);
	if (bfd < 0)
		return -1;

	struct sep_bio_a9_live_identities_uapi live;
	memset(&live, 0, sizeof(live));
	int irc = ops->ioctl_fn(bfd, SEP_BIO_A9_IDENTITIES_LIVE, &live);
	int saved_errno = errno;
	ops->close_fn(bfd);
	if (irc != 0) {
		snprintf(err, err_cap,
			 "dualboot: SEP_BIO_A9_IDENTITIES_LIVE (0x6e) failed: %s",
			 strerror(saved_errno));
		return -1;
	}
	if (live.count != 0U) {
		snprintf(err, err_cap,
			 "dualboot: refusing fresh session with %u live SEP identit%s",
			 live.count, live.count == 1U ? "y" : "ies");
		touchid_wipe(&live, sizeof(live));
		return -1;
	}
	touchid_wipe(&live, sizeof(live));

	if (ops->wait_quiet(ctrl_fd, err, err_cap) != 0)
		return -1;

	char fresh_path[PATH_MAX];
	if (join_path(fresh_path, sizeof(fresh_path), sensor_dir, "enroll_fresh_allow") != 0) {
		snprintf(err, err_cap, "path too long for enroll_fresh_allow");
		return -1;
	}
	if (write_text_file(fresh_path, "1\n", err, err_cap) != 0)
		return -1;
	return 0;
}

static inline void dualboot_revoke_fresh_session(const char *sensor_dir)
{
	char fresh_path[PATH_MAX];
	char tmp_err[128];

	if (!sensor_dir || !sensor_dir[0])
		return;
	if (join_path(fresh_path, sizeof(fresh_path), sensor_dir, "enroll_fresh_allow") != 0)
		return;
	(void)write_text_file(fresh_path, "0\n", tmp_err, sizeof(tmp_err));
}

static const struct boot_bio_ops DEFAULT_DUALBOOT_BIO_OPS = {
	.open_dev   = open_sep_bio_retry,
	.ioctl_fn   = default_boot_ioctl,
	.close_fn   = default_boot_close,
	.wait_quiet = dualboot_wait_quiet,
};

/*
 * Returns 1 if restored, 0 if pristine (wrote enroll_fresh_allow), -1 on error
 * (fail-closed: never writes enroll_fresh_allow).
 */
static int restore_or_allow_fresh_ops(int state_dfd, int ctrl_fd,
				      const char *sensor_dir, const char *bio_dev,
				      const struct boot_bio_ops *ops,
				      char *err, size_t err_cap)
{
	int has_bio = exists_nofollow_at(state_dfd, TOUCHID_BIOMETRICS_NAME, err, err_cap);
	if (has_bio < 0)
		return -1;
	int has_cat = exists_nofollow_at(state_dfd, TOUCHID_LEGACY_CATACOMB, err, err_cap);
	if (has_cat < 0)
		return -1;
	int has_ids = exists_nofollow_at(state_dfd, TOUCHID_LEGACY_IDS, err, err_cap);
	if (has_ids < 0)
		return -1;

	if (has_bio == 0 && has_cat == 0 && has_ids == 0) {
		char fresh_path[PATH_MAX];
		if (join_path(fresh_path, sizeof(fresh_path), sensor_dir, "enroll_fresh_allow") != 0) {
			snprintf(err, err_cap, "enroll_fresh_allow path too long");
			return -1;
		}
		if (write_text_file(fresh_path, "1\n", err, err_cap) != 0)
			return -1;
		return 0;
	}

	uint8_t ids[TOUCHID_IDS_SIZE];
	uint8_t *blob = NULL;
	size_t blob_len = 0;
	char uerr[256];

	if (has_bio) {
		uint8_t *raw = NULL;
		size_t raw_len = 0;
		if (read_private_file_at(state_dfd, TOUCHID_BIOMETRICS_NAME,
					 TOUCHID_STATE_DIR "/" TOUCHID_BIOMETRICS_NAME,
					 OBIO_MAX_SIZE, &raw, &raw_len, err, err_cap) != 0)
			return -1;
		int urc = obio_unpack(raw, raw_len, ids, &blob, &blob_len,
				      uerr, sizeof(uerr));
		touchid_wipe(raw, raw_len);
		free(raw);
		if (urc != 0) {
			snprintf(err, err_cap,
				 "corrupt %s/%s (%s); refusing fresh enrolment "
				 "(remove %s/%s and reboot to reset Touch ID)",
				 TOUCHID_STATE_DIR, TOUCHID_BIOMETRICS_NAME, uerr,
				 TOUCHID_STATE_DIR, TOUCHID_BIOMETRICS_NAME);
			return -1;
		}
	} else {
		if (!(has_cat && has_ids)) {
			snprintf(err, err_cap,
				 "incomplete legacy biometric store in %s (need both %s and %s); "
				 "refusing fresh enrolment (remove stale file and reboot to reset)",
				 TOUCHID_STATE_DIR, TOUCHID_LEGACY_CATACOMB, TOUCHID_LEGACY_IDS);
			return -1;
		}
		if (read_private_file_at(state_dfd, TOUCHID_LEGACY_CATACOMB,
					 TOUCHID_STATE_DIR "/" TOUCHID_LEGACY_CATACOMB,
					 TOUCHID_BLOB_MAX, &blob, &blob_len, err, err_cap) != 0)
			return -1;
		uint8_t *ids_raw = NULL;
		size_t ids_len = 0;
		if (read_private_file_at(state_dfd, TOUCHID_LEGACY_IDS,
					 TOUCHID_STATE_DIR "/" TOUCHID_LEGACY_IDS,
					 TOUCHID_IDS_SIZE, &ids_raw, &ids_len, err, err_cap) != 0) {
			touchid_wipe(blob, blob_len);
			free(blob);
			return -1;
		}
		if (blob_len < TOUCHID_BLOB_MIN || blob_len > TOUCHID_BLOB_MAX ||
		    memcmp(blob, "LTFC", 4) != 0) {
			snprintf(err, err_cap,
				 "corrupt legacy %s/%s; refusing fresh enrolment",
				 TOUCHID_STATE_DIR, TOUCHID_LEGACY_CATACOMB);
			touchid_wipe(ids_raw, ids_len);
			free(ids_raw);
			touchid_wipe(blob, blob_len);
			free(blob);
			return -1;
		}
		if (ids_len != TOUCHID_IDS_SIZE) {
			snprintf(err, err_cap,
				 "corrupt legacy %s/%s (len=%zu); refusing fresh enrolment",
				 TOUCHID_STATE_DIR, TOUCHID_LEGACY_IDS, ids_len);
			touchid_wipe(ids_raw, ids_len);
			free(ids_raw);
			touchid_wipe(blob, blob_len);
			free(blob);
			return -1;
		}
		uint32_t count = rd_le32(ids_raw);
		if (count == 0U || count > TOUCHID_MAX_IDENTITIES) {
			snprintf(err, err_cap,
				 "invalid identity count %u in legacy %s/%s; refusing fresh enrolment",
				 count, TOUCHID_STATE_DIR, TOUCHID_LEGACY_IDS);
			touchid_wipe(ids_raw, ids_len);
			free(ids_raw);
			touchid_wipe(blob, blob_len);
			free(blob);
			return -1;
		}
		memcpy(ids, ids_raw, TOUCHID_IDS_SIZE);
		touchid_wipe(ids_raw, ids_len);
		free(ids_raw);
	}

	uint64_t deadline = monotonic_ms() + 15000ULL;
	int fd = ops->open_dev(bio_dev, deadline, err, err_cap);
	if (fd < 0) {
		touchid_wipe(blob, blob_len);
		free(blob);
		touchid_wipe(ids, sizeof(ids));
		return -1;
	}

	struct sep_bio_a9_blob_uapi load_user;
	memset(&load_user, 0, sizeof(load_user));
	load_user.kind = 0;
	load_user.length = (uint32_t)blob_len;
	load_user.data = (uint64_t)(uintptr_t)blob;

	struct sep_bio_a9_blob_uapi load_global;
	memset(&load_global, 0, sizeof(load_global));

	int irc = 0;
	int live_mismatch = 0;
	if (ops->ioctl_fn(fd, SEP_BIO_A9_CATACOMB_LOAD, &load_user) != 0)
		irc = -1;
	else if (ops->ioctl_fn(fd, SEP_BIO_A9_CATACOMB_LOAD, &load_global) != 0)
		irc = -1;
	else {
		/*
		 * Verify live SEP identities (SBIO 0x6e) BEFORE calling
		 * IDENTITIES_SET so a mismatch never clears Mesa's restoring
		 * / restore_failed protection or allows a subsequent save to
		 * overwrite biometrics.bin.
		 */
		struct sep_bio_a9_live_identities_uapi live;
		memset(&live, 0, sizeof(live));
		if (ops->ioctl_fn(fd, SEP_BIO_A9_IDENTITIES_LIVE, &live) == 0) {
			uint32_t expected_count = rd_le32(ids);
			if (live.count != expected_count) {
				live_mismatch = 1;
				irc = -1;
			} else {
				for (uint32_t i = 0; i < expected_count; i++) {
					const uint8_t *want_uuid = ids + 8U + i * 144U;
					bool matched = false;
					for (uint32_t j = 0; j < live.count; j++) {
						if (live.id[j].user == 501U &&
						    memcmp(live.id[j].uuid, want_uuid, 16) == 0) {
							matched = true;
							break;
						}
					}
					if (!matched) {
						live_mismatch = 1;
						irc = -1;
						break;
					}
				}
			}
		} else if (errno != ENOTTY && errno != EOPNOTSUPP) {
			irc = -1;
		}
		if (irc == 0 && ops->ioctl_fn(fd, SEP_BIO_A9_IDENTITIES_SET, ids) != 0)
			irc = -1;
	}

	int saved_errno = errno;
	ops->close_fn(fd);
	uint32_t count = rd_le32(ids);
	touchid_wipe(blob, blob_len);
	free(blob);
	touchid_wipe(ids, sizeof(ids));

	if (irc != 0) {
		if (live_mismatch) {
			snprintf(err, err_cap,
				 "live SEP 0x6e identity check disagreed with restored store; "
				 "saved files preserved and fresh enrolment blocked");
		} else {
			snprintf(err, err_cap,
				 "catacomb 0x55 restore failed (%s); saved files preserved and fresh "
				 "enrolment blocked (reboot to retry, or remove %s/%s and reboot to reset)",
				 strerror(saved_errno), TOUCHID_STATE_DIR, TOUCHID_BIOMETRICS_NAME);
		}
		return -1;
	}

	if (ops->wait_quiet(ctrl_fd, err, err_cap) != 0)
		return -1;

	log_msg("catacomb 0x55 RESTORED (%zu bytes, %u identities)", blob_len, count);
	return 1;
}

#ifndef TOUCHID_UNIT_TEST
static bool is_volatile_fs_type(unsigned long f_type)
{
	switch (f_type) {
	case TMPFS_MAGIC:
	case RAMFS_MAGIC:
	case PROC_SUPER_MAGIC:
	case SYSFS_MAGIC:
	case DEBUGFS_MAGIC:
	case DEVPTS_SUPER_MAGIC:
	case OVERLAYFS_SUPER_MAGIC:
		return true;
	default:
		return false;
	}
}

static int check_persistent_dir_fd(int dfd, const char *path, char *err, size_t err_cap)
{
	struct statfs sfs;
	if (fstatfs(dfd, &sfs) != 0) {
		snprintf(err, err_cap, "fstatfs %s failed: %s", path, strerror(errno));
		return -1;
	}
	if (is_volatile_fs_type((unsigned long)sfs.f_type)) {
		snprintf(err, err_cap,
			 "%s is on a volatile/non-persistent filesystem (f_type=%#lx); refusing keybag creation",
			 path, (unsigned long)sfs.f_type);
		return -1;
	}
	return 0;
}
#endif

static int check_drivers_present(const char *ctrl_dev, const char *sensor_dir)
{
	char prep_path[PATH_MAX], ready_path[PATH_MAX], fresh_path[PATH_MAX];
	if (join_path(prep_path, sizeof(prep_path), sensor_dir, "prepare_sensor") != 0 ||
	    join_path(ready_path, sizeof(ready_path), sensor_dir, "session_ready") != 0 ||
	    join_path(fresh_path, sizeof(fresh_path), sensor_dir, "enroll_fresh_allow") != 0)
		return 0;
	return access(ctrl_dev, F_OK) == 0 &&
	       access(prep_path, F_OK) == 0 &&
	       access(ready_path, F_OK) == 0 &&
	       access(fresh_path, F_OK) == 0;
}

#ifndef TOUCHID_UNIT_TEST
static int sysfs_read_text(const char *dir, const char *name, char **out,
			   char *err, size_t err_cap)
{
	char path[PATH_MAX];
	if (join_path(path, sizeof(path), dir, name) != 0) {
		snprintf(err, err_cap, "path too long: %s/%s", dir, name);
		return -1;
	}
	uint8_t *buf = NULL;
	size_t len = 0;
	if (read_small_file(path, &buf, &len, MAX_SYSFS_READ, err, err_cap) != 0)
		return -1;
	*out = (char *)buf;
	return 0;
}

static int sysfs_write_text(const char *dir, const char *name, const char *text,
			    char *err, size_t err_cap)
{
	char path[PATH_MAX];
	if (join_path(path, sizeof(path), dir, name) != 0) {
		snprintf(err, err_cap, "path too long: %s/%s", dir, name);
		return -1;
	}
	return write_text_file(path, text, err, err_cap);
}

static int wait_for_endpoint_fd(int ctrl_fd, const char name[4], uint64_t timeout_ms,
				char *err, size_t err_cap)
{
	uint64_t deadline = monotonic_ms() + timeout_ms;
	for (;;) {
		struct sep_a9_endpoints_uapi eps;
		memset(&eps, 0, sizeof(eps));
		if (ioctl(ctrl_fd, SEP_A9_GET_ENDPOINTS, &eps) == 0) {
			if (endpoints_has_name(&eps, name))
				return 0;
		} else if (errno != EINTR) {
			snprintf(err, err_cap, "SEP_A9_GET_ENDPOINTS failed: %s", strerror(errno));
			return -1;
		}
		uint64_t now = monotonic_ms();
		if (now >= deadline)
			break;
		uint64_t rem = deadline - now;
		sleep_ms(rem < 50ULL ? (unsigned int)rem : 50U);
	}
	snprintf(err, err_cap, "timed out waiting for %.4s endpoint", name);
	return -1;
}

static int boot_run(bool init_keybag, bool dualboot, bool qualify_linux_only)
{
	char err[512];
	err[0] = '\0';

	umask(0077);

	if (qualify_linux_only && !dualboot) {
		fprintf(stderr, "orchard-touchid-boot: STOP: --qualify-linux-only requires --dualboot\n");
		return 1;
	}

	if (!check_drivers_present(TOUCHID_CTRL_DEV, SENSOR_SPI_DIR)) {
		const char *msg =
			"SEP or Mesa sensor driver not enabled (boot with sep_a9.enable=1 mesa_a9.enable=1)";
		if (init_keybag || dualboot) {
			fprintf(stderr, "orchard-touchid-boot: STOP: %s\n", msg);
			return 1;
		}
		log_msg("%s; skipping Touch ID bring-up", msg);
		return 0;
	}

	/* 1. Fail-closed whole-disk guard (strict Linux-only OR verified APFS+Linux dual-boot) */
	{
		const char *argv_noios[] = { LIB_DIR "/noios-guard", DISK_DEV_PATH, NULL };
		const char *argv_dual[]  = { LIB_DIR "/noios-guard", "--mode-detect", DISK_DEV_PATH, NULL };
		char obuf[512], ebuf[512];
		int rc = 1;
		if (run_cmd_capture(dualboot ? argv_dual : argv_noios,
				    obuf, sizeof(obuf), ebuf, sizeof(ebuf), &rc) != 0) {
			fprintf(stderr, "orchard-touchid-boot: STOP: failed to execute noios-guard\n");
			return 1;
		}
		trim_trailing(obuf);
		trim_trailing(ebuf);
		if (!dualboot_guard_rc_allowed(rc, dualboot, qualify_linux_only)) {
			if (dualboot && qualify_linux_only) {
				fprintf(stderr,
					"orchard-touchid-boot: STOP: --dualboot --qualify-linux-only requires verified Linux-only GPT (rc=%d: %s%s)\n",
					rc, obuf, ebuf);
				return 1;
			}
			if (dualboot) {
				fprintf(stderr,
					"orchard-touchid-boot: STOP: --dualboot requires verified APFS+Linux dual-boot disk (rc=%d: %s%s)\n",
					rc, obuf, ebuf);
				return 1;
			}
			log_msg("refusing Touch ID on non-Linux-only disk: %s", ebuf);
			return init_keybag ? 1 : 0;
		}
		if (dualboot && qualify_linux_only)
			log_msg("WARN: Mode A Linux-only qualification active (--qualify-linux-only); all Mode A protections remain enforced");
		log_msg("%s", obuf);
	}

	if (dualboot) {
		if (verify_dir_is_tmpfs(FPRINT_STATE_DIR, err, sizeof(err)) != 0) {
			fprintf(stderr, "orchard-touchid-boot: STOP: %s\n", err);
			return 1;
		}
	}

	/* 2. Verify private state directory and serialize bring-up / init-keybag */
	int state_dfd = open_private_dir(TOUCHID_STATE_DIR, err, sizeof(err));
	if (state_dfd < 0) {
		fprintf(stderr, "orchard-touchid-boot: STOP: %s\n", err);
		return 1;
	}

	int lock_fd = openat(state_dfd, ".boot.lock",
			     O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
	if (lock_fd < 0) {
		fprintf(stderr, "orchard-touchid-boot: STOP: open .boot.lock failed: %s\n",
			strerror(errno));
		close(state_dfd);
		return 1;
	}
	{
		struct stat lst;
		if (fstat(lock_fd, &lst) != 0 || !S_ISREG(lst.st_mode) || lst.st_uid != geteuid()) {
			fprintf(stderr, "orchard-touchid-boot: STOP: invalid .boot.lock file\n");
			close(lock_fd);
			close(state_dfd);
			return 1;
		}
		while (flock(lock_fd, LOCK_EX) != 0) {
			if (errno == EINTR)
				continue;
			fprintf(stderr, "orchard-touchid-boot: STOP: flock .boot.lock failed: %s\n",
				strerror(errno));
			close(lock_fd);
			close(state_dfd);
			return 1;
		}
	}

	int ret = 1;
	int ctrl_fd = -1;
	bool dualboot_fresh_armed = false;
	uint8_t *im4m = NULL, *bag = NULL, *art = NULL;
	size_t im4m_len = 0, bag_len = 0, art_len = 0;

	static const char *const STALE_PREFIXES[] = {
		".init-art.der.",
		".keybag.bin.tmp.",
		"." TOUCHID_FAULT_LATCH ".tmp.",
	};
	cleanup_stale_tmps_at(state_dfd, STALE_PREFIXES,
			      sizeof(STALE_PREFIXES) / sizeof(STALE_PREFIXES[0]));

	if (verify_firmware_file(TOUCHID_FW_SEPOS_PATH, geteuid() == 0,
				 MAX_SEP_FW_SIZE, err, sizeof(err)) != 0)
		goto stop;
	if (verify_firmware_file(FSCL_PATH, geteuid() == 0,
				 MAX_FSCL_SIZE, err, sizeof(err)) != 0)
		goto stop;

	if (read_private_file_at(state_dfd, "im4m.der",
				 TOUCHID_STATE_DIR "/im4m.der",
				 MAX_IM4M_SIZE, &im4m, &im4m_len, err, sizeof(err)) != 0)
		goto stop;

	uint8_t im4m_sha1[20];
	char im4m_sha1_hex[41];
	sha1_buf(im4m, im4m_len, im4m_sha1);
	hex_encode_lower(im4m_sha1, 20, im4m_sha1_hex);

	if (init_keybag) {
		if (check_persistent_dir_fd(state_dfd, TOUCHID_STATE_DIR, err, sizeof(err)) != 0)
			goto stop;
		int kexists = exists_nofollow_at(state_dfd, "keybag.bin", err, sizeof(err));
		if (kexists < 0)
			goto stop;
		if (kexists > 0) {
			snprintf(err, sizeof(err),
				 "%s/keybag.bin already exists; refusing to overwrite",
				 TOUCHID_STATE_DIR);
			goto stop;
		}
		int iexists = exists_nofollow_at(state_dfd, "keybag.intent", err, sizeof(err));
		if (iexists < 0)
			goto stop;
		if (iexists > 0) {
			snprintf(err, sizeof(err),
				 "%s/keybag.intent left from an interrupted --init-keybag; "
				 "verify state and remove keybag.intent before retrying",
				 TOUCHID_STATE_DIR);
			goto stop;
		}
	} else {
		if (read_private_file_at(state_dfd, "keybag.bin",
					 TOUCHID_STATE_DIR "/keybag.bin",
					 MAX_KEYBAG_SIZE, &bag, &bag_len, err, sizeof(err)) != 0)
			goto stop;
		if (bag_len < 4U || memcmp(bag, "DATA", 4) != 0) {
			snprintf(err, sizeof(err), "keybag.bin does not start with DATA");
			goto stop;
		}
		int iexists = exists_nofollow_at(state_dfd, "keybag.intent", err, sizeof(err));
		if (iexists < 0)
			goto stop;
		if (iexists > 0) {
			/* Previous --init-keybag published keybag.bin then crashed before unlinking intent. */
			if (unlink_if_exists_at(state_dfd, "keybag.intent", err, sizeof(err)) != 0 ||
			    fsync(state_dfd) != 0) {
				if (!err[0])
					snprintf(err, sizeof(err), "failed to clear stale keybag.intent: %s",
						 strerror(errno));
				goto stop;
			}
			log_msg("cleared stale keybag.intent (valid keybag.bin already present)");
		}
	}

	/* 3. Acquire boot ART: live NVRAM (dualboot) or ext4 art-store (no-iOS) */
	if (dualboot) {
		if (check_persistent_dir_fd(state_dfd, TOUCHID_STATE_DIR, err, sizeof(err)) != 0)
			goto stop;
		int latched = dualboot_fault_latch_present(state_dfd, err, sizeof(err));
		if (latched < 0)
			goto stop;
		if (latched > 0) {
			snprintf(err, sizeof(err),
				 "%s/%s is present from an incomplete or faulted dual-boot SEP run; "
				 "boot iPadOS to confirm it unlocks cleanly, then run "
				 "orchard-touchid-boot --clear-dualboot-fault before retrying",
				 TOUCHID_STATE_DIR, TOUCHID_FAULT_LATCH);
			goto stop;
		}
		uint8_t init_der[MAX_ART_SIZE];
		size_t init_len = 0;
		if (extract_nvram_art(NVRAM_DEV_PATH, im4m_sha1, init_der, &init_len,
				      err, sizeof(err)) != 0)
			goto stop;
		touchid_wipe(init_der, sizeof(init_der));
		log_msg("dualboot: verified read-only NVRAM ART matches im4m.der (%zu bytes)",
			init_len);
	} else {
		struct stat sst;
		if (lstat(ART_STORE_DIR, &sst) == 0) {
			if (S_ISLNK(sst.st_mode)) {
				snprintf(err, sizeof(err), "%s must not be a symlink", ART_STORE_DIR);
				goto stop;
			}
		} else if (errno != ENOENT) {
			snprintf(err, sizeof(err), "lstat %s failed: %s", ART_STORE_DIR, strerror(errno));
			goto stop;
		}

		struct stat state_st;
		bool has_state = false;
		if (stat(ART_STORE_DIR "/state", &state_st) == 0) {
			has_state = S_ISREG(state_st.st_mode);
		} else if (errno != ENOENT) {
			snprintf(err, sizeof(err), "stat %s/state failed: %s",
				 ART_STORE_DIR, strerror(errno));
			goto stop;
		}
		if (!has_state) {
			log_msg("bootstrapping ext4 ART store from read-only NVRAM");
			uint8_t init_der[MAX_ART_SIZE];
			size_t init_len = 0;
			if (extract_nvram_art(NVRAM_DEV_PATH, im4m_sha1, init_der, &init_len,
					      err, sizeof(err)) != 0)
				goto stop;

			char suf[13];
			if (touchid_random_hex(suf) != 0) {
				snprintf(err, sizeof(err), "getrandom failed: %s", strerror(errno));
				goto stop;
			}
			char tmp_name[128];
			snprintf(tmp_name, sizeof(tmp_name), ".init-art.der.%ld.%s", (long)getpid(), suf);
			if (write_new_private_at(state_dfd, tmp_name, init_der, init_len,
						 err, sizeof(err)) != 0)
				goto stop;

			char tmp_full[PATH_MAX];
			if (join_path(tmp_full, sizeof(tmp_full), TOUCHID_STATE_DIR, tmp_name) != 0) {
				unlinkat(state_dfd, tmp_name, 0);
				snprintf(err, sizeof(err), "init art temp path too long");
				goto stop;
			}
			const char *argv[] = {
				LIB_DIR "/art-keeper", "bootstrap",
				"--expect-hash", im4m_sha1_hex,
				ART_STORE_DIR, tmp_full, NULL
			};
			char obuf[512], ebuf[512];
			int rc = 1;
			int run_ok = run_cmd_capture(argv, obuf, sizeof(obuf), ebuf, sizeof(ebuf), &rc);
			unlinkat(state_dfd, tmp_name, 0);
			if (run_ok != 0 || rc != 0) {
				trim_trailing(ebuf);
				snprintf(err, sizeof(err), "art-keeper bootstrap failed: %.240s",
					 ebuf[0] ? ebuf : "non-zero exit");
				goto stop;
			}
		}

		const char *argv[] = {
			LIB_DIR "/art-keeper", "current",
			"--expect-hash", im4m_sha1_hex,
			ART_STORE_DIR, NULL
		};
		char obuf[PATH_MAX], ebuf[512];
		int rc = 1;
		if (run_cmd_capture(argv, obuf, sizeof(obuf), ebuf, sizeof(ebuf), &rc) != 0 || rc != 0) {
			trim_trailing(ebuf);
			snprintf(err, sizeof(err), "art-keeper current failed: %.240s",
				 ebuf[0] ? ebuf : "non-zero exit");
			goto stop;
		}
		trim_trailing(obuf);
		trim_trailing(ebuf);
		if (ebuf[0])
			log_msg("%s", ebuf);

		const char *prefix = ART_STORE_DIR "/";
		size_t plen = strlen(prefix);
		if (strncmp(obuf, prefix, plen) != 0 || obuf[plen] == '\0' ||
		    strchr(obuf + plen, '/') != NULL ||
		    strcmp(obuf + plen, ".") == 0 || strcmp(obuf + plen, "..") == 0) {
			snprintf(err, sizeof(err), "art-keeper current returned unexpected path: %.240s", obuf);
			goto stop;
		}
		const char *art_name = obuf + plen;

		int store_dfd = open_private_dir(ART_STORE_DIR, err, sizeof(err));
		if (store_dfd < 0)
			goto stop;
		int arc = read_private_file_at(store_dfd, art_name, obuf,
					       MAX_ART_SIZE, &art, &art_len, err, sizeof(err));
		close(store_dfd);
		if (arc != 0)
			goto stop;
		log_msg("using durable ext4 ART %s (%zu bytes)", art_name, art_len);
	}

	/* 4. Open /dev/sep-a9, cold-boot SEP + initialize SBIO + calibrated Mesa sensor */
	ctrl_fd = open(TOUCHID_CTRL_DEV, O_RDWR | O_CLOEXEC);
	if (ctrl_fd < 0) {
		snprintf(err, sizeof(err), "open %s failed: %s", TOUCHID_CTRL_DEV, strerror(errno));
		goto stop;
	}

	{
		struct sep_a9_status_uapi st;
		if (sep_ctrl_get_status(ctrl_fd, &st, err, sizeof(err)) != 0)
			goto stop;
		if (dualboot) {
			if (!(st.flags & SEP_A9_ST_NVRAM_OPT_IN)) {
				snprintf(err, sizeof(err),
					 "dualboot mode requires sep_a9.dualboot_nvram_art=1 on kernel cmdline");
				goto stop;
			}
			if (!(st.flags & SEP_A9_ST_NVRAM_BRIDGE_READY)) {
				snprintf(err, sizeof(err),
					 "scoped ASP NVRAM bridge is not ready (asp driver missing?)");
				goto stop;
			}
		} else if (st.flags & SEP_A9_ST_NVRAM_OPT_IN) {
			snprintf(err, sizeof(err),
				 "refusing no-iOS bring-up while sep_a9.dualboot_nvram_art=1 is active");
			goto stop;
		}
		bool booted = (st.flags & SEP_A9_ST_BOOT_OK) != 0;
		bool prev_fail = (st.flags & SEP_A9_ST_BOOT_ATTEMPTED) != 0;

		if (!booted) {
			if (prev_fail) {
				snprintf(err, sizeof(err),
					 "SEP cold boot already failed earlier in this boot (result=%d); cold reboot required",
					 st.boot_result);
				goto stop;
			}
			/*
			 * Persist the reboot-surviving fault latch right before SEP_A9_BOOT
			 * (never on a harmless re-run after an already-completed boot).
			 */
			if (dualboot &&
			    dualboot_fault_latch_set(state_dfd, "sep-boot-in-progress\n",
						     err, sizeof(err)) != 0)
				goto stop;
			struct sep_a9_boot_uapi boot_arg;
			memset(&boot_arg, 0, sizeof(boot_arg));
			if (dualboot) {
				boot_arg.flags = SEP_A9_BOOT_USE_NVRAM_ART;
			} else {
				boot_arg.art_len = (uint32_t)art_len;
				boot_arg.art_data = (uint64_t)(uintptr_t)art;
			}
			if (ioctl(ctrl_fd, SEP_A9_BOOT, &boot_arg) != 0) {
				snprintf(err, sizeof(err), "SEP_A9_BOOT failed: %s", strerror(errno));
				goto stop;
			}
			if (sep_ctrl_get_status(ctrl_fd, &st, err, sizeof(err)) != 0)
				goto stop;
			if (!(st.flags & SEP_A9_ST_BOOT_OK) || st.boot_result != 0) {
				snprintf(err, sizeof(err),
					 "SEP cold boot failed (flags=0x%x result=%d)",
					 st.flags, st.boot_result);
				goto stop;
			}
			log_msg("SEPOS BOOTED");

			if (ioctl(ctrl_fd, SEP_A9_START) != 0) {
				snprintf(err, sizeof(err), "SEP_A9_START failed: %s", strerror(errno));
				goto stop;
			}
			if (wait_for_endpoint_fd(ctrl_fd, "arts", 10000ULL, err, sizeof(err)) != 0)
				goto stop;

			struct sep_a9_blob_uapi im4m_arg;
			memset(&im4m_arg, 0, sizeof(im4m_arg));
			im4m_arg.length = (uint32_t)im4m_len;
			im4m_arg.data = (uint64_t)(uintptr_t)im4m;
			if (ioctl(ctrl_fd, SEP_A9_ARTS_INIT, &im4m_arg) != 0) {
				snprintf(err, sizeof(err), "SEP_A9_ARTS_INIT failed: %s", strerror(errno));
				goto stop;
			}
			sleep_ms(1000);

			if (wait_for_endpoint_fd(ctrl_fd, "sbio", 5000ULL, err, sizeof(err)) != 0)
				goto stop;
			if (ioctl(ctrl_fd, SEP_A9_SBIO_INIT) != 0) {
				snprintf(err, sizeof(err), "SEP_A9_SBIO_INIT failed: %s", strerror(errno));
				goto stop;
			}
			if (sep_ctrl_get_status(ctrl_fd, &st, err, sizeof(err)) != 0)
				goto stop;
			if (!(st.flags & SEP_A9_ST_SBIO_READY)) {
				snprintf(err, sizeof(err), "sbio did not become ready");
				goto stop;
			}
			log_msg("sbio READY");

			if (sysfs_write_text(SENSOR_SPI_DIR, "prepare_sensor", "1\n", err, sizeof(err)) != 0)
				goto stop;
			char *sr = NULL;
			if (sysfs_read_text(SENSOR_SPI_DIR, "session_ready", &sr, err, sizeof(err)) != 0)
				goto stop;
			trim_trailing(sr);
			bool m_ok = (strcmp(sr, "1") == 0);
			free(sr);
			if (!m_ok) {
				snprintf(err, sizeof(err), "Mesa sensor session failed to prepare");
				goto stop;
			}
			log_msg("SENSOR READY");
		} else {
			if (!(st.flags & SEP_A9_ST_SBIO_READY)) {
				snprintf(err, sizeof(err),
					 "SEP already booted but sbio is not ready; cold reboot required");
				goto stop;
			}
			char *sr = NULL;
			if (sysfs_read_text(SENSOR_SPI_DIR, "session_ready", &sr, err, sizeof(err)) != 0)
				goto stop;
			trim_trailing(sr);
			bool m_ok = (strcmp(sr, "1") == 0);
			free(sr);
			if (!m_ok) {
				snprintf(err, sizeof(err),
					 "SEP already booted but Mesa sensor is not ready; cold reboot required");
				goto stop;
			}
		}

		if (sep_ctrl_get_status(ctrl_fd, &st, err, sizeof(err)) != 0)
			goto stop;
		if (st.flags & (SEP_A9_ST_SAVE_ABORTED | SEP_A9_ST_SAVE_OVERFLOW)) {
			snprintf(err, sizeof(err),
				 "SEP SAVE fault before keybag setup (flags=0x%x faults=%u); cold reboot required",
				 st.flags, st.save_faults);
			goto stop;
		}
		if (st.save_count != 0U) {
			snprintf(err, sizeof(err),
				 "SEP already handled ART SAVEs (save_count=%u); cold reboot required before rerunning bring-up",
				 st.save_count);
			goto stop;
		}

		/* 5. Grant explicit kernel persistence mode (strictly after disk guard) */
		if (dualboot) {
			/* Ensure latch is active even if SEP was pre-booted with save_count==0. */
			if (booted &&
			    dualboot_fault_latch_set(state_dfd, "sep-shared-nvram-in-progress\n",
						     err, sizeof(err)) != 0)
				goto stop;
			if (!(st.flags & SEP_A9_ST_SHARED_NVRAM)) {
				struct sep_a9_shared_nvram_uapi consent;
				memset(&consent, 0, sizeof(consent));
				memcpy(consent.confirm, SEP_A9_SHARED_NVRAM_CONFIRM,
				       SEP_A9_SHARED_NVRAM_LEN);
				if (ioctl(ctrl_fd, SEP_A9_SET_SHARED_NVRAM, &consent) != 0) {
					snprintf(err, sizeof(err),
						 "SEP_A9_SET_SHARED_NVRAM failed: %s", strerror(errno));
					goto stop;
				}
			}
			if (sep_ctrl_get_status(ctrl_fd, &st, err, sizeof(err)) != 0)
				goto stop;
			if (!(st.flags & SEP_A9_ST_SHARED_NVRAM) ||
			    (st.flags & SEP_A9_ST_NVRAM_FAULTED)) {
				snprintf(err, sizeof(err),
					 "failed to enter healthy shared-NVRAM mode (flags=0x%x)", st.flags);
				goto stop;
			}
		} else {
			if (!(st.flags & SEP_A9_ST_XART_NO_IOS)) {
				struct sep_a9_no_ios_uapi consent;
				memset(&consent, 0, sizeof(consent));
				memcpy(consent.confirm, SEP_A9_NO_IOS_CONFIRM, SEP_A9_NO_IOS_LEN);
				if (ioctl(ctrl_fd, SEP_A9_SET_NO_IOS, &consent) != 0) {
					snprintf(err, sizeof(err), "SEP_A9_SET_NO_IOS failed: %s", strerror(errno));
					goto stop;
				}
			}
			if (sep_ctrl_get_status(ctrl_fd, &st, err, sizeof(err)) != 0)
				goto stop;
			if (!(st.flags & SEP_A9_ST_XART_NO_IOS)) {
				snprintf(err, sizeof(err), "failed to set xart-no-ios consent");
				goto stop;
			}
		}
	}

	/* 6. Start independent art-keeper daemon in no-iOS mode only (dualboot commits in-kernel) */
	if (!dualboot) {
		if (run_systemctl("start", "orchard-art-keeper.service", NULL) != 0) {
			snprintf(err, sizeof(err), "failed to start orchard-art-keeper.service");
			goto stop;
		}
		if (run_systemctl("is-active", "--quiet", "orchard-art-keeper.service") != 0) {
			snprintf(err, sizeof(err), "orchard-art-keeper.service failed to stay active");
			goto stop;
		}
	}

	/* 7. Initialize/load and unlock the Linux SKS system keybag */
	{
		if (wait_for_endpoint_fd(ctrl_fd, "sks ", 5000ULL, err, sizeof(err)) != 0)
			goto stop;

		const struct boot_sks_ops *sks_ops = dualboot ? &DEFAULT_DUALBOOT_SKS_OPS
							      : &DEFAULT_SKS_OPS;
		uint8_t body[2048];
		size_t body_len = 0;
		struct sks_reply rep;
		uint8_t *raw = NULL;
		size_t raw_len = 0;

		if (sks_body_get_capabilities(body, sizeof(body), &body_len) != 0 ||
		    sks_exchange_ops(ctrl_fd, "capabilities", SKS_GET_CAPS, body, body_len,
				     1, 0, sks_ops, &rep, &raw, &raw_len, err, sizeof(err)) != 0)
			goto stop;
		uint64_t caps_word = rep.has_word ? rep.word : 0;
		touchid_wipe(raw, raw_len);
		free(raw);
		if (caps_word < 1U) {
			snprintf(err, sizeof(err), "unexpected SKS capabilities word %llu",
				 (unsigned long long)caps_word);
			goto stop;
		}

		if (sks_body_set_env(0, 0, body, sizeof(body), &body_len) != 0 ||
		    sks_exchange_ops(ctrl_fd, "set_env", SKS_SET_ENV, body, body_len,
				     2, 0, sks_ops, &rep, &raw, &raw_len, err, sizeof(err)) != 0)
			goto stop;
		touchid_wipe(raw, raw_len);
		free(raw);

		uint8_t qbody[64];
		size_t qbody_len = 0;
		if (sks_body_change_lock_state(0, -1, NULL, 0, SKS_CLIENT,
					       qbody, sizeof(qbody), &qbody_len) != 0 ||
		    sks_exchange_ops(ctrl_fd, "query_initial", SKS_CHANGE_LOCK, qbody, qbody_len,
				     2, -3, sks_ops, &rep, &raw, &raw_len, err, sizeof(err)) != 0)
			goto stop;
		touchid_wipe(raw, raw_len);
		free(raw);

		int32_t handle = 0;
		if (init_keybag) {
			static const uint8_t intent_marker[] = "pending-keybag-create\n";
			if (write_new_private_at(state_dfd, "keybag.intent",
						 intent_marker, sizeof(intent_marker) - 1U,
						 err, sizeof(err)) != 0 ||
			    fsync(state_dfd) != 0) {
				if (!err[0])
					snprintf(err, sizeof(err), "fsync state dir for keybag.intent failed: %s",
						 strerror(errno));
				goto stop;
			}
			if (sks_body_create(NULL, 0, SKS_BAG_SYSTEM, -1, SKS_CLIENT, NULL, 0,
					    body, sizeof(body), &body_len) != 0 ||
			    sks_exchange_ops(ctrl_fd, "create_keybag", SKS_CREATE, body, body_len,
					     2, 0, sks_ops, &rep, &raw, &raw_len, err, sizeof(err)) != 0)
				goto stop;
			handle = rep.has_handle ? rep.handle : -1;
			touchid_wipe(raw, raw_len);
			free(raw);
			if (handle < 1) {
				snprintf(err, sizeof(err), "unexpected created keybag handle %d", handle);
				goto stop;
			}

			if (sks_body_copy_keybag(handle, SKS_CLIENT, body, sizeof(body), &body_len) != 0 ||
			    sks_exchange_ops(ctrl_fd, "copy_keybag", SKS_COPY, body, body_len,
					     2, 0, sks_ops, &rep, &raw, &raw_len, err, sizeof(err)) != 0)
				goto stop;
			if (!rep.blob || sks_bag_is_anchored(rep.blob_len) ||
			    rep.blob_len < 4U || memcmp(rep.blob, "DATA", 4) != 0) {
				snprintf(err, sizeof(err),
					 "copied keybag is not a full DATA blob (len=%zu)", rep.blob_len);
				touchid_wipe(raw, raw_len);
				free(raw);
				goto stop;
			}
			int wrc = atomic_create_private_at(state_dfd, "keybag.bin",
							   rep.blob, rep.blob_len, err, sizeof(err));
			size_t saved_len = rep.blob_len;
			touchid_wipe(raw, raw_len);
			free(raw);
			if (wrc != 0)
				goto stop;
			if (unlink_if_exists_at(state_dfd, "keybag.intent", err, sizeof(err)) != 0 ||
			    fsync(state_dfd) != 0) {
				if (!err[0])
					snprintf(err, sizeof(err), "failed to clear keybag.intent: %s",
						 strerror(errno));
				goto stop;
			}
			log_msg("created and saved %s/keybag.bin (%zu bytes)", TOUCHID_STATE_DIR, saved_len);
		} else {
			size_t lcap = 32U + bag_len + 4U;
			uint8_t *lbody = malloc(lcap);
			if (!lbody) {
				snprintf(err, sizeof(err), "out of memory building load_keybag");
				goto stop;
			}
			size_t lbody_len = 0;
			int brc = sks_body_load_keybag(bag, bag_len, SKS_CLIENT, lbody, lcap, &lbody_len);
			int xrc = (brc == 0) ?
				sks_exchange_ops(ctrl_fd, "load_keybag", SKS_LOAD, lbody, lbody_len,
						 2, 0, sks_ops, &rep, &raw, &raw_len, err, sizeof(err)) :
				-1;
			touchid_wipe(lbody, lcap);
			free(lbody);
			if (brc != 0) {
				snprintf(err, sizeof(err), "failed to build load_keybag body");
				goto stop;
			}
			if (xrc != 0)
				goto stop;
			handle = rep.has_handle ? rep.handle : -1;
			touchid_wipe(raw, raw_len);
			free(raw);
			if (handle != 1) {
				snprintf(err, sizeof(err), "unexpected keybag handle %d", handle);
				goto stop;
			}
		}

		if (sks_body_set_system(handle, 0, NULL, 0, SKS_CLIENT, body, sizeof(body), &body_len) != 0 ||
		    sks_exchange_ops(ctrl_fd, "set_system", SKS_SET_SYSTEM, body, body_len,
				     2, 0, sks_ops, &rep, &raw, &raw_len, err, sizeof(err)) != 0)
			goto stop;
		touchid_wipe(raw, raw_len);
		free(raw);

		if (sks_exchange_ops(ctrl_fd, "query_unlocked", SKS_CHANGE_LOCK, qbody, qbody_len,
				     2, 0, sks_ops, &rep, &raw, &raw_len, err, sizeof(err)) != 0)
			goto stop;
		bool unlocked = rep.has_lock_state &&
				((rep.lock_state & 1U) == 0U) &&
				((rep.lock_state & 4U) != 0U);
		uint32_t lstate = rep.lock_state;
		touchid_wipe(raw, raw_len);
		free(raw);
		if (!unlocked) {
			snprintf(err, sizeof(err),
				 "SKS keybag is not unlocked after set_system (lock_state=0x%x)", lstate);
			goto stop;
		}
		if (dualboot) {
			struct sep_a9_status_uapi st;
			if (sep_ctrl_get_status(ctrl_fd, &st, err, sizeof(err)) != 0)
				goto stop;
			if (st.flags & (SEP_A9_ST_NVRAM_FAULTED | SEP_A9_ST_SAVE_ABORTED)) {
				snprintf(err, sizeof(err),
					 "shared-NVRAM ART commit faulted during keybag unlock (err=%d stage=%u moved=0x%x)",
					 st.nvram_last_err, st.nvram_last_stage, st.nvram_moved_mask);
				goto stop;
			}
			log_msg("dualboot: keybag unlocked with %u scoped NVRAM ART commit(s) (moved=0x%x)",
				st.nvram_commits, st.nvram_moved_mask);
		}
	}

	/* 8. Reload saved biometrics (no-iOS) or open session-only Mode A window (dualboot) */
	int restored = 0;
	if (dualboot) {
		if (dualboot_enable_fresh_session_ops(ctrl_fd, SENSOR_SPI_DIR,
						      TOUCHID_BIO_DEV,
						      &DEFAULT_DUALBOOT_BIO_OPS,
						      err, sizeof(err)) != 0)
			goto stop;
		dualboot_fresh_armed = true;
		log_msg("dualboot: Mode A session-only Touch ID enabled (0x55/0x56/0x0d/c0 blocked)");
	} else {
		restored = restore_or_allow_fresh_ops(state_dfd, ctrl_fd, SENSOR_SPI_DIR,
						      TOUCHID_BIO_DEV, &DEFAULT_BOOT_BIO_OPS,
						      err, sizeof(err));
		if (restored < 0)
			goto stop;
	}

	/* 9. Confirm sensor_present=1 and positive capacity, then clear dualboot latch */
	{
		char *cap = NULL, *present = NULL;
		uint64_t ready_deadline = monotonic_ms() + 2000ULL;
		for (;;) {
			if (sysfs_read_text(SEP_BIO_SYSFS_DIR, "sensor_present", &present, err, sizeof(err)) != 0)
				goto stop;
			trim_trailing(present);
			if (strcmp(present, "1") == 0)
				break;
			uint64_t now = monotonic_ms();
			if (now >= ready_deadline) {
				snprintf(err, sizeof(err),
					 "Touch ID sensor not present after bring-up (sensor_present=%s)", present);
				free(present);
				goto stop;
			}
			free(present);
			present = NULL;
			uint64_t rem = ready_deadline - now;
			sleep_ms(rem < 100ULL ? (unsigned int)rem : 100U);
		}
		if (sysfs_read_text(SEP_BIO_SYSFS_DIR, "enroll_capacity", &cap, err, sizeof(err)) != 0) {
			free(present);
			goto stop;
		}
		trim_trailing(cap);
		if (atoi(cap) <= 0) {
			snprintf(err, sizeof(err),
				 "Touch ID enroll_capacity is not positive after bring-up (enroll_capacity=%s)",
				 cap);
			free(cap);
			free(present);
			goto stop;
		}
		if (dualboot) {
			/*
			 * Re-verify full >=2000 ms quiescence AFTER enroll_fresh_allow's
			 * kernel 0x6e transaction and explicitly refuse any unanswered
			 * SAVE_PENDING before clearing the persistent fault latch.
			 */
			if (wait_shared_nvram_quiet_fd(ctrl_fd, 30000ULL, err, sizeof(err)) != 0) {
				free(cap);
				free(present);
				goto stop;
			}
			struct sep_a9_status_uapi st;
			if (sep_ctrl_get_status(ctrl_fd, &st, err, sizeof(err)) != 0) {
				free(cap);
				free(present);
				goto stop;
			}
			if (!(st.flags & SEP_A9_ST_SHARED_NVRAM) ||
			    sep_status_has_dualboot_fault(st.flags) ||
			    st.nvram_commits != 2U) {
				snprintf(err, sizeof(err),
					 "dualboot: shared-NVRAM not quiescent/sealed before latch release (flags=0x%x commits=%u err=%d stage=%u moved=0x%x)",
					 st.flags, st.nvram_commits,
					 st.nvram_last_err,
					 st.nvram_last_stage, st.nvram_moved_mask);
				free(cap);
				free(present);
				goto stop;
			}
			if (dualboot_fault_latch_clear(state_dfd, err, sizeof(err)) != 0) {
				free(cap);
				free(present);
				goto stop;
			}
		}
		log_msg("Touch ID READY: sensor_present=%s enroll_capacity=%s restored=%d",
			present, cap, restored);
		free(cap);
		free(present);
	}

	ret = 0;

stop:
	if (ret != 0 && dualboot_fresh_armed)
		dualboot_revoke_fresh_session(SENSOR_SPI_DIR);
	if (ret != 0 && err[0])
		fprintf(stderr, "orchard-touchid-boot: STOP: %s\n", err);
	if (ctrl_fd >= 0)
		close(ctrl_fd);
	if (bag) {
		touchid_wipe(bag, bag_len);
		free(bag);
	}
	if (art) {
		touchid_wipe(art, art_len);
		free(art);
	}
	free(im4m);
	close(lock_fd);
	close(state_dfd);
	return ret;
}

enum fault_latch_action {
	FAULT_LATCH_SET = 0,
	FAULT_LATCH_CLEAR,
	FAULT_LATCH_SYNC,
};

static int manage_dualboot_fault_latch(enum fault_latch_action action)
{
	char err[512];
	err[0] = '\0';

	umask(0077);
	if (geteuid() != 0) {
		fprintf(stderr, "orchard-touchid-boot: STOP: must run as root\n");
		return 1;
	}
	int state_dfd = open_private_dir(TOUCHID_STATE_DIR, err, sizeof(err));
	if (state_dfd < 0) {
		fprintf(stderr, "orchard-touchid-boot: STOP: %s\n", err);
		return 1;
	}
	if (check_persistent_dir_fd(state_dfd, TOUCHID_STATE_DIR, err, sizeof(err)) != 0) {
		fprintf(stderr, "orchard-touchid-boot: STOP: %s\n", err);
		close(state_dfd);
		return 1;
	}
	int lock_fd = openat(state_dfd, ".boot.lock",
			     O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
	if (lock_fd < 0) {
		fprintf(stderr, "orchard-touchid-boot: STOP: open .boot.lock failed: %s\n",
			strerror(errno));
		close(state_dfd);
		return 1;
	}
	struct stat lst;
	if (fstat(lock_fd, &lst) != 0 || !S_ISREG(lst.st_mode) || lst.st_uid != geteuid()) {
		fprintf(stderr, "orchard-touchid-boot: STOP: invalid .boot.lock file\n");
		close(lock_fd);
		close(state_dfd);
		return 1;
	}
	while (flock(lock_fd, LOCK_EX) != 0) {
		if (errno == EINTR)
			continue;
		fprintf(stderr, "orchard-touchid-boot: STOP: flock .boot.lock failed: %s\n",
			strerror(errno));
		close(lock_fd);
		close(state_dfd);
		return 1;
	}

	int rc = 0;
	if (action == FAULT_LATCH_SET) {
		rc = dualboot_fault_latch_set(state_dfd, "kernel-nvram-fault\n", err, sizeof(err));
		if (rc == 0)
			log_msg("latched %s/%s after shared-NVRAM fault",
				TOUCHID_STATE_DIR, TOUCHID_FAULT_LATCH);
	} else if (action == FAULT_LATCH_SYNC) {
		int cfd = open(TOUCHID_CTRL_DEV, O_RDWR | O_CLOEXEC);
		if (cfd >= 0) {
			struct sep_a9_status_uapi st;
			if (sep_ctrl_get_status(cfd, &st, err, sizeof(err)) != 0) {
				close(cfd);
				rc = -1;
			} else {
				close(cfd);
				if (sep_status_has_dualboot_fault(st.flags)) {
					rc = dualboot_fault_latch_set(state_dfd,
								      "shutdown-nvram-fault-sync\n",
								      err, sizeof(err));
					if (rc == 0)
						log_msg("latched %s/%s on service stop (flags=0x%x)",
							TOUCHID_STATE_DIR, TOUCHID_FAULT_LATCH,
							st.flags);
				}
			}
		} else if (errno != ENOENT) {
			snprintf(err, sizeof(err), "open %s failed: %s",
				 TOUCHID_CTRL_DEV, strerror(errno));
			rc = -1;
		}
	} else {
		int cfd = open(TOUCHID_CTRL_DEV, O_RDWR | O_CLOEXEC);
		if (cfd >= 0) {
			struct sep_a9_status_uapi st;
			if (sep_ctrl_get_status(cfd, &st, err, sizeof(err)) != 0) {
				close(cfd);
				rc = -1;
			} else {
				close(cfd);
				if (sep_status_has_dualboot_fault(st.flags)) {
					snprintf(err, sizeof(err),
						 "refusing to clear fault latch while current boot is faulted or SAVE is unanswered (flags=0x%x); "
						 "boot iPadOS first, then cold-boot Linux",
						 st.flags);
					rc = -1;
				}
			}
		} else if (errno != ENOENT) {
			snprintf(err, sizeof(err), "open %s failed: %s",
				 TOUCHID_CTRL_DEV, strerror(errno));
			rc = -1;
		}
		if (rc == 0) {
			rc = dualboot_fault_latch_clear(state_dfd, err, sizeof(err));
			if (rc == 0)
				log_msg("cleared %s/%s", TOUCHID_STATE_DIR, TOUCHID_FAULT_LATCH);
		}
	}
	if (rc != 0 && err[0])
		fprintf(stderr, "orchard-touchid-boot: STOP: %s\n", err);
	close(lock_fd);
	close(state_dfd);
	return rc == 0 ? 0 : 1;
}

int main(int argc, char **argv)
{
	if (argc == 2 && strcmp(argv[1], "--self-test") == 0) {
		if (touchid_common_self_test() != 0 || sks_self_test() != 0) {
			fprintf(stderr, "orchard-touchid-boot: self-test FAILED\n");
			return 1;
		}
		printf("orchard-touchid-boot: self-test ok (20 golden SKS images, replies, crypto, OBIO)\n");
		return 0;
	}
	if (argc == 2 && strcmp(argv[1], "--latch-dualboot-fault") == 0)
		return manage_dualboot_fault_latch(FAULT_LATCH_SET);
	if (argc == 2 && strcmp(argv[1], "--clear-dualboot-fault") == 0)
		return manage_dualboot_fault_latch(FAULT_LATCH_CLEAR);
	if (argc == 2 && strcmp(argv[1], "--sync-dualboot-fault") == 0)
		return manage_dualboot_fault_latch(FAULT_LATCH_SYNC);

	bool init_keybag = false;
	bool dualboot = false;
	bool qualify_linux_only = false;
	for (int i = 1; i < argc; i++) {
		if (strcmp(argv[i], "--init-keybag") == 0) {
			init_keybag = true;
		} else if (strcmp(argv[i], "--dualboot") == 0) {
			dualboot = true;
		} else if (strcmp(argv[i], "--qualify-linux-only") == 0) {
			qualify_linux_only = true;
		} else {
			fprintf(stderr,
				"orchard-touchid-boot: STOP: usage: %s [--dualboot [--qualify-linux-only]] [--init-keybag] | --latch-dualboot-fault | --clear-dualboot-fault | --sync-dualboot-fault | --self-test\n",
				argv[0]);
			return 1;
		}
	}
	if (qualify_linux_only && !dualboot) {
		fprintf(stderr, "orchard-touchid-boot: STOP: --qualify-linux-only requires --dualboot\n");
		return 1;
	}
	return boot_run(init_keybag, dualboot, qualify_linux_only);
}
#endif /* TOUCHID_UNIT_TEST */
