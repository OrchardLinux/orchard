// SPDX-License-Identifier: GPL-2.0-only
/*
 * Durable filesystem-backed SEP Anti-Replay Token (ART) keeper for no-iOS
 * Apple A8/T7000 Linux systems. Writes ZERO bytes to Apple NVRAM (asp0n8).
 *
 * Storage layout inside <store_dir> (owned by caller/root, mode 0700):
 *   .lock               Advisory flock(2) exclusive lock file (mode 0600)
 *   art-<counter>.der   Immutable counter-named DER token (mode 0600)
 *   state               Atomic state file:
 *                         "acked <counter> <req_id>\n"
 *                         "answering <counter> <req_id>\n"
 *
 * Durability protocol per SEP arts SAVE (0x14):
 *   1. Wait for a pending SAVE event via poll(2) on /dev/sep-a9 and read
 *      SEP_A9_GET_STATUS + atomic SEP_A9_ART_SAVE_READ.
 *   2. Parse canonical DER (up to 4096 bytes), verify exact 20-byte ticket hash,
 *      fixed prefix, strictly higher main counter, and permitted monotonic
 *      subcounters (or reconcile a byte-identical pending generation if
 *      recovering from an 'answering' crash window).
 *   3. Write .art-<counter>.der.tmp.<pid>.<seq> via openat(O_EXCL|O_NOFOLLOW,
 *      0600), fsync(fd), renameat -> art-<counter>.der, fsync(dirfd). Never
 *      overwrite an existing immutable art-<counter>.der with different bytes.
 *   4. Reopen art-<counter>.der (evicting page cache) and verify byte-for-byte.
 *   5. Atomically write state = "answering <counter> <req_id>\n".
 *   6. Send SEP_A9_ART_SAVE_REPLY (SAVED, req_id) via ioctl (retrying
 *      transient -EBUSY TX FIFO full responses for a bounded window).
 *   7. Only on success: atomically write state = "acked <counter> <req_id>\n".
 *      On failure: leave state = "answering" and exit non-zero without rolling
 *      back; a subsequent restart reconciles the same pending generation.
 *
 * Commands:
 *   art-keeper bootstrap [--allow-volatile] [--expect-hash HEX40] <store_dir> <initial_art.der>
 *   art-keeper current   [--allow-volatile] [--expect-hash HEX40] <store_dir>
 *   art-keeper serve     [--allow-volatile] [--expect-hash HEX40] <store_dir> [MAX_SAVES (0 = unlimited)]
 *
 * Environment:
 *   ART_SEP_DEV  SEP control device path (default /dev/sep-a9)
 *   ART_ALLOW    space-separated allowed subcounter tags in hex (default "c0 c1 c3",
 *                or "all" for dedicated no-iOS persistent confirmation)
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <linux/magic.h>
#include <poll.h>
#include <signal.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <sys/vfs.h>
#include <time.h>
#include <unistd.h>

#include "touchid-common.h"

#ifndef OVERLAYFS_SUPER_MAGIC
#define OVERLAYFS_SUPER_MAGIC 0x794c7630
#endif

#define PAGE 0x4000
#define SLOTS 4
/* Match kernel SEP_ARTS_DER_MAX (drivers/soc/apple/sep-a9.c). */
#define TOKEN_MAX 4096

typedef uint8_t u8;
typedef uint32_t u32;

/*
 * Value-safe parsed token representation: stores byte offsets into der[] rather
 * than interior pointers so struct assignment (`live = nw`) never creates
 * dangling pointers.
 */
struct token {
	u8 der[TOKEN_MAX];
	size_t len;
	unsigned long long counter;
	size_t hash_off;	/* 20-byte SHA-1 of boot ticket */
	size_t head_end;	/* end of fixed prefix before subcounter SET */
	size_t set_off;		/* start of subcounter SET content */
	size_t set_len;
};

static volatile sig_atomic_t stop_requested;
static const char *sep_dev_path;
static const char *allow_tags;
static unsigned tmp_seq;

static void on_signal(int sig)
{
	(void)sig;
	stop_requested = 1;
}

static __attribute__((noreturn, format(printf, 1, 2))) void die(const char *fmt, ...)
{
	va_list ap;

	va_start(ap, fmt);
	fprintf(stderr, "STOP: ");
	vfprintf(stderr, fmt, ap);
	fprintf(stderr, "\n");
	va_end(ap);
	exit(1);
}

static int parse_hex20(const char *hex, u8 out[20])
{
	if (strlen(hex) != 40)
		return -1;
	for (size_t i = 0; i < 20; i++) {
		unsigned hi, lo;
		char c0 = hex[i * 2], c1 = hex[i * 2 + 1];

		if (c0 >= '0' && c0 <= '9')
			hi = (unsigned)(c0 - '0');
		else if (c0 >= 'a' && c0 <= 'f')
			hi = (unsigned)(c0 - 'a' + 10);
		else if (c0 >= 'A' && c0 <= 'F')
			hi = (unsigned)(c0 - 'A' + 10);
		else
			return -1;

		if (c1 >= '0' && c1 <= '9')
			lo = (unsigned)(c1 - '0');
		else if (c1 >= 'a' && c1 <= 'f')
			lo = (unsigned)(c1 - 'a' + 10);
		else if (c1 >= 'A' && c1 <= 'F')
			lo = (unsigned)(c1 - 'A' + 10);
		else
			return -1;

		out[i] = (u8)((hi << 4) | lo);
	}
	return 0;
}

static const u8 *der(const u8 **p, const u8 *end, u8 tag, size_t *len)
{
	const u8 *q = *p;
	size_t n;

	if (end - q < 2 || q[0] != tag)
		return NULL;
	n = q[1];
	q += 2;
	if (n == 0x81 && end - q >= 1 && q[0] >= 0x80) {
		n = q[0];
		q += 1;
	} else if (n == 0x82 && end - q >= 2 && q[0]) {
		n = ((size_t)q[0] << 8) | q[1];
		q += 2;
	} else if (n >= 0x80) {
		return NULL;
	}
	if ((size_t)(end - q) < n)
		return NULL;
	*len = n;
	*p = q + n;
	return q;
}

