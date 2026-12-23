/*
 * orchard-emmc: what the computer needs of an eMMC and its SoC that a shell can't do, for installs that
 * write a board's whole eMMC (the Fire TV Stick's, OrchardLinux/tools crates/runtime/src/mediatek_emmc.rs).
 * Every decision is the computer's; this program only carries bytes.
 *
 *   orchard-emmc mmio BASE SIZE
 *       Register access inside [BASE, BASE+SIZE) of the physical address space (/dev/mem), one command a
 *       line on standard input, every address inside the window, 32-bit accesses only:
 *         w ADDR VALUE         write VALUE
 *         r ADDR               read, printed as 0x%08x on its own line
 *         p ADDR MASK MS       wait until (read & MASK) == MASK, at most MS milliseconds, else fail
 *       Numbers in C notation (0x...). The first bad line or timeout ends it with status 1.
 *   orchard-emmc rpmb DEVICE write
 *       An authenticated write: standard input is the data frames (512 bytes each, as JEDEC's RPMB frames,
 *       MAC included), sent as one reliable write; then the result request; the result frame goes to
 *       standard output.
 *   orchard-emmc rpmb DEVICE read COUNT
 *       Standard input is one request frame (read write counter, or authenticated data read); COUNT
 *       response frames go to standard output.
 *
 * DEVICE is the eMMC's RPMB character device (/dev/mmcblk0rpmb); the kernel switches to the partition.
 * The frames' keys and MACs are made and checked on the computer: no key passes through here but inside a
 * frame's MAC field.
 */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <sys/ioctl.h>
#include <linux/mmc/ioctl.h>
#endif

#define FRAME 512
#define MAX_FRAMES 64

static int usage(void)
{
	fprintf(stderr, "usage: orchard-emmc mmio BASE SIZE | rpmb DEVICE write | rpmb DEVICE read COUNT\n");
	return 2;
}

static int number(const char *text, unsigned long long *value)
{
	char *end;
	errno = 0;
	*value = strtoull(text, &end, 0);
	return errno || end == text || *end;
}

static unsigned long long now_ms(void)
{
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return (unsigned long long)t.tv_sec * 1000 + (unsigned long long)t.tv_nsec / 1000000;
}

/* The window: mapped from /dev/mem, or, with ORCHARD_EMMC_TEST_MEMORY set (tests on any computer), plain
 * memory that starts zeroed. */
struct window {
	unsigned long long base, size;
	volatile uint8_t *at;
};

static volatile uint32_t *reg(struct window *w, unsigned long long address)
{
	if (address % 4 || address < w->base || address - w->base > w->size - 4)
		return NULL;
	return (volatile uint32_t *)(w->at + (address - w->base));
}

static int mmio(int argc, char **argv)
{
	struct window w;
	if (argc != 4 || number(argv[2], &w.base) || number(argv[3], &w.size) || !w.size || w.size % 4 ||
	    w.size > (1u << 20))
		return usage();
	long page = sysconf(_SC_PAGESIZE);
	unsigned long long start = w.base & ~(unsigned long long)(page - 1), offset = w.base - start;
	size_t length = (size_t)(offset + w.size);
	uint8_t *mapped;
	if (getenv("ORCHARD_EMMC_TEST_MEMORY")) {
		mapped = calloc(1, length);
		if (!mapped)
			return 1;
	} else {
		int fd = open("/dev/mem", O_RDWR | O_SYNC | O_CLOEXEC);
		if (fd < 0) {
			perror("orchard-emmc: /dev/mem");
			return 1;
		}
		mapped = mmap(NULL, length, PROT_READ | PROT_WRITE, MAP_SHARED, fd, (off_t)start);
		close(fd);
		if (mapped == MAP_FAILED) {
			perror("orchard-emmc: mmap");
			return 1;
		}
	}
	w.at = mapped + offset;
	char line[200];
	unsigned number_of_line = 0;
	while (fgets(line, sizeof(line), stdin)) {
		number_of_line++;
		char op[4], a[40], b[40], c[40];
		int fields = sscanf(line, "%3s %39s %39s %39s", op, a, b, c);
		if (fields <= 0)
			continue;
		unsigned long long address, value = 0, limit = 0;
		volatile uint32_t *r = NULL;
		int bad = fields < 2 || number(a, &address) || !(r = reg(&w, address));
		if (!bad && !strcmp(op, "w"))
			bad = fields != 3 || number(b, &value) || value > 0xffffffffull;
		else if (!bad && !strcmp(op, "r"))
			bad = fields != 2;
		else if (!bad && !strcmp(op, "p"))
			bad = fields != 4 || number(b, &value) || value > 0xffffffffull || number(c, &limit) || limit > 60000;
		else
			bad = 1;
		if (bad) {
			fprintf(stderr, "orchard-emmc: line %u: not a command inside the window\n", number_of_line);
			return 1;
		}
		if (op[0] == 'w') {
			*r = (uint32_t)value;
		} else if (op[0] == 'r') {
			printf("0x%08x\n", (unsigned)*r);
		} else {
			unsigned long long until = now_ms() + limit;
			while ((*r & (uint32_t)value) != (uint32_t)value) {
				if (now_ms() > until) {
					fprintf(stderr, "orchard-emmc: line %u: 0x%llx stayed 0x%08x\n", number_of_line, address,
						(unsigned)*r);
					return 1;
				}
			}
		}
	}
	return fflush(stdout) ? 1 : 0;
}

