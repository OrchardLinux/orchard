/* SPDX-License-Identifier: MIT */
/*
 * orchard-xart-save: write the kernel's xART store (the Secure Enclave's
 * anti-replay records and lockers on the S8000 family) to
 * /var/lib/orchard-sep/xart-store.bin.
 *
 * sepOS changes the store on every boot and with every keybag or biometric
 * change, and the kernel says so with a SEP_XART_DIRTY=1 event on sep-bio. The
 * copy on disk is what the next boot starts from.
 *
 * Exit codes: 0 saved; 1 I/O error (eligible for Restart=on-failure).
 */
#define _GNU_SOURCE
#include "touchid-common.h"

#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

int main(void)
{
	char err[256] = "";
	size_t len = 0;
	int rc = 1;

	umask(0077);
	int dfd = open_private_dir(TOUCHID_STATE_DIR, err, sizeof(err));
	if (dfd < 0) {
		fprintf(stderr, "orchard-xart-save: %s\n", err);
		return 1;
	}
	int fd = open(TOUCHID_CTRL_DEV, O_RDWR | O_CLOEXEC);
	if (fd < 0) {
		fprintf(stderr, "orchard-xart-save: open %s failed: %s\n", TOUCHID_CTRL_DEV,
			strerror(errno));
		close(dfd);
		return 1;
	}
	if (xart_store_save_at(dfd, fd, &len, err, sizeof(err)) != 0) {
		fprintf(stderr, "orchard-xart-save: %s\n", err);
	} else {
		fprintf(stderr, "orchard-xart-save: saved %zu bytes to %s\n", len,
			TOUCHID_XART_STORE_NAME);
		rc = 0;
	}
	close(fd);
	close(dfd);
	return rc;
}