/*
 * Canonical DER unsigned integer (X.690):
 *   - non-empty, MSB of first octet clear (non-negative),
 *   - no redundant leading 0x00 octet (0x00 allowed as leading pad only when
 *     followed by an octet with MSB set),
 *   - value fits in unsigned 64-bit integer (at most 8 value octets, plus
 *     optional single leading 0x00 sign pad).
 */
static int der_uint_canon(const u8 *v, size_t n, unsigned long long *out)
{
	unsigned long long val = 0;

	if (n == 0 || n > 9)
		return 0;
	if (v[0] & 0x80)
		return 0;
	if (n > 1 && v[0] == 0x00 && (v[1] & 0x80) == 0)
		return 0;
	if (n == 9 && v[0] != 0x00)
		return 0;
	for (size_t i = 0; i < n; i++)
		val = (val << 8) | v[i];
	*out = val;
	return 1;
}

/* SEQ { INT 0, SEQ { INT counter, OCTETS hash(20), OCTETS, OCTETS, SET }, OCTETS mac(32) } */
static int token_parse(struct token *t)
{
	const u8 *p = t->der, *end = p + t->len, *q, *v, *sp, *se;
	size_t n;
	bool seen_tag[256] = { false };

	if (t->len < 10 || t->len > TOKEN_MAX)
		return 0;
	if (!(v = der(&p, end, 0x30, &n)) || p != end)
		return 0;
	p = v;
	if (!(v = der(&p, end, 0x02, &n)) || n != 1 || *v != 0 ||
	    !(q = der(&p, end, 0x30, &n)))
		return 0;
	end = p;
	if (!der(&p, t->der + t->len, 0x04, &n) || n != 32 || p != t->der + t->len)
		return 0;
	if (!(v = der(&q, end, 0x02, &n)) || !der_uint_canon(v, n, &t->counter))
		return 0;
	if (!(v = der(&q, end, 0x04, &n)) || n != 20)
		return 0;
	t->hash_off = (size_t)(v - t->der);
	if (!der(&q, end, 0x04, &n) || !der(&q, end, 0x04, &n))
		return 0;
	t->head_end = (size_t)(q - t->der);
	if (!(v = der(&q, end, 0x31, &t->set_len)) || q != end)
		return 0;
	t->set_off = (size_t)(v - t->der);

	/* Validate every subcounter TLV and canonical integer encoding at parse time. */
	sp = v;
	se = v + t->set_len;
	while (sp < se) {
		u8 tag = *sp;
		unsigned long long dummy;
		const u8 *sv;
		size_t sn;

		if (seen_tag[tag])
			return 0;
		seen_tag[tag] = true;
		sv = der(&sp, se, tag, &sn);
		if (!sv || !der_uint_canon(sv, sn, &dummy))
			return 0;
	}
	return sp == se;
}

static int tag_allowed(u8 tag)
{
	char want[4];
	const char *p = allow_tags;

	if (!strcmp(allow_tags, "all"))
		return 1;
	snprintf(want, sizeof(want), "%02x", tag);
	while ((p = strstr(p, want)) != NULL) {
		if ((p == allow_tags || p[-1] == ' ' || p[-1] == ',') &&
		    (!p[2] || p[2] == ' ' || p[2] == ','))
			return 1;
		p += 2;
	}
	return 0;
}

/*
 * Compare subcounter SETs between old and new tokens.
 * Returns:
 *    0 if every difference is an upward movement of an allowed canonical counter
 *    1 if a subcounter moved illegally (*bad_tag holds the offending tag, incl. 0x00)
 *   -1 on structural mismatch
 */
static int subcounter_check(const struct token *old, const struct token *nw, u8 *bad_tag)
{
	const u8 *a = old->der + old->set_off, *ae = a + old->set_len;
	const u8 *b = nw->der + nw->set_off, *be = b + nw->set_len;

	while (a < ae && b < be) {
		u8 ta = *a, tb = *b;
		size_t na, nb;
		const u8 *va = der(&a, ae, ta, &na);
		const u8 *vb = der(&b, be, tb, &nb);
		unsigned long long oval = 0, nval = 0;

		if (!va || !vb || ta != tb)
			return -1;
		if (na == nb && !memcmp(va, vb, na))
			continue;
		if (!tag_allowed(ta) ||
		    !der_uint_canon(va, na, &oval) ||
		    !der_uint_canon(vb, nb, &nval) ||
		    nval <= oval) {
			*bad_tag = ta;
			return 1;
		}
	}
	return (a == ae && b == be) ? 0 : -1;
}

static int write_all(int fd, const void *data, size_t len)
{
	const u8 *p = data;

	while (len) {
		ssize_t n = write(fd, p, len);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			return -1;
		}
		if (n == 0) {
			errno = EIO;
			return -1;
		}
		p += n;
		len -= (size_t)n;
	}
	return 0;
}

/*
 * Read an entire file up to max_len bytes (rejecting empty or > max_len).
 * Uses a max_len + 1 probe so an exact max_len file succeeds while max_len + 1
 * fails cleanly with EMSGSIZE.
 */
static int read_all_max(int fd, u8 *buf, size_t max_len, size_t *out_len)
{
	size_t got = 0;
	u8 extra;

	while (got < max_len) {
		ssize_t n = read(fd, buf + got, max_len - got);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			return -1;
		}
		if (n == 0)
			break;
		got += (size_t)n;
	}
	if (got == 0) {
		errno = ENODATA;
		return -1;
	}
	if (got == max_len) {
		for (;;) {
			ssize_t n = read(fd, &extra, 1);
			if (n < 0) {
				if (errno == EINTR)
					continue;
				return -1;
			}
			if (n > 0) {
				errno = EMSGSIZE;
				return -1;
			}
			break;
		}
	}
	*out_len = got;
	return 0;
}

