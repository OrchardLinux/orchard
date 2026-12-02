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

static int usage(void)
{
	fputs("usage: orchard-warm-restart [-n] IMAGE [INITRD|-] [CMDLINE]\n       orchard-warm-restart -u\n", stderr);
	return 2;
}

int main(int argc, char **argv)
{
	int dry = 0, kfd, ifd = -1;
	unsigned long flags = 0;
	const char *cmd;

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
	sync();
	reboot(LINUX_REBOOT_CMD_KEXEC);
	perror("orchard-warm-restart: reboot");
	return 1;
}