#ifdef __linux__
static size_t read_all(uint8_t *buffer, size_t size)
{
	size_t got = 0;
	while (got < size) {
		ssize_t n = read(0, buffer + got, size - got);
		if (n < 0 && errno == EINTR)
			continue;
		if (n <= 0)
			break;
		got += (size_t)n;
	}
	return got;
}

static int write_all(const uint8_t *buffer, size_t size)
{
	while (size) {
		ssize_t n = write(1, buffer, size);
		if (n < 0 && errno == EINTR)
			continue;
		if (n <= 0)
			return -1;
		buffer += n;
		size -= (size_t)n;
	}
	return 0;
}

/* The MMC core's response and command kinds (include/linux/mmc/core.h). The kernel sends each RPMB data
 * command's SET_BLOCK_COUNT itself, a reliable write where bit 31 of write_flag says so
 * (drivers/mmc/core/block.c, __mmc_blk_ioctl_cmd). */
#define RSP_R1 ((1 << 0) | (1 << 2) | (1 << 4))
#define CMD_ADTC (1 << 5)
#define WRITE_MULTIPLE_BLOCK 25
#define READ_MULTIPLE_BLOCK 18
#define RELIABLE_WRITE (1u << 31)

static void command(struct mmc_ioc_cmd *c, unsigned opcode, unsigned write_flag, uint8_t *data, unsigned blocks)
{
	memset(c, 0, sizeof(*c));
	c->opcode = opcode;
	c->write_flag = (int)write_flag;
	c->flags = RSP_R1 | CMD_ADTC;
	c->blksz = FRAME;
	c->blocks = blocks;
	mmc_ioc_cmd_set_data((*c), data);
}

static int rpmb(const char *device, int writing, unsigned count)
{
	static uint8_t in[MAX_FRAMES * FRAME], out[MAX_FRAMES * FRAME], request[FRAME];
	size_t got = read_all(in, sizeof(in));
	unsigned frames = (unsigned)(got / FRAME);
	if (!got || got % FRAME || (!writing && frames != 1)) {
		fprintf(stderr, "orchard-emmc: standard input is not whole RPMB frames\n");
		return 1;
	}
	struct mmc_ioc_multi_cmd *multi = calloc(1, sizeof(*multi) + 3 * sizeof(struct mmc_ioc_cmd));
	if (!multi)
		return 1;
	if (writing) {
		/* The data frames in one reliable write, the result request (type 0x0005), the result. */
		memset(request, 0, sizeof(request));
		request[FRAME - 1] = 0x05;
		command(&multi->cmds[0], WRITE_MULTIPLE_BLOCK, 1 | RELIABLE_WRITE, in, frames);
		command(&multi->cmds[1], WRITE_MULTIPLE_BLOCK, 1, request, 1);
		command(&multi->cmds[2], READ_MULTIPLE_BLOCK, 0, out, 1);
		count = 1;
	} else {
		command(&multi->cmds[0], WRITE_MULTIPLE_BLOCK, 1, in, 1);
		command(&multi->cmds[1], READ_MULTIPLE_BLOCK, 0, out, count);
	}
	multi->num_of_cmds = writing ? 3 : 2;
	int fd = open(device, O_RDWR | O_CLOEXEC);
	if (fd < 0) {
		perror("orchard-emmc: the RPMB device");
		free(multi);
		return 1;
	}
	int failed = ioctl(fd, MMC_IOC_MULTI_CMD, multi);
	int error = errno;
	close(fd);
	free(multi);
	if (failed) {
		fprintf(stderr, "orchard-emmc: RPMB request: %s\n", strerror(error));
		return 1;
	}
	return write_all(out, (size_t)count * FRAME) ? 1 : 0;
}
#else
static int rpmb(const char *device, int writing, unsigned count)
{
	(void)device, (void)writing, (void)count;
	fprintf(stderr, "orchard-emmc: RPMB needs Linux\n");
	return 1;
}
#endif

int main(int argc, char **argv)
{
	if (argc >= 2 && !strcmp(argv[1], "mmio"))
		return mmio(argc, argv);
	if (argc == 4 && !strcmp(argv[1], "rpmb") && !strcmp(argv[3], "write"))
		return rpmb(argv[2], 1, 1);
	unsigned long long count;
	if (argc == 5 && !strcmp(argv[1], "rpmb") && !strcmp(argv[3], "read") && !number(argv[4], &count) && count >= 1 &&
	    count <= MAX_FRAMES)
		return rpmb(argv[2], 0, (unsigned)count);
	return usage();
}