static bool is_volatile_fs(unsigned long f_type)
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

static int open_store_dir(const char *dir, bool create, bool allow_volatile)
{
	struct stat st;
	struct statfs sfs;
	int dfd;

	if (create) {
		if (mkdir(dir, 0700) < 0 && errno != EEXIST)
			die("cannot create store dir '%s': %s", dir, strerror(errno));
	}
	dfd = open(dir, O_RDONLY | O_DIRECTORY | O_CLOEXEC | O_NOFOLLOW);
	if (dfd < 0)
		die("cannot open store dir '%s': %s", dir, strerror(errno));
	if (fstat(dfd, &st) < 0 || !S_ISDIR(st.st_mode))
		die("store '%s' is not a directory", dir);
	if (st.st_uid != geteuid())
		die("store dir '%s' owner uid %u does not match euid %u",
		    dir, (unsigned)st.st_uid, (unsigned)geteuid());
	if (create && (st.st_mode & 0077) != 0) {
		if (fchmod(dfd, 0700) < 0)
			die("cannot chmod store dir '%s': %s", dir, strerror(errno));
		if (fstat(dfd, &st) < 0)
			die("fstat '%s' failed: %s", dir, strerror(errno));
	}
	if ((st.st_mode & 0077) != 0)
		die("store dir '%s' has insecure permissions %04o (require 0700)",
		    dir, (unsigned)(st.st_mode & 0777));
	if (fstatfs(dfd, &sfs) < 0)
		die("fstatfs '%s' failed: %s", dir, strerror(errno));
	if (!allow_volatile && is_volatile_fs((unsigned long)sfs.f_type))
		die("store dir '%s' is on a volatile/non-persistent filesystem (f_type=%#lx); refusing to persist ARTs",
		    dir, (unsigned long)sfs.f_type);
	return dfd;
}

static int lock_store_dir(int dfd, const char *dir)
{
	struct stat st;
	int lfd = openat(dfd, ".lock", O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);

	if (lfd < 0)
		die("cannot open %s/.lock: %s", dir, strerror(errno));
	if (fstat(lfd, &st) < 0 || !S_ISREG(st.st_mode) || st.st_uid != geteuid())
		die("%s/.lock is not a regular file owned by current user", dir);
	if (flock(lfd, LOCK_EX | LOCK_NB) < 0)
		die("another art-keeper holds lock on '%s': %s", dir, strerror(errno));
	return lfd;
}

/* Unlink any stale temporary files left by a prior crash (caller holds .lock). */
static void cleanup_stale_tmps(int dfd)
{
	int dupfd = dup(dfd);
	DIR *d;
	struct dirent *ent;

	if (dupfd < 0)
		return;
	d = fdopendir(dupfd);
	if (!d) {
		close(dupfd);
		return;
	}
	rewinddir(d);
	while ((ent = readdir(d)) != NULL) {
		if (ent->d_name[0] == '.' && strstr(ent->d_name, ".tmp.") != NULL)
			(void)unlinkat(dfd, ent->d_name, 0);
	}
	closedir(d);
}

static int read_token_at(int dfd, const char *name, struct token *t)
{
	struct stat st;
	int fd = openat(dfd, name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);

	if (fd < 0)
		return -1;
	if (fstat(fd, &st) < 0 || !S_ISREG(st.st_mode)) {
		close(fd);
		errno = EINVAL;
		return -1;
	}
	memset(t, 0, sizeof(*t));
	if (read_all_max(fd, t->der, sizeof(t->der), &t->len) < 0) {
		int saved = errno;
		close(fd);
		errno = saved;
		return -1;
	}
	close(fd);
	return token_parse(t) ? 0 : -1;
}

static int read_token_path(const char *path, struct token *t)
{
	struct stat st;
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);

	if (fd < 0)
		return -1;
	if (fstat(fd, &st) < 0 || !S_ISREG(st.st_mode)) {
		close(fd);
		errno = EINVAL;
		return -1;
	}
	memset(t, 0, sizeof(*t));
	if (read_all_max(fd, t->der, sizeof(t->der), &t->len) < 0) {
		int saved = errno;
		close(fd);
		errno = saved;
		return -1;
	}
	close(fd);
	return token_parse(t) ? 0 : -1;
}

