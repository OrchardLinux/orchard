/* SPDX-License-Identifier: MIT */
/*
 * orchard-touchid-save: durably export the live SEP biometric catacomb (0x56)
 * and identity table into one atomic SHA-256 container
 * (/var/lib/orchard-sep/biometrics.bin) while holding /dev/sep-bio open.
 *
 * Exit codes:
 *   0 - saved biometrics.bin (or cleared saved files when 0 identities on live store)
 *   1 - transient readiness contention (sensor_present=0 with capacity>0) or I/O error
 *       (eligible for systemd Restart=on-failure)
 *   2 - permanent refusal: biometric store is unrestored/blocked (capacity==0);
 *       matched by RestartPreventExitStatus=2 in orchard-touchid-save@.service
 */
#define _GNU_SOURCE
#include "touchid-common.h"

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <unistd.h>

struct save_bio_ops {
	int (*open_dev)(const char *path, uint64_t deadline_ms, char *err, size_t err_cap);
	int (*ioctl_fn)(int fd, unsigned long req, void *arg, uint64_t deadline_ms);
	int (*close_fn)(int fd);
};

static int default_close(int fd)
{
	return close(fd);
}

static const struct save_bio_ops DEFAULT_SAVE_BIO_OPS = {
	.open_dev = open_sep_bio_retry,
	.ioctl_fn = ioctl_retry_ebusy,
	.close_fn = default_close,
};

/*
 * Read live identities + catacomb from dev and commit atomically while holding
 * /dev/sep-bio open so no concurrent enrolment or deletion can race the snapshot.
 *
 * Returns:
 *   0 - success (*out_count and *out_len populated)
 *   2 - permanent refusal (store is not live; saved files untouched)
 *   1 - transient or I/O error
 */
