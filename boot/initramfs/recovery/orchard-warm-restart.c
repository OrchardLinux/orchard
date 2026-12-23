/*
 * orchard-warm-restart: restart a RAM session into another kernel without the tethered boot chain.
 *
 *   orchard-warm-restart [-n] IMAGE [INITRD|-] [CMDLINE]
 *
 * IMAGE is an arm64 Image (not an EFI zboot vmlinuz), INITRD an initramfs or "-" for none, CMDLINE the next
 * kernel's command line (default: this kernel's). The kernel's file loader reuses the running device tree,
 * m1n1's fixups included, and adds linux,booted-from-kexec to /chosen.
 *
 * Before the jump it refuses what has no handover and unloads what can be started again from cold:
 *  - NVMe: refused while a controller is registered (no handover; boot the session with
 *    module_blacklist=nvme,nvme_apple);
 *  - the A12 GPU (agx.kexec=1): its driver leaves it as on a cold boot, refused while a program has it open or if
 *    that fails, as its firmware could then write into the next kernel. The next kernel gets the checksums of the
 *    clean firmware memory (agx.clean=) and starts the GPU only if they match;
 *  - the GPU, video decoder and AOP modules (powervr, apple_vxd, apple_aop): unloaded, refused if one stays.
 * Then sync and reboot(LINUX_REBOOT_CMD_KEXEC): drivers shut down, the kernel jumps.
 * -n loads the next kernel and stops there, unloading no module (a dry run; `orchard-warm-restart -u` unloads the
 * next kernel again).
 *
 * Secondary CPUs: the running kernel must be able to take them offline. With spin-table CPUs that needs a
 * kernel that parks them (S8000/S8003: apple,cpu-start in /cpus); otherwise the load fails with EBUSY and
 * nr_cpus=1 on the running kernel's command line is the way round it.
 */
#define _GNU_SOURCE
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <glob.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/reboot.h>
#include <sys/syscall.h>
#include <unistd.h>
#include <linux/kexec.h>
#include <linux/reboot.h>

static const char *const unload[] = { "powervr", "apple_vxd", "apple_aop" };

static int module_loaded(const char *name)
{
	char line[256];
	size_t n = strlen(name);
	FILE *f = fopen("/proc/modules", "r");
	int found = 0;

	if (!f)
		return 0;
	while (!found && fgets(line, sizeof(line), f))
		found = !strncmp(line, name, n) && line[n] == ' ';
	fclose(f);
	return found;
}

static int nvme_present(void)
{
	DIR *d = opendir("/sys/class/nvme");
	struct dirent *e;
	int found = 0;

	if (!d)
		return 0;
	while (!found && (e = readdir(d)))
		found = e->d_name[0] != '.';
	closedir(d);
	return found;
}

static char *read_cmdline(void)
{
	static char buf[4096];
	int fd = open("/proc/cmdline", O_RDONLY);
	ssize_t n;

	if (fd < 0)
		return "";
	n = read(fd, buf, sizeof(buf) - 1);
	close(fd);
	if (n < 0)
		n = 0;
	buf[n] = 0;
	if (n && buf[n - 1] == '\n')
		buf[n - 1] = 0;
	return buf;
}

#ifndef AGX_HANDOVER
#define AGX_HANDOVER "/sys/bus/platform/drivers/agx/*/kexec_handover"
#endif

static char agx_path[256];

/* 0x%08x, once or more, with commas between. */
static int agx_sums_ok(const char *s)
{
	for (;; s += 11) {
		if (strncmp(s, "0x", 2) || strspn(s + 2, "0123456789abcdef") != 8)
			return 0;
		if (!s[10])
			return 1;
		if (s[10] != ',')
			return 0;
	}
}

/* A missing directory is a missing driver. Anything else must not be taken for one. */
static int agx_glob_error(const char *path, int e)
{
	(void)path;
	return e != ENOENT;
}

/* The A12 GPU's handover state, "off" without a driver that has one, and its checksums. */
static const char *agx_state(char *buf, size_t size, const char **sums)
{
	glob_t g;
	ssize_t n = -1;
	int fd, r;

	*sums = "";
	r = glob(AGX_HANDOVER, 0, agx_glob_error, &g);
	if (r)
		return r == GLOB_NOMATCH ? "off" : "unreadable";
	snprintf(agx_path, sizeof(agx_path), "%s", g.gl_pathv[0]);
	globfree(&g);
	if ((fd = open(agx_path, O_RDONLY | O_CLOEXEC)) >= 0) {
		n = read(fd, buf, size);
		close(fd);
	}
	/* One whole line: "off", or a state and its checksums. */
	if (n <= 0 || n >= (ssize_t)size || memchr(buf, '\n', n) != buf + n - 1 || memchr(buf, 0, n))
		return "unreadable";
	buf[n - 1] = 0;
	if (!strcmp(buf, "off"))
		return buf;
	n = strcspn(buf, " ");
	if (!buf[n] || !strncmp(buf, "off ", 4) || !agx_sums_ok(buf + n + 1))
		return "unreadable";
	buf[n] = 0;
	*sums = buf + n + 1;
	return buf;
}

/* Give up the GPU for the next kernel, which has been told want. 0, or an errno. */
static int agx_handover(const char *want)
{
	char buf[256];
	const char *sums;
	int fd = open(agx_path, O_WRONLY | O_CLOEXEC), e = 0;

	if (fd < 0)
		return errno;
	if (write(fd, "1", 1) != 1)
		e = errno ? errno : EIO;
	close(fd);
	if (!e && (strcmp(agx_state(buf, sizeof(buf), &sums), "done") || strcmp(sums, want)))
		e = EIO;
	return e;
}