static int write_file_atomic_at(int dfd, const char *name,
				const void *data, size_t len,
				bool verify_readback, bool immutable)
{
	char tmp[128];
	int fd;

	if (immutable) {
		int efd = openat(dfd, name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
		if (efd >= 0) {
			struct stat est;
			u8 existing[TOKEN_MAX];
			size_t elen = 0;
			int ok = (fstat(efd, &est) == 0 && S_ISREG(est.st_mode) &&
				  len <= sizeof(existing) &&
				  read_all_max(efd, existing, sizeof(existing), &elen) == 0 &&
				  elen == len && memcmp(existing, data, len) == 0);
			close(efd);
			if (ok)
				return 0;
			errno = EEXIST;
			return -1;
		} else if (errno != ENOENT) {
			return -1;
		}
	}

	if (snprintf(tmp, sizeof(tmp), ".%s.tmp.%ld.%u",
		     name, (long)getpid(), ++tmp_seq) >= (int)sizeof(tmp)) {
		errno = ENAMETOOLONG;
		return -1;
	}

	fd = openat(dfd, tmp, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC | O_NOFOLLOW, 0600);
	if (fd < 0)
		return -1;
	if (write_all(fd, data, len) < 0 || fsync(fd) < 0) {
		int saved = errno;
		close(fd);
		(void)unlinkat(dfd, tmp, 0);
		errno = saved;
		return -1;
	}
	if (close(fd) < 0) {
		int saved = errno;
		(void)unlinkat(dfd, tmp, 0);
		errno = saved;
		return -1;
	}
	if (renameat(dfd, tmp, dfd, name) < 0) {
		int saved = errno;
		(void)unlinkat(dfd, tmp, 0);
		errno = saved;
		return -1;
	}
	if (fsync(dfd) < 0)
		return -1;

	if (verify_readback) {
		u8 check[TOKEN_MAX];
		size_t got = 0;

		if (len > sizeof(check)) {
			errno = EMSGSIZE;
			return -1;
		}
		fd = openat(dfd, name, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
		if (fd < 0)
			return -1;
		/* Best-effort page-cache drop so readback hits storage when supported. */
		(void)posix_fadvise(fd, 0, 0, POSIX_FADV_DONTNEED);
		if (read_all_max(fd, check, sizeof(check), &got) < 0) {
			int saved = errno;
			close(fd);
			errno = saved;
			return -1;
		}
		close(fd);
		if (got != len || memcmp(check, data, len) != 0) {
			errno = EIO;
			return -1;
		}
	}
	return 0;
}

static int read_state_at(int dfd, char *status, size_t status_cap,
			 unsigned long long *counter, unsigned *req_id)
{
	struct stat st;
	char buf[128];
	size_t n = 0;
	int fd = openat(dfd, "state", O_RDONLY | O_CLOEXEC | O_NOFOLLOW);

	if (fd < 0)
		return -1;
	if (fstat(fd, &st) < 0 || !S_ISREG(st.st_mode)) {
		close(fd);
		return -1;
	}
	if (read_all_max(fd, (u8 *)buf, sizeof(buf) - 1, &n) < 0) {
		close(fd);
		return -1;
	}
	close(fd);
	buf[n] = '\0';
	if (status_cap < 32)
		return -1;
	if (sscanf(buf, "%31s %llu %u", status, counter, req_id) != 3)
		return -1;
	return 0;
}

static int write_state_at(int dfd, const char *status,
			  unsigned long long counter, unsigned req_id)
{
	char buf[128];
	int n = snprintf(buf, sizeof(buf), "%s %llu %u\n", status, counter, req_id);

	if (n <= 0 || n >= (int)sizeof(buf))
		return -1;
	return write_file_atomic_at(dfd, "state", buf, (size_t)n, false, false);
}

static long long keeper_monotonic_ms(void)
{
	struct timespec ts;

	if (clock_gettime(CLOCK_MONOTONIC, &ts) < 0)
		return 0;
	return (long long)ts.tv_sec * 1000LL + ts.tv_nsec / 1000000LL;
}

#ifdef ART_KEEPER_MOCK_DIR

static int mock_read_status_line(char *buf, size_t cap)
{
	char path[PATH_MAX];
	int fd;
	size_t got = 0;

	if (snprintf(path, sizeof(path), "%s/arts-save-status", sep_dev_path) >= (int)sizeof(path))
		return -1;
	fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return -1;
	while (got + 1 < cap) {
		ssize_t n = read(fd, buf + got, cap - 1 - got);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			int saved = errno;
			close(fd);
			errno = saved;
			return -1;
		}
		if (n == 0)
			break;
		got += (size_t)n;
	}
	close(fd);
	if (got == 0) {
		errno = ENODATA;
		return -1;
	}
	buf[got] = '\0';
	return 0;
}

static int mock_parse_u(const char *s, const char *key, unsigned *out)
{
	const char *p = strstr(s, key);
	char *end;
	unsigned long v;

	if (!p)
		return 0;
	p += strlen(key);
	v = strtoul(p, &end, 10);
	if (end == p)
		return 0;
	*out = (unsigned)v;
	return 1;
}

static int sep_transport_open(void)
{
	return 0;
}

static void sep_transport_close(int fd)
{
	(void)fd;
}

static int sep_transport_get_status(int fd, struct sep_a9_status_uapi *st)
{
	char line[512];
	unsigned pending = 0, stored = 0, overflow = 0, valid = 0;
	unsigned requests = 0, faults = 0, replied = 0, aborted = 0;
	unsigned der_len = 0;

	(void)fd;
	memset(st, 0, sizeof(*st));
	if (mock_read_status_line(line, sizeof(line)) < 0)
		return -1;
	if (!mock_parse_u(line, "pending=", &pending) ||
	    !mock_parse_u(line, "stored=", &stored) ||
	    !mock_parse_u(line, "overflow=", &overflow) ||
	    !mock_parse_u(line, "last_valid=", &valid) ||
	    !mock_parse_u(line, "last_der_len=", &der_len) ||
	    !mock_parse_u(line, "requests=", &requests) ||
	    !mock_parse_u(line, "faults=", &faults) ||
	    !mock_parse_u(line, "reply_sent=", &replied) ||
	    !mock_parse_u(line, "aborted=", &aborted)) {
		errno = EPROTO;
		return -1;
	}
	st->version = SEP_A9_IFACE_VERSION;
	st->flags = SEP_A9_ST_XART_NO_IOS;
	if (pending)
		st->flags |= SEP_A9_ST_SAVE_PENDING;
	if (overflow)
		st->flags |= SEP_A9_ST_SAVE_OVERFLOW;
	if (valid)
		st->flags |= SEP_A9_ST_SAVE_VALID;
	if (replied)
		st->flags |= SEP_A9_ST_SAVE_REPLY_SENT;
	if (aborted)
		st->flags |= SEP_A9_ST_SAVE_ABORTED;
	st->save_count = requests;
	st->save_stored = stored;
	st->save_faults = faults;
	st->save_der_len = der_len;
	return 0;
}

static ssize_t sep_transport_read_save(int fd, u8 *buf, size_t cap,
				       struct sep_a9_art_save_uapi *meta)
{
	char path[PATH_MAX];
	int sfd;
	size_t got = 0;

	(void)fd;
	(void)meta;
	if (snprintf(path, sizeof(path), "%s/arts-save", sep_dev_path) >= (int)sizeof(path))
		return -1;
	sfd = open(path, O_RDONLY | O_CLOEXEC);
	if (sfd < 0)
		return -1;
	while (got < cap) {
		ssize_t n = read(sfd, buf + got, cap - got);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			int saved = errno;
			close(sfd);
			errno = saved;
			return -1;
		}
		if (n == 0)
			break;
		got += (size_t)n;
	}
	close(sfd);
	return (ssize_t)got;
}