static int persist_from_device_ops(int dfd, const char *dev_path, uint64_t timeout_ms,
				   const struct save_bio_ops *ops,
				   uint32_t *out_count, uint32_t *out_len,
				   char *err, size_t err_cap)
{
	uint64_t deadline = monotonic_ms() + timeout_ms;
	int fd = ops->open_dev(dev_path, deadline, err, err_cap);
	if (fd < 0)
		return 1;

	int rc = 1;
	uint8_t *blob_buf = NULL;
	uint8_t *container = NULL;
	size_t container_len = 0;

	struct sep_bio_info_uapi info;
	for (;;) {
		memset(&info, 0, sizeof(info));
		if (ops->ioctl_fn(fd, SEP_BIO_GET_INFO, &info, deadline) != 0) {
			snprintf(err, err_cap, "SEP_BIO_GET_INFO failed: %s", strerror(errno));
			goto out;
		}
		if (info.capacity == 0U) {
			snprintf(err, err_cap,
				 "biometric store is not live (sensor_present=%u, capacity=%u); "
				 "refusing to overwrite or clear saved biometrics",
				 info.sensor_present, info.capacity);
			rc = 2;
			goto out;
		}
		if (info.sensor_present == 1U)
			break;
		/*
		 * sensor_present=0 with capacity>0 can reflect transient lock
		 * contention or a pending ART SAVE; retry until deadline and
		 * stay exit 1 (retry-eligible) rather than permanently refusing.
		 */
		uint64_t now = monotonic_ms();
		if (now >= deadline) {
			snprintf(err, err_cap,
				 "biometric sensor transiently unready (sensor_present=%u, capacity=%u); "
				 "will retry without modifying saved biometrics",
				 info.sensor_present, info.capacity);
			rc = 1;
			goto out;
		}
		uint64_t rem = deadline - now;
		sleep_ms((unsigned int)(rem < 250ULL ? rem : 250ULL));
		if (monotonic_ms() >= deadline) {
			snprintf(err, err_cap,
				 "biometric sensor transiently unready (sensor_present=%u, capacity=%u); "
				 "will retry without modifying saved biometrics",
				 info.sensor_present, info.capacity);
			rc = 1;
			goto out;
		}
	}

	struct sep_bio_a9_identities_uapi ids;
	memset(&ids, 0, sizeof(ids));
	if (ops->ioctl_fn(fd, SEP_BIO_A9_IDENTITIES_GET, &ids, deadline) != 0) {
		snprintf(err, err_cap, "SEP_BIO_A9_IDENTITIES_GET failed: %s", strerror(errno));
		goto out;
	}
	uint32_t count = ids.count;
	if (count > TOUCHID_MAX_IDENTITIES) {
		snprintf(err, err_cap, "unexpected identity count %u", count);
		goto out;
	}

	if (count == 0U) {
		/* Remove legacy files durably first so a crash cannot fall back to stale copies. */
		if (unlink_if_exists_at(dfd, TOUCHID_LEGACY_CATACOMB, err, err_cap) != 0 ||
		    unlink_if_exists_at(dfd, TOUCHID_LEGACY_IDS, err, err_cap) != 0)
			goto out;
		if (fsync(dfd) != 0) {
			snprintf(err, err_cap, "fsync state dir failed: %s", strerror(errno));
			goto out;
		}
		if (unlink_if_exists_at(dfd, TOUCHID_BIOMETRICS_NAME, err, err_cap) != 0 ||
		    unlink_if_exists_at(dfd, TOUCHID_BIO_GLOBAL_NAME, err, err_cap) != 0)
			goto out;
		if (fsync(dfd) != 0) {
			snprintf(err, err_cap, "fsync state dir failed: %s", strerror(errno));
			goto out;
		}
		*out_count = 0;
		*out_len = 0;
		rc = 0;
		goto out;
	}

	blob_buf = calloc(1, TOUCHID_BLOB_MAX);
	if (!blob_buf) {
		snprintf(err, err_cap, "out of memory allocating catacomb buffer");
		goto out;
	}

	struct sep_bio_a9_blob_uapi arg;
	memset(&arg, 0, sizeof(arg));
	arg.kind = 0;
	arg.length = 0;
	arg.data = (uint64_t)(uintptr_t)blob_buf;
	if (ops->ioctl_fn(fd, SEP_BIO_A9_CATACOMB_PREPARE, &arg, deadline) != 0) {
		snprintf(err, err_cap, "SEP_BIO_A9_CATACOMB_PREPARE failed: %s", strerror(errno));
		goto out;
	}
	if (arg.length < TOUCHID_BLOB_MIN || arg.length > TOUCHID_BLOB_MAX) {
		snprintf(err, err_cap, "unexpected catacomb length %u", arg.length);
		goto out;
	}

	if (obio_pack((const uint8_t *)&ids, sizeof(ids), blob_buf, arg.length,
		      &container, &container_len, err, err_cap) != 0)
		goto out;

	if (atomic_write_private_at(dfd, TOUCHID_BIOMETRICS_NAME, container, container_len,
				    err, err_cap) != 0)
		goto out;

	if (unlink_if_exists_at(dfd, TOUCHID_LEGACY_CATACOMB, err, err_cap) != 0 ||
	    unlink_if_exists_at(dfd, TOUCHID_LEGACY_IDS, err, err_cap) != 0)
		goto out;
	if (fsync(dfd) != 0) {
		snprintf(err, err_cap, "fsync state dir failed: %s", strerror(errno));
		goto out;
	}

	*out_count = count;
	*out_len = arg.length;

	/*
	 * The user part is on disk: say so, then do the same for the global
	 * part. A chip with a two-part catacomb (S8000 family) restores only
	 * what was confirmed this way; the others have no global part and
	 * nothing to confirm (T7000 answers EOPNOTSUPP).
	 */
	uint32_t kind = SEP_BIO_A9_USER;
	if (ops->ioctl_fn(fd, SEP_BIO_A9_CATACOMB_CONFIRM, &kind, deadline) != 0 &&
	    errno != EOPNOTSUPP) {
		snprintf(err, err_cap, "SEP_BIO_A9_CATACOMB_CONFIRM (user) failed: %s", strerror(errno));
		goto out;
	}
	memset(blob_buf, 0, TOUCHID_BLOB_MAX);
	memset(&arg, 0, sizeof(arg));
	arg.kind = SEP_BIO_A9_GLOBAL;
	arg.data = (uint64_t)(uintptr_t)blob_buf;
	if (ops->ioctl_fn(fd, SEP_BIO_A9_CATACOMB_PREPARE, &arg, deadline) != 0) {
		snprintf(err, err_cap, "SEP_BIO_A9_CATACOMB_PREPARE (global) failed: %s", strerror(errno));
		goto out;
	}
	if (arg.length == 0U) {
		if (unlink_if_exists_at(dfd, TOUCHID_BIO_GLOBAL_NAME, err, err_cap) != 0)
			goto out;
	} else {
		if (arg.length < TOUCHID_BLOB_MIN || arg.length > TOUCHID_BLOB_MAX) {
			snprintf(err, err_cap, "unexpected global catacomb length %u", arg.length);
			goto out;
		}
		if (atomic_write_private_at(dfd, TOUCHID_BIO_GLOBAL_NAME, blob_buf, arg.length,
					    err, err_cap) != 0)
			goto out;
	}
	if (fsync(dfd) != 0) {
		snprintf(err, err_cap, "fsync state dir failed: %s", strerror(errno));
		goto out;
	}
	if (arg.length != 0U) {
		kind = SEP_BIO_A9_GLOBAL;
		if (ops->ioctl_fn(fd, SEP_BIO_A9_CATACOMB_CONFIRM, &kind, deadline) != 0) {
			snprintf(err, err_cap, "SEP_BIO_A9_CATACOMB_CONFIRM (global) failed: %s",
				 strerror(errno));
			goto out;
		}
	}
	rc = 0;

out:
	if (container) {
		touchid_wipe(container, container_len);
		free(container);
	}
	if (blob_buf) {
		touchid_wipe(blob_buf, TOUCHID_BLOB_MAX);
		free(blob_buf);
	}
	touchid_wipe(&ids, sizeof(ids));
	ops->close_fn(fd);
	return rc;
}