/*
 * cmd without its agx.kexec= and agx.clean=, and with new ones. NULL if it gets too long for the kernel, or has
 * quotes or arguments for init (--), which this does not take apart.
 */
static char *agx_cmdline(const char *cmd, const char *sums)
{
	static char out[2048];
	size_t n = 0;

	if (strpbrk(cmd, "\"\t\n\v\f\r"))
		return NULL;
	while (*(cmd += strspn(cmd, " "))) {
		size_t len = strcspn(cmd, " ");

		if (len == 2 && !strncmp(cmd, "--", 2))
			return NULL;
		if (strncmp(cmd, "agx.kexec=", 10) && strncmp(cmd, "agx.clean=", 10)) {
			if (n + len + 1 >= sizeof(out))
				return NULL;
			memcpy(out + n, cmd, len);
			n += len;
			out[n++] = ' ';
		}
		cmd += len;
	}
	if ((size_t)snprintf(out + n, sizeof(out) - n, "agx.kexec=1 agx.clean=%s", sums) >= sizeof(out) - n)
		return NULL;
	return out;
}

static int usage(void)
{
	fputs("usage: orchard-warm-restart [-n] IMAGE [INITRD|-] [CMDLINE]\n       orchard-warm-restart -u\n", stderr);
	return 2;
}

int main(int argc, char **argv)
{
	int dry = 0, kfd, ifd = -1;
	unsigned long flags = 0;
	const char *cmd, *agx, *sums;
	char agx_buf[256];

	if (argc == 2 && !strcmp(argv[1], "-u")) {
		if (syscall(SYS_kexec_file_load, -1, -1, 0, NULL, KEXEC_FILE_UNLOAD) < 0) {
			perror("orchard-warm-restart: unload");
			return 1;
		}
		return 0;
	}
	if (argc > 1 && !strcmp(argv[1], "-n")) {
		dry = 1;
		argv++;
		argc--;
	}
	if (argc < 2 || argc > 4)
		return usage();
	cmd = argc >= 4 ? argv[3] : read_cmdline();

	if (nvme_present()) {
		fputs("orchard-warm-restart: an NVMe controller is registered and has no handover; "
		      "boot with module_blacklist=nvme,nvme_apple\n", stderr);
		return 1;
	}

	agx = agx_state(agx_buf, sizeof(agx_buf), &sums);
	if (!strcmp(agx, "ready") || !strcmp(agx, "done")) {
		if (!*sums || !(cmd = agx_cmdline(cmd, sums))) {
			fputs("orchard-warm-restart: cannot add the GPU's checksums to the command line: "
			      "too long, or it has quotes, -- or whitespace other than spaces\n",
			      stderr);
			return 1;
		}
	} else if (strcmp(agx, "off")) {
		fprintf(stderr, "orchard-warm-restart: GPU handover is %s; only a cold boot is safe\n", agx);
		return 1;
	}

	if ((kfd = open(argv[1], O_RDONLY | O_CLOEXEC)) < 0) {
		perror(argv[1]);
		return 1;
	}
	if (argc >= 3 && strcmp(argv[2], "-")) {
		if ((ifd = open(argv[2], O_RDONLY | O_CLOEXEC)) < 0) {
			perror(argv[2]);
			return 1;
		}
	} else {
		flags |= KEXEC_FILE_NO_INITRAMFS;
	}
	for (size_t i = 0; i < sizeof(unload) / sizeof(unload[0]); i++) {
		if (!module_loaded(unload[i]))
			continue;
		if (dry) {
			fprintf(stderr, "orchard-warm-restart: would unload %s\n", unload[i]);
			continue;
		}
		if (syscall(SYS_delete_module, unload[i], O_NONBLOCK) < 0 || module_loaded(unload[i])) {
			fprintf(stderr, "orchard-warm-restart: %s will not unload: %s\n", unload[i], strerror(errno));
			return 1;
		}
		fprintf(stderr, "orchard-warm-restart: unloaded %s\n", unload[i]);
	}
	if (syscall(SYS_kexec_file_load, kfd, ifd, strlen(cmd) + 1, cmd, flags) < 0) {
		int e = errno;

		fprintf(stderr, "orchard-warm-restart: kexec_file_load: %s%s\n", strerror(e),
			e == EBUSY ? " (secondary CPUs cannot go offline: boot with nr_cpus=1)" : "");
		return 1;
	}
	fprintf(stderr, "orchard-warm-restart: loaded %s, command line: %s\n", argv[1], cmd);
	if (dry)
		return 0;
	/* Last, as it cannot be undone: nothing but the jump may be left to go wrong. */
	if (!strcmp(agx, "ready")) {
		int e = agx_handover(sums);

		if (e) {
			fprintf(stderr, "orchard-warm-restart: not restarting, GPU handover: %s%s\n", strerror(e), e == EBUSY ?
				" (a program has the GPU open: stop it first; the GPU still works)" :
				" (the GPU may be unusable until a cold boot)");
			if (syscall(SYS_kexec_file_load, -1, -1, 0, NULL, KEXEC_FILE_UNLOAD) < 0)
				perror("orchard-warm-restart: the next kernel is still loaded: unload");
			return 1;
		}
		fputs("orchard-warm-restart: GPU ready for the next kernel\n", stderr);
	}
	sync();
	reboot(LINUX_REBOOT_CMD_KEXEC);
	perror("orchard-warm-restart: reboot");
	return 1;
}