static int sep_transport_send_saved(int fd, unsigned req_id)
{
	char path[PATH_MAX], msg[32];
	long long deadline = keeper_monotonic_ms() + 5000LL;
	int n;

	(void)fd;
	if (snprintf(path, sizeof(path), "%s/arts-save-reject", sep_dev_path) >= (int)sizeof(path)) {
		errno = ENAMETOOLONG;
		return -1;
	}
	n = snprintf(msg, sizeof(msg), "saved %u\n", req_id);
	if (n <= 0 || n >= (int)sizeof(msg)) {
		errno = EINVAL;
		return -1;
	}
	for (;;) {
		int rfd = open(path, O_WRONLY | O_CLOEXEC);
		ssize_t w;
		int saved_errno;

		if (rfd < 0) {
			if (errno == EINTR && keeper_monotonic_ms() < deadline)
				continue;
			return -1;
		}
		w = write(rfd, msg, (size_t)n);
		saved_errno = errno;
		close(rfd);
		if (w == n)
			return 0;
		if (w < 0 && (saved_errno == EBUSY || saved_errno == EINTR)) {
			if (keeper_monotonic_ms() >= deadline) {
				errno = saved_errno;
				return -1;
			}
			usleep(50000);
			continue;
		}
		errno = (w >= 0) ? EIO : saved_errno;
		return -1;
	}
}

static void sep_transport_wait(int fd)
{
	(void)fd;
	usleep(5000);
}

#else

static int sep_transport_open(void)
{
	return open(sep_dev_path, O_RDWR | O_CLOEXEC);
}

static void sep_transport_close(int fd)
{
	if (fd >= 0)
		close(fd);
}

static int sep_transport_get_status(int fd, struct sep_a9_status_uapi *st)
{
	memset(st, 0, sizeof(*st));
	for (;;) {
		if (ioctl(fd, SEP_A9_GET_STATUS, st) == 0)
			return 0;
		if (errno == EINTR)
			continue;
		return -1;
	}
}

static ssize_t sep_transport_read_save(int fd, u8 *buf, size_t cap,
				       struct sep_a9_art_save_uapi *meta)
{
	memset(meta, 0, sizeof(*meta));
	meta->data_len = (uint32_t)cap;
	meta->data = (uint64_t)(uintptr_t)buf;
	for (;;) {
		if (ioctl(fd, SEP_A9_ART_SAVE_READ, meta) == 0)
			return (ssize_t)meta->data_len;
		if (errno == EINTR)
			continue;
		return -1;
	}
}

/*
 * Acknowledge SAVE to kernel, retrying transient -EBUSY (TX FIFO full) until
 * a monotonic 5-second deadline expires.
 */
static int sep_transport_send_saved(int fd, unsigned req_id)
{
	struct sep_a9_art_reply_uapi rep;
	long long deadline = keeper_monotonic_ms() + 5000LL;

	memset(&rep, 0, sizeof(rep));
	rep.action = SEP_A9_ART_REPLY_SAVED;
	rep.generation = req_id;

	for (;;) {
		if (ioctl(fd, SEP_A9_ART_SAVE_REPLY, &rep) == 0)
			return 0;
		if (errno == EBUSY) {
			long long rem = deadline - keeper_monotonic_ms();
			if (rem <= 0) {
				errno = EBUSY;
				return -1;
			}
			usleep((useconds_t)((rem < 50 ? rem : 50) * 1000LL));
			continue;
		}
		return -1;
	}
}

static void sep_transport_wait(int fd)
{
	struct pollfd pfd;

	pfd.fd = fd;
	pfd.events = POLLIN;
	pfd.revents = 0;
	(void)poll(&pfd, 1, 250);
}

#endif

static void sd_notify_ready(void)
{
	const char *sock = getenv("NOTIFY_SOCKET");
	struct sockaddr_un addr;
	socklen_t addrlen;
	int fd;

	if (!sock || (sock[0] != '/' && sock[0] != '@'))
		return;
	memset(&addr, 0, sizeof(addr));
	addr.sun_family = AF_UNIX;
	size_t slen = strlen(sock);
	if (slen >= sizeof(addr.sun_path))
		return;
	memcpy(addr.sun_path, sock, slen);
	if (sock[0] == '@') {
		addr.sun_path[0] = '\0';
		addrlen = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + slen);
	} else {
		addrlen = (socklen_t)(offsetof(struct sockaddr_un, sun_path) + slen + 1);
	}
	fd = socket(AF_UNIX, SOCK_DGRAM | SOCK_CLOEXEC, 0);
	if (fd < 0)
		return;
	(void)sendto(fd, "READY=1", 7, MSG_NOSIGNAL, (struct sockaddr *)&addr, addrlen);
	close(fd);
}

static bool has_art_prefix_suffix(const char *name)
{
	size_t len = strlen(name);

	return strncmp(name, "art-", 4) == 0 && len > 8 &&
	       strcmp(name + len - 4, ".der") == 0;
}

static bool parse_art_filename_counter(const char *name, unsigned long long *out)
{
	char *end = NULL;
	unsigned long long v;

	if (!has_art_prefix_suffix(name))
		return false;
	if (name[4] < '0' || name[4] > '9')
		return false;
	errno = 0;
	v = strtoull(name + 4, &end, 10);
	if (errno || !end || strcmp(end, ".der") != 0)
		return false;
	*out = v;
	return true;
}