#ifndef TOUCHID_UNIT_TEST
int main(int argc, char **argv)
{
	if (argc == 3 && strcmp(argv[1], "--if-pid") == 0) {
		if (argv[2][0] == '\0')
			return 0;
		char *end = NULL;
		errno = 0;
		long pid = strtol(argv[2], &end, 10);
		if (errno != 0 || !end || *end != '\0' || pid <= 0 || pid > INT_MAX) {
			fprintf(stderr, "orchard-touchid-save: invalid pid '%s'\n", argv[2]);
			return 1;
		}
		if (kill((pid_t)pid, 0) != 0 && errno == ESRCH)
			return 0;
	} else if (argc != 1) {
		fprintf(stderr, "orchard-touchid-save: usage: %s [--if-pid PID]\n", argv[0]);
		return 1;
	}
	if (geteuid() != 0) {
		fprintf(stderr, "orchard-touchid-save: must run as root\n");
		return 1;
	}

	struct stat st;
	if (stat(TOUCHID_BIO_DEV, &st) != 0 || stat(TOUCHID_STATE_DIR, &st) != 0) {
		fprintf(stderr, "orchard-touchid-save: %s or %s missing\n",
			TOUCHID_BIO_DEV, TOUCHID_STATE_DIR);
		return 1;
	}

	umask(0077);

	char err[512];
	err[0] = '\0';
	int dfd = open_private_dir(TOUCHID_STATE_DIR, err, sizeof(err));
	if (dfd < 0) {
		fprintf(stderr, "orchard-touchid-save: %s\n", err);
		return 1;
	}

	int lfd = openat(dfd, ".save.lock", O_RDWR | O_CREAT | O_CLOEXEC | O_NOFOLLOW, 0600);
	if (lfd < 0) {
		fprintf(stderr, "orchard-touchid-save: open .save.lock failed: %s\n", strerror(errno));
		close(dfd);
		return 1;
	}
	struct stat lst;
	if (fstat(lfd, &lst) != 0 || !S_ISREG(lst.st_mode) || lst.st_uid != geteuid()) {
		fprintf(stderr, "orchard-touchid-save: invalid .save.lock file\n");
		close(lfd);
		close(dfd);
		return 1;
	}
	while (flock(lfd, LOCK_EX) != 0) {
		if (errno == EINTR)
			continue;
		fprintf(stderr, "orchard-touchid-save: flock .save.lock failed: %s\n", strerror(errno));
		close(lfd);
		close(dfd);
		return 1;
	}

	static const char *const TMP_PREFIXES[] = {
		".biometrics.bin.tmp.",
		".catacomb.bin.tmp.",
		".identities.bin.tmp.",
	};
	cleanup_stale_tmps_at(dfd, TMP_PREFIXES, sizeof(TMP_PREFIXES) / sizeof(TMP_PREFIXES[0]));

	uint32_t count = 0, length = 0;
	int rc = persist_from_device_ops(dfd, TOUCHID_BIO_DEV, 15000ULL,
					 &DEFAULT_SAVE_BIO_OPS, &count, &length,
					 err, sizeof(err));

	close(lfd);
	close(dfd);

	if (rc != 0) {
		fprintf(stderr, "orchard-touchid-save: %s\n", err);
		return rc;
	}

	if (count == 0U)
		printf("orchard-touchid-save: cleared saved biometrics (0 identities)\n");
	else
		printf("orchard-touchid-save: saved %u bytes (%u identities) to %s\n",
		       length, count, TOUCHID_BIOMETRICS_NAME);
	return 0;
}
#endif /* TOUCHID_UNIT_TEST */