/*
 * Remove unacknowledged orphan art-<M>.der files (M > state.counter).
 * Because state = "answering <M>" is always durably committed before
 * send_saved_ack(), any file strictly above state.counter was left by a crash
 * between renaming art-<M>.der and updating state, and was never acknowledged
 * to the SEP. Caller holds .lock.
 */
static void cleanup_unacked_orphans(int dfd, unsigned long long state_counter)
{
	int dupfd = dup(dfd);
	DIR *d;
	struct dirent *ent;
	bool unlinked = false;

	if (dupfd < 0)
		return;
	d = fdopendir(dupfd);
	if (!d) {
		close(dupfd);
		return;
	}
	rewinddir(d);
	while ((ent = readdir(d)) != NULL) {
		unsigned long long c = 0;
		if (!parse_art_filename_counter(ent->d_name, &c))
			continue;
		if (c > state_counter) {
			if (unlinkat(dfd, ent->d_name, 0) == 0)
				unlinked = true;
		}
	}
	closedir(d);
	if (unlinked)
		(void)fsync(dfd);
}

static int cmd_bootstrap(const char *dir, const char *init_art,
			 bool allow_volatile,
			 bool has_expect_hash, const u8 expect_hash[20])
{
	struct token tok;
	char name[64];
	struct stat st;
	int dfd, lfd, dupfd;
	DIR *d;
	struct dirent *ent;

	if (read_token_path(init_art, &tok) < 0)
		die("initial ART '%s' is invalid DER", init_art);
	if (has_expect_hash && memcmp(tok.der + tok.hash_off, expect_hash, 20) != 0)
		die("initial ART '%s' ticket hash does not match expected IM4M hash", init_art);

	dfd = open_store_dir(dir, true, allow_volatile);
	lfd = lock_store_dir(dfd, dir);
	cleanup_stale_tmps(dfd);

	/* Refuse rollback if state already exists. */
	if (fstatat(dfd, "state", &st, AT_SYMLINK_NOFOLLOW) == 0 || errno != ENOENT)
		die("store '%s' already has state; refusing to overwrite or roll back", dir);

	/*
	 * Refuse rollback if any art-*.der already exists, except the single
	 * byte-identical token from an interrupted first bootstrap.
	 */
	snprintf(name, sizeof(name), "art-%llu.der", tok.counter);
	dupfd = dup(dfd);
	if (dupfd < 0)
		die("dup failed: %s", strerror(errno));
	d = fdopendir(dupfd);
	if (!d) {
		close(dupfd);
		die("fdopendir failed: %s", strerror(errno));
	}
	rewinddir(d);
	for (;;) {
		char found[NAME_MAX + 1];

		errno = 0;
		ent = readdir(d);
		if (!ent) {
			if (errno != 0) {
				int e = errno;
				closedir(d);
				die("readdir '%s' failed: %s", dir, strerror(e));
			}
			break;
		}
		if (!has_art_prefix_suffix(ent->d_name))
			continue;
		snprintf(found, sizeof(found), "%s", ent->d_name);
		if (strcmp(found, name) != 0) {
			closedir(d);
			die("store '%s' already contains '%s' without state; refusing to roll back",
			    dir, found);
		}
		struct token existing;
		if (read_token_at(dfd, found, &existing) < 0 ||
		    existing.len != tok.len ||
		    memcmp(existing.der, tok.der, tok.len) != 0) {
			closedir(d);
			die("store '%s' contains conflicting '%s' without state; refusing to overwrite",
			    dir, found);
		}
	}
	closedir(d);

	if (write_file_atomic_at(dfd, name, tok.der, tok.len, true, true) < 0)
		die("failed to durably store %s/%s: %s", dir, name, strerror(errno));
	if (write_state_at(dfd, "acked", tok.counter, 0) < 0)
		die("failed to write store state: %s", strerror(errno));

	printf("BOOTSTRAPPED counter=%llu len=%zu file=%s/%s\n",
	       tok.counter, tok.len, dir, name);
	close(lfd);
	close(dfd);
	return 0;
}

static int cmd_current(const char *dir, bool allow_volatile,
		       bool has_expect_hash, const u8 expect_hash[20])
{
	char status[32], name[64], path[PATH_MAX];
	unsigned long long counter = 0;
	unsigned req_id = 0;
	struct token tok;
	int dfd;

	/*
	 * Read-only inspection: state and art-<counter>.der are updated via
	 * atomic rename, so current runs lock-free even while `serve` holds
	 * .lock.
	 */
	dfd = open_store_dir(dir, false, allow_volatile);
	if (read_state_at(dfd, status, sizeof(status), &counter, &req_id) < 0)
		die("cannot read %s/state", dir);
	snprintf(name, sizeof(name), "art-%llu.der", counter);
	if (snprintf(path, sizeof(path), "%s/%s", dir, name) >= (int)sizeof(path))
		die("path too long");
	if (read_token_at(dfd, name, &tok) < 0 || tok.counter != counter)
		die("stored token %s is missing or corrupt", path);
	if (has_expect_hash && memcmp(tok.der + tok.hash_off, expect_hash, 20) != 0)
		die("stored token %s ticket hash does not match expected IM4M hash", path);

	if (!strcmp(status, "answering"))
		fprintf(stderr, "WARN: last SAVE (req=%u counter=%llu) is AMBIGUOUS; do not roll back\n",
			req_id, counter);
	else if (strcmp(status, "acked") != 0)
		die("unknown state '%s'", status);

	printf("%s\n", path);
	close(dfd);
	return 0;
}

static int cmd_serve(const char *dir, unsigned max_saves, bool allow_volatile,
		     bool has_expect_hash, const u8 expect_hash[20])
{
	char status[32], name[64];
	unsigned long long counter = 0;
	unsigned req_id = 0, last_req = 0, handled = 0;
	struct token live;
	struct sep_a9_status_uapi init_st;
	bool live_answering;
	u8 *pages;
	int dfd, lfd, sep_fd;
	struct sigaction sa;

	dfd = open_store_dir(dir, false, allow_volatile);
	lfd = lock_store_dir(dfd, dir);
	cleanup_stale_tmps(dfd);

	if (read_state_at(dfd, status, sizeof(status), &counter, &req_id) < 0)
		die("cannot read %s/state (run bootstrap first)", dir);
	if (strcmp(status, "acked") != 0 && strcmp(status, "answering") != 0)
		die("refusing to start with unexpected state '%s'", status);
	live_answering = (!strcmp(status, "answering"));
	cleanup_unacked_orphans(dfd, counter);

	snprintf(name, sizeof(name), "art-%llu.der", counter);
	if (read_token_at(dfd, name, &live) < 0 || live.counter != counter)
		die("baseline token %s/%s is invalid", dir, name);
	if (has_expect_hash && memcmp(live.der + live.hash_off, expect_hash, 20) != 0)
		die("baseline token %s/%s ticket hash does not match expected IM4M hash", dir, name);

	sep_fd = sep_transport_open();
	if (sep_fd < 0)
		die("cannot open %s: %s", sep_dev_path, strerror(errno));
	if (sep_transport_get_status(sep_fd, &init_st) < 0)
		die("cannot query SEP status from %s: %s", sep_dev_path, strerror(errno));
	if (init_st.flags & (SEP_A9_ST_SHARED_NVRAM | SEP_A9_ST_NVRAM_OPT_IN |
			     SEP_A9_ST_NVRAM_FAULTED))
		die("refusing to run art-keeper in shared-NVRAM/dualboot mode (flags=0x%x)",
		    init_st.flags);
	if (!(init_st.flags & SEP_A9_ST_XART_NO_IOS))
		die("refusing to run art-keeper without active xart-no-ios consent (flags=0x%x)",
		    init_st.flags);

	pages = malloc(SLOTS * PAGE);
	if (!pages)
		die("out of memory");

	memset(&sa, 0, sizeof(sa));
	sa.sa_handler = on_signal;
	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGINT, &sa, NULL);

	setvbuf(stdout, NULL, _IOLBF, 0);
	printf("READY counter=%llu allow=%s max=%u\n", live.counter, allow_tags, max_saves);
	sd_notify_ready();

	for (;;) {
		struct sep_a9_status_uapi st;
		struct sep_a9_art_save_uapi save_meta;
		bool pending, overflow, valid, replied, aborted;
		unsigned stored, requests, faults, der_len;
		ssize_t got;
		struct token nw;
		u8 bad_tag = 0;
		int sub_rc;
		bool exiting = (stop_requested != 0);

		if (sep_transport_get_status(sep_fd, &st) < 0)
			die("cannot query SEP status from %s: %s", sep_dev_path, strerror(errno));
		if (st.flags & (SEP_A9_ST_SHARED_NVRAM | SEP_A9_ST_NVRAM_OPT_IN |
				SEP_A9_ST_NVRAM_FAULTED))
			die("shared-NVRAM/dualboot mode active during serve (flags=0x%x)",
			    st.flags);
		if (!(st.flags & SEP_A9_ST_XART_NO_IOS))
			die("xart-no-ios consent absent during serve (flags=0x%x)",
			    st.flags);

		pending = (st.flags & SEP_A9_ST_SAVE_PENDING) != 0;
		overflow = (st.flags & SEP_A9_ST_SAVE_OVERFLOW) != 0;
		valid = (st.flags & SEP_A9_ST_SAVE_VALID) != 0;
		replied = (st.flags & SEP_A9_ST_SAVE_REPLY_SENT) != 0;
		aborted = (st.flags & SEP_A9_ST_SAVE_ABORTED) != 0;
		stored = st.save_stored;
		requests = st.save_count;
		faults = st.save_faults;
		der_len = st.save_der_len;

		if (aborted)
			die("kernel aborted SAVE handling (requests=%u)", requests);
		if (overflow)
			die("kernel SAVE ring overflow (requests=%u)", requests);

		if (!pending || replied || requests == last_req) {
			if (exiting || (max_saves && handled >= max_saves))
				break;
			sep_transport_wait(sep_fd);
			continue;
		}
		if (!stored || stored > SLOTS || !valid || der_len < 10 || der_len > TOKEN_MAX)
			die("SAVE %u invalid capture (stored=%u valid=%u der_len=%u faults=%u)",
			    requests, stored, (unsigned)valid, der_len, faults);

		got = sep_transport_read_save(sep_fd, pages, SLOTS * PAGE, &save_meta);
		if (got != (ssize_t)((size_t)stored * PAGE))
			die("SAVE %u short/stale export (got=%zd expected=%zu): %s",
			    requests, got, (size_t)stored * PAGE, strerror(errno));

		memset(&nw, 0, sizeof(nw));
		memcpy(nw.der, pages + (size_t)(stored - 1) * PAGE, der_len);
		nw.len = der_len;
		if (!token_parse(&nw))
			die("SAVE %u failed canonical DER parse", requests);

		/*
		 * Crash-window recovery: if a previous run died after storing
		 * art-<counter>.der and writing 'answering' (or hit a transient
		 * ack failure) before the kernel received SAVED, the exact same
		 * pending DER is still waiting. Re-ack it without rewriting the
		 * immutable token.
		 */
		if (live_answering && nw.len == live.len &&
		    memcmp(nw.der, live.der, nw.len) == 0) {
			/*
			 * Unconditionally rewrite & fsync 'answering' (plus dir fsync)
			 * so a prior crash between renameat() and dir fsync cannot
			 * leave the state update undurable before acknowledging.
			 */
			if (write_state_at(dfd, "answering", live.counter, requests) < 0)
				die("SAVE %u failed to durably record answering state: %s",
				    requests, strerror(errno));
			if (sep_transport_send_saved(sep_fd, requests) < 0)
				die("SAVE %u recovery ack failed (%s); state remains 'answering %llu'",
				    requests, strerror(errno), live.counter);
			if (write_state_at(dfd, "acked", live.counter, requests) < 0)
				die("SAVE %u recovery acked in SEP but failed to record acked state: %s",
				    requests, strerror(errno));
			printf("SAVED-RECOVERED req=%u counter=%llu len=%zu\n",
			       requests, live.counter, live.len);
			live_answering = false;
			req_id = requests;
			last_req = requests;
			handled++;
			if (stop_requested || (max_saves && handled >= max_saves))
				break;
			continue;
		}

		if (memcmp(nw.der + nw.hash_off, live.der + live.hash_off, 20) != 0)
			die("SAVE %u ticket hash changed", requests);
		if (nw.counter <= live.counter)
			die("SAVE %u counter did not advance (%llu <= %llu)",
			    requests, nw.counter, live.counter);
		if ((nw.head_end - nw.hash_off) != (live.head_end - live.hash_off) ||
		    memcmp(nw.der + nw.hash_off, live.der + live.hash_off,
			   nw.head_end - nw.hash_off) != 0)
			die("SAVE %u fixed ART fields changed unexpectedly", requests);
		sub_rc = subcounter_check(&live, &nw, &bad_tag);
		if (sub_rc < 0)
			die("SAVE %u subcounter SET structure mismatch", requests);
		if (sub_rc > 0)
			die("SAVE %u subcounter 0x%02x may not move like this (allow=%s)",
			    requests, (unsigned)bad_tag, allow_tags);

		snprintf(name, sizeof(name), "art-%llu.der", nw.counter);
		if (write_file_atomic_at(dfd, name, nw.der, nw.len, true, true) < 0)
			die("SAVE %u failed durable commit of %s/%s: %s",
			    requests, dir, name, strerror(errno));
		if (write_state_at(dfd, "answering", nw.counter, requests) < 0)
			die("SAVE %u failed to record answering state: %s",
			    requests, strerror(errno));

		if (sep_transport_send_saved(sep_fd, requests) < 0)
			die("SAVE %u ack failed (%s); state remains 'answering %llu' (do NOT roll back)",
			    requests, strerror(errno), nw.counter);

		if (write_state_at(dfd, "acked", nw.counter, requests) < 0)
			die("SAVE %u acked in SEP but failed to record acked state: %s",
			    requests, strerror(errno));

		printf("SAVED req=%u counter=%llu->%llu len=%zu\n",
		       requests, live.counter, nw.counter, nw.len);
		live = nw;
		live_answering = false;
		req_id = requests;
		last_req = requests;
		handled++;
		if (stop_requested || (max_saves && handled >= max_saves))
			break;
	}

	free(pages);
	sep_transport_close(sep_fd);
	close(lfd);
	close(dfd);
	return 0;
}

static void usage(const char *argv0)
{
	fprintf(stderr,
		"usage:\n"
		"  %s bootstrap [--allow-volatile] [--expect-hash HEX40] <store_dir> <initial_art.der>\n"
		"  %s current   [--allow-volatile] [--expect-hash HEX40] <store_dir>\n"
		"  %s serve     [--allow-volatile] [--expect-hash HEX40] <store_dir> [MAX_SAVES]\n",
		argv0, argv0, argv0);
}

int main(int argc, char **argv)
{
	bool allow_volatile = false;
	bool has_expect_hash = false;
	u8 expect_hash[20];
	const char *cmd;
	int argi = 2;

#ifdef ART_KEEPER_MOCK_DIR
	sep_dev_path = getenv("ART_SEP");
	if (!sep_dev_path || !*sep_dev_path)
		sep_dev_path = TOUCHID_CTRL_DEV;
#else
	sep_dev_path = getenv("ART_SEP_DEV");
	if (!sep_dev_path || !*sep_dev_path)
		sep_dev_path = TOUCHID_CTRL_DEV;
#endif
	allow_tags = getenv("ART_ALLOW");
	if (!allow_tags || !*allow_tags)
		allow_tags = "c0 c1 c3";

	if (argc < 3) {
		usage(argv[0]);
		return 1;
	}
	cmd = argv[1];
	while (argi < argc && argv[argi][0] == '-') {
		if (!strcmp(argv[argi], "--allow-volatile")) {
			allow_volatile = true;
			argi++;
		} else if (!strcmp(argv[argi], "--expect-hash") && argi + 1 < argc) {
			if (parse_hex20(argv[argi + 1], expect_hash) < 0)
				die("invalid --expect-hash (must be 40 hex characters)");
			has_expect_hash = true;
			argi += 2;
		} else {
			usage(argv[0]);
			return 1;
		}
	}

	if (!strcmp(cmd, "bootstrap") && argc - argi == 2)
		return cmd_bootstrap(argv[argi], argv[argi + 1], allow_volatile,
				     has_expect_hash, expect_hash);
	if (!strcmp(cmd, "current") && argc - argi == 1)
		return cmd_current(argv[argi], allow_volatile,
				   has_expect_hash, expect_hash);
	if (!strcmp(cmd, "serve") && (argc - argi == 1 || argc - argi == 2)) {
		unsigned max = 0;
		if (argc - argi == 2) {
			char *end = NULL;
			unsigned long v;

			errno = 0;
			v = strtoul(argv[argi + 1], &end, 10);
			if (errno || !end || *end || v > UINT_MAX)
				die("invalid MAX_SAVES value");
			max = (unsigned)v;
		}
		return cmd_serve(argv[argi], max, allow_volatile,
				 has_expect_hash, expect_hash);
	}

	usage(argv[0]);
	return 1;
}
