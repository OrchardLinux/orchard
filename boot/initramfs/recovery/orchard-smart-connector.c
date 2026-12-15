/* orchard-smart-connector: keyboard cases on the Smart Connector of the iPads
 * whose device tree describes the connector's Bellatrix controller
 * ("apple,bellatrix-smart-connector"; docs/keyboards.md,
 * docs/bring-up/smart-connector.md).
 *
 * The case talks to the iPad through Bellatrix's ID bus. This program does
 * what iPadOS does there: it resets and powers the connector, starts the
 * case's HID function, answers its MFi authentication over the controller's
 * I2C tunnel and its iAP2 link, and then reads the keyboard's HID reports and
 * hands them to the kernel through uhid. From there the keyboard is an
 * ordinary input device for the console and every desktop.
 *
 * `orchard-smart-connector --test` reads commands on standard input and
 * prints what it would send or how it reads a reply, for tests on any
 * computer (tests/test_smart_connector.py).
 */
#define _DEFAULT_SOURCE
#define _GNU_SOURCE

#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

#ifdef __linux__
#include <sys/ioctl.h>
#include <linux/gpio.h>
#include <linux/i2c.h>
#include <linux/i2c-dev.h>
#include <linux/uhid.h>
#endif

#define COMPATIBLE "apple,bellatrix-smart-connector"

/* ---- the ID bus ---------------------------------------------------------- */

/* A request on the ID bus is written to Bellatrix as one block that ends in
 * register 0x61: the bytes to send, last first, then the length of the reply
 * (lands in 0x60) and the request's own length with GO (lands in 0x61). The
 * block is written from 0x60 - tx_len. */
static size_t idbus_block(const uint8_t *tx, size_t tx_len, size_t rx_len, uint8_t *out)
{
	size_t n = 0;

	for (size_t i = tx_len; i > 0; i--)
		out[n++] = tx[i - 1];
	out[n++] = (uint8_t)((rx_len - 1) << 1);
	out[n++] = (uint8_t)(((tx_len - 1) << 1) | 1);
	return n;
}

/* ---- the bulk transport on the ID bus ------------------------------------ */

/* A frame to the case: BD, sequence, length of the data (bit 7: more follows),
 * the reply length the iPad reads, the operation and the endpoint. */
static size_t bulk_frame(uint8_t seq, bool more, uint8_t rxlen, uint8_t op, uint8_t ep,
			 const uint8_t *data, size_t len, uint8_t *out)
{
	size_t n = 0;

	out[n++] = 0xbd;
	out[n++] = seq;
	out[n++] = (uint8_t)((len & 0x3f) | (more ? 0x80 : 0));
	out[n++] = rxlen;
	out[n++] = op;
	out[n++] = ep;
	if (len)
		memcpy(out + n, data, len);
	return n + len;
}

/* A reply from the case: BE (an answer to our frame), BC (data the case sends
 * on its own) or BA (nothing). The data length is the low six bits of the
 * flags; the caller reads enough bytes for it. */
struct bulk_reply {
	uint8_t kind, seq, flags, op, ep;
	const uint8_t *data;
	size_t len;
	bool more;
};

static bool bulk_parse(const uint8_t *buf, size_t n, struct bulk_reply *r)
{
	if (n < 5 || (buf[0] != 0xbe && buf[0] != 0xbc && buf[0] != 0xba))
		return false;
	r->kind = buf[0];
	r->seq = buf[1];
	r->flags = buf[2];
	r->op = buf[3];
	r->ep = buf[4];
	r->data = buf + 5;
	r->len = buf[2] & 0x3f;
	r->more = buf[2] & 0x80;
	return true;
}

/* ---- iAP2 ------------------------------------------------------------------ */

static uint8_t iap2_checksum(const uint8_t *b, size_t n)
{
	unsigned sum = 0;

	for (size_t i = 0; i < n; i++)
		sum += b[i];
	return (uint8_t)(-sum & 0xff);
}

/* A link packet: ff 5a, length, control, sequence, acknowledgement, session,
 * header checksum; with a payload, the payload and its checksum. */
static size_t iap2_packet(uint8_t ctl, uint8_t seq, uint8_t ack, uint8_t session,
			  const uint8_t *payload, size_t len, uint8_t *out)
{
	size_t total = 9 + (len ? len + 1 : 0);

	out[0] = 0xff;
	out[1] = 0x5a;
	out[2] = (uint8_t)(total >> 8);
	out[3] = (uint8_t)total;
	out[4] = ctl;
	out[5] = seq;
	out[6] = ack;
	out[7] = session;
	out[8] = iap2_checksum(out, 8);
	if (!len)
		return 9;
	memcpy(out + 9, payload, len);
	out[9 + len] = iap2_checksum(payload, len);
	return total;
}

/* A control session message: 40 40, length, message id, parameters. */
static size_t iap2_control(uint16_t msgid, const uint8_t *params, size_t len, uint8_t *out)
{
	size_t total = 6 + len;

	out[0] = 0x40;
	out[1] = 0x40;
	out[2] = (uint8_t)(total >> 8);
	out[3] = (uint8_t)total;
	out[4] = (uint8_t)(msgid >> 8);
	out[5] = (uint8_t)msgid;
	if (len)
		memcpy(out + 6, params, len);
	return total;
}

/* The PowerUpdate parameters for the ones StartPowerUpdates asks for, each
 * as length, id, value. The values are the ones iPadOS sent to a Rugged
 * Combo 3 with nothing plugged into the iPad (parameter 6: 7000). What each
 * one means beyond that is not known; the case only needs an answer. */
static size_t power_update(const uint8_t *start_params, size_t len, uint8_t *out)
{
	static const struct {
		uint16_t id;
		uint8_t len;
		uint8_t value[2];
	} known[] = {
		{0, 2, {0x00, 0x00}},
		{1, 1, {0x00}},
		{2, 1, {0x01}},
		{4, 1, {0x00}},
		{5, 1, {0x01}},
		{6, 2, {0x1b, 0x58}},
	};
	size_t n = 0;

	for (size_t at = 0; at + 4 <= len;) {
		size_t plen = (size_t)start_params[at] << 8 | start_params[at + 1];
		uint16_t id = (uint16_t)(start_params[at + 2] << 8 | start_params[at + 3]);

		if (plen < 4)
			break;
		for (size_t k = 0; k < sizeof(known) / sizeof(known[0]); k++) {
			if (known[k].id != id)
				continue;
			out[n++] = 0;
			out[n++] = (uint8_t)(4 + known[k].len);
			out[n++] = (uint8_t)(id >> 8);
			out[n++] = (uint8_t)id;
			memcpy(out + n, known[k].value, known[k].len);
			n += known[k].len;
		}
		at += plen;
	}
	return n;
}

/* Report 2 is the case's Keyboard Power usage: it comes with the first key
 * after a pause, and passed on it would suspend the iPad. */
static bool report_forwarded(const uint8_t *report, size_t len)
{
	return len > 0 && report[0] != 2;
}

/* Reassembles link packets from the bytes the case sends on its iAP
 * endpoint, which may split a packet or carry several. */
#define IAP2_MAX 1100

struct iap2_rx {
	uint8_t buf[IAP2_MAX];
	size_t n;
};

static void iap2_feed(struct iap2_rx *s, const uint8_t *data, size_t n,
		      void (*packet)(void *ctx, const uint8_t *p, size_t n), void *ctx)
{
	for (size_t i = 0; i < n; i++) {
		if (s->n == sizeof(s->buf))
			s->n = 0;
		s->buf[s->n++] = data[i];
		for (;;) {
			size_t skip = 0, total;

			while (skip < s->n && !(s->buf[skip] == 0xff &&
						(skip + 1 == s->n || s->buf[skip + 1] == 0x5a)))
				skip++;
			if (skip) {
				memmove(s->buf, s->buf + skip, s->n - skip);
				s->n -= skip;
			}
			if (s->n < 9)
				break;
			total = (size_t)s->buf[2] << 8 | s->buf[3];
			if (iap2_checksum(s->buf, 8) != s->buf[8] || total < 9 || total == 10 ||
			    total > sizeof(s->buf)) {
				/* Not a packet start after all: look again one byte on. */
				memmove(s->buf, s->buf + 1, s->n - 1);
				s->n--;
				continue;
			}
			if (s->n < total)
				break;
			if (total == 9 || iap2_checksum(s->buf + 9, total - 10) == s->buf[total - 1])
				packet(ctx, s->buf, total);
			memmove(s->buf, s->buf + total, s->n - total);
			s->n -= total;
		}
	}
}

/* ---- finding the controller ------------------------------------------------ */

/* Where the controller is: its I2C bus and address, and the GPIO lines of its
 * reset and interrupt as GPIO chip and line (line -1: none). */
struct chip_paths {
	int bus;
	uint8_t addr;
	char reset_chip[32];
	int reset_line;
	bool reset_active_low;
	char irq_chip[32];
	int irq_line;
};

static size_t read_file(const char *path, uint8_t *buf, size_t max)
{
	int fd = open(path, O_RDONLY | O_CLOEXEC);
	ssize_t n;

	if (fd < 0)
		return 0;
	n = read(fd, buf, max);
	close(fd);
	return n > 0 ? (size_t)n : 0;
}

static uint32_t be32(const uint8_t *b)
{
	return (uint32_t)b[0] << 24 | (uint32_t)b[1] << 16 | (uint32_t)b[2] << 8 | b[3];
}

/* The gpiochip whose device-tree node has this phandle. */
static bool gpiochip_by_phandle(const char *sysroot, uint32_t phandle, char *name, size_t size)
{
	char path[512];
	DIR *dir;
	struct dirent *e;
	bool found = false;

	snprintf(path, sizeof(path), "%s/sys/bus/gpio/devices", sysroot);
	dir = opendir(path);
	if (!dir)
		return false;
	while (!found && (e = readdir(dir))) {
		uint8_t b[4];

		if (strncmp(e->d_name, "gpiochip", 8) != 0)
			continue;
		size_t len = strlen(e->d_name);

		snprintf(path, sizeof(path), "%s/sys/bus/gpio/devices/%s/of_node/phandle", sysroot, e->d_name);
		if (len < size && read_file(path, b, sizeof(b)) == 4 && be32(b) == phandle) {
			memcpy(name, e->d_name, len + 1);
			found = true;
		}
	}
	closedir(dir);
	return found;
}

/* A GPIO specifier (phandle, line, flags) of the controller's node. */
static bool gpio_property(const char *sysroot, const char *node, const char *prop,
			  char *chip, size_t size, int *line, uint32_t *flags)
{
	char path[512];
	uint8_t b[12];

	snprintf(path, sizeof(path), "%s/%s", node, prop);
	if (read_file(path, b, sizeof(b)) != 12 || !gpiochip_by_phandle(sysroot, be32(b), chip, size))
		return false;
	*line = (int)be32(b + 4);
	*flags = be32(b + 8);
	return true;
}

/* The I2C client whose device-tree node is compatible with COMPATIBLE, as
 * sysfs under sysroot shows it ("/" on the device). */
static bool find_chip(const char *sysroot, struct chip_paths *out)
{
	char path[1024], node[512];
	DIR *dir;
	struct dirent *e;
	bool found = false;

	snprintf(path, sizeof(path), "%s/sys/bus/i2c/devices", sysroot);
	dir = opendir(path);
	if (!dir)
		return false;
	while (!found && (e = readdir(dir))) {
		uint8_t compat[512];
		size_t n;
		int bus;
		unsigned addr;
		char end;

		if (sscanf(e->d_name, "%d-%x%c", &bus, &addr, &end) != 2 || addr > 0x7f)
			continue;
		snprintf(node, sizeof(node), "%s/sys/bus/i2c/devices/%s/of_node", sysroot, e->d_name);
		snprintf(path, sizeof(path), "%s/compatible", node);
		n = read_file(path, compat, sizeof(compat));
		for (size_t at = 0; at < n; at += strnlen((char *)compat + at, n - at) + 1) {
			if (strncmp((char *)compat + at, COMPATIBLE, n - at) == 0)
				found = true;
		}
		if (!found)
			continue;
		uint32_t flags;

		memset(out, 0, sizeof(*out));
		out->bus = bus;
		out->addr = (uint8_t)addr;
		if (gpio_property(sysroot, node, "reset-gpios", out->reset_chip, sizeof(out->reset_chip),
				  &out->reset_line, &flags))
			out->reset_active_low = flags & 1;
		else
			out->reset_line = -1;
		if (!gpio_property(sysroot, node, "interrupts-extended", out->irq_chip, sizeof(out->irq_chip),
				   &out->irq_line, &flags))
			out->irq_line = -1;
	}
	closedir(dir);
	return found;
}

/* "gpiochipN:LINE" or "none". */
static bool parse_line(const char *arg, char *chip, size_t size, int *line)
{
	const char *colon = strchr(arg, ':');
	char *end;
	long n;

	if (strcmp(arg, "none") == 0) {
		*line = -1;
		return true;
	}
	if (!colon || colon == arg || (size_t)(colon - arg) >= size)
		return false;
	n = strtol(colon + 1, &end, 10);
	if (*end || end == colon + 1 || n < 0)
		return false;
	snprintf(chip, size, "%.*s", (int)(colon - arg), arg);
	*line = (int)n;
	return true;
}

/* The test switch: --bus N --address A [--reset CHIP:LINE|none]
 * [--irq CHIP:LINE|none] name the controller instead of the device tree.
 * The reset is taken as active low, as on every iPad that has the node.
 * Other arguments are left for the caller. */
static bool parse_chip_args(int argc, char **argv, struct chip_paths *out, bool *named)
{
	bool bus = false, addr = false;

	memset(out, 0, sizeof(*out));
	out->reset_line = out->irq_line = -1;
	out->reset_active_low = true;
	for (int i = 1; i < argc; i++) {
		const char *opt = argv[i], *val = i + 1 < argc ? argv[i + 1] : NULL;
		char *end;
		long n;

		if (strcmp(opt, "--bus") && strcmp(opt, "--address") && strcmp(opt, "--reset") &&
		    strcmp(opt, "--irq"))
			continue;
		if (!val)
			return false;
		i++;
		if (strcmp(opt, "--bus") == 0) {
			n = strtol(val, &end, 10);
			if (*end || end == val || n < 0)
				return false;
			out->bus = (int)n;
			bus = true;
		} else if (strcmp(opt, "--address") == 0) {
			n = strtol(val, &end, 0);
			if (*end || end == val || n < 0 || n > 0x7f)
				return false;
			out->addr = (uint8_t)n;
			addr = true;
		} else if (strcmp(opt, "--reset") == 0) {
			if (!parse_line(val, out->reset_chip, sizeof(out->reset_chip), &out->reset_line))
				return false;
		} else if (!parse_line(val, out->irq_chip, sizeof(out->irq_chip), &out->irq_line)) {
			return false;
		}
	}
	*named = bus || addr;
	return bus == addr;
}

static void print_paths(FILE *f, const struct chip_paths *p)
{
	fprintf(f, "bus %d addr %02x", p->bus, p->addr);
	if (p->reset_line >= 0)
		fprintf(f, " reset %s %d %s", p->reset_chip, p->reset_line, p->reset_active_low ? "low" : "high");
	else
		fprintf(f, " reset none");
	if (p->irq_line >= 0)
		fprintf(f, " irq %s %d\n", p->irq_chip, p->irq_line);
	else
		fprintf(f, " irq none\n");
}

static void sleep_ms(unsigned ms)
{
	struct timespec ts = {.tv_sec = ms / 1000, .tv_nsec = (long)(ms % 1000) * 1000000};

	while (nanosleep(&ts, &ts) < 0 && errno == EINTR)
		;
}

#ifdef __linux__

/* ---- talking to the controller --------------------------------------------- */

struct chip {
	int i2c_fd;
	uint8_t addr;
	int reset_fd; /* the reset line's request, or -1 */
};

static int i2c_transfer(struct chip *c, uint16_t flags, uint8_t *buf, size_t n)
{
	struct i2c_msg msg = {.addr = c->addr, .flags = flags, .len = (uint16_t)n, .buf = buf};
	struct i2c_rdwr_ioctl_data data = {.msgs = &msg, .nmsgs = 1};

	return ioctl(c->i2c_fd, I2C_RDWR, &data) < 0 ? -errno : 0;
}

/* The register address and the read go as two transfers, as iPadOS and the
 * register map in docs/bring-up/smart-connector.md have them. */
static int reg_read(struct chip *c, uint8_t reg, uint8_t *buf, size_t n)
{
	int err = i2c_transfer(c, 0, &reg, 1);

	return err ? err : i2c_transfer(c, I2C_M_RD, buf, n);
}

static int reg_write(struct chip *c, uint8_t reg, const uint8_t *buf, size_t n)
{
	uint8_t b[80];

	if (n + 1 > sizeof(b))
		return -EINVAL;
	b[0] = reg;
	memcpy(b + 1, buf, n);
	return i2c_transfer(c, 0, b, n + 1);
}

static int reg_get(struct chip *c, uint8_t reg)
{
	uint8_t v;
	int err = reg_read(c, reg, &v, 1);

	return err ? err : v;
}

static int reg_set(struct chip *c, uint8_t reg, uint8_t v)
{
	return reg_write(c, reg, &v, 1);
}

/* Requests one line of a GPIO chip; returns the line request's descriptor. */
static int gpio_request(const char *chip, int line, uint64_t flags, bool value)
{
	char path[64];
	struct gpio_v2_line_request req;
	int fd, err;

	snprintf(path, sizeof(path), "/dev/%s", chip);
	fd = open(path, O_RDONLY | O_CLOEXEC);
	if (fd < 0)
		return -errno;
	memset(&req, 0, sizeof(req));
	req.offsets[0] = (uint32_t)line;
	req.num_lines = 1;
	snprintf(req.consumer, sizeof(req.consumer), "orchard-smart-connector");
	req.config.flags = flags;
	if (flags & GPIO_V2_LINE_FLAG_OUTPUT) {
		req.config.num_attrs = 1;
		req.config.attrs[0].attr.id = GPIO_V2_LINE_ATTR_ID_OUTPUT_VALUES;
		req.config.attrs[0].attr.values = value;
		req.config.attrs[0].mask = 1;
	}
	err = ioctl(fd, GPIO_V2_GET_LINE_IOCTL, &req) < 0 ? -errno : 0;
	close(fd);
	return err ? err : req.fd;
}

static int gpio_set(int fd, bool value)
{
	struct gpio_v2_line_values v = {.bits = value, .mask = 1};

	return ioctl(fd, GPIO_V2_LINE_SET_VALUES_IOCTL, &v) < 0 ? -errno : 0;
}

/* Opens the controller's bus and takes its reset line (released). */
static int chip_open(const struct chip_paths *p, struct chip *c)
{
	char path[32];

	c->addr = p->addr;
	c->reset_fd = -1;
	snprintf(path, sizeof(path), "/dev/i2c-%d", p->bus);
	c->i2c_fd = open(path, O_RDWR | O_CLOEXEC);
	if (c->i2c_fd < 0)
		return -errno;
	if (p->reset_line >= 0) {
		uint64_t flags = GPIO_V2_LINE_FLAG_OUTPUT | (p->reset_active_low ? GPIO_V2_LINE_FLAG_ACTIVE_LOW : 0);
		int fd = gpio_request(p->reset_chip, p->reset_line, flags, false);

		if (fd < 0) {
			close(c->i2c_fd);
			return fd;
		}
		c->reset_fd = fd;
	}
	return 0;
}

/* Resets the controller as iPadOS does (resetIC), then sets it up for the ID
 * bus the way the case was brought up on an iPad 8: CONTROL bit 0 off (it
 * keeps the connector unpowered), bit 2 off and 0x06 bits 5:4 = 10 (low-speed
 * ID bus, setHighSpeedMode(0)), 0x03 = 0x38 on revision a0. Without a reset
 * line only the setup is done. */
static int chip_reset(struct chip *c)
{
	int v = -EIO;

	if (c->reset_fd >= 0) {
		int err = gpio_set(c->reset_fd, true);

		if (err)
			return err;
		sleep_ms(10);
		err = gpio_set(c->reset_fd, false);
		if (err)
			return err;
		sleep_ms(5);
		for (int i = 0; i < 20; i++) {
			v = reg_get(c, 0x73);
			if (v == 0x74)
				break;
			sleep_ms(5);
		}
		if (v != 0x74)
			return v < 0 ? v : -ENODEV;
	}
	if ((v = reg_get(c, 0x00)) < 0 || reg_set(c, 0x00, (uint8_t)(v & ~0x05)) ||
	    (v = reg_get(c, 0x06)) < 0 || reg_set(c, 0x06, (uint8_t)((v & ~0x30) | 0x20)))
		return v < 0 ? v : -EIO;
	if ((v = reg_get(c, 0xd1)) < 0)
		return v;
	if (v == 0xa0 && reg_set(c, 0x03, 0x38))
		return -EIO;
	return 0;
}

/* --probe-only: reset and set up the controller, wait up to 3 s for a case
 * and print the registers that show how it went. */
static int probe_only(const struct chip_paths *p)
{
	static const uint8_t regs[] = {0x00, 0x01, 0x02, 0x03, 0x06, 0x0c, 0x0d, 0x73};
	struct chip c;
	int err = chip_open(p, &c);

	if (err || (err = chip_reset(&c))) {
		fprintf(stderr, "orchard-smart-connector: %s\n", strerror(-err));
		return 1;
	}
	for (int i = 0; i < 300 && reg_get(&c, 0x0c) != 0x80; i++)
		sleep_ms(10);
	for (size_t i = 0; i < sizeof(regs); i++)
		printf(i ? " %02x=%02x" : "%02x=%02x", regs[i], reg_get(&c, regs[i]) & 0xff);
	printf("\n");
	return 0;
}

#endif

/* ---- --test ---------------------------------------------------------------- */

static size_t parse_hex(char *s, uint8_t *out, size_t max)
{
	size_t n = 0;

	for (char *tok = strtok(s, " \t\n"); tok && n < max; tok = strtok(NULL, " \t\n"))
		out[n++] = (uint8_t)strtoul(tok, NULL, 16);
	return n;
}

static void print_hex(const uint8_t *b, size_t n)
{
	for (size_t i = 0; i < n; i++)
		printf(i ? " %02x" : "%02x", b[i]);
	printf("\n");
}

static void test_packet(void *ctx, const uint8_t *p, size_t n)
{
	(void)ctx;
	printf("packet %02x %u %u %u %zu\n", p[4], p[5], p[6], p[7], n > 9 ? n - 10 : 0);
}

static int run_test(void)
{
	char line[8192];
	uint8_t in[2048], out[2048];

	while (fgets(line, sizeof(line), stdin)) {
		char *rest = line, *cmd = strsep(&rest, " \n");
		size_t n;

		if (!rest)
			rest = line + strlen(line);
		if (strcmp(cmd, "idbus") == 0) {
			n = parse_hex(rest, in, sizeof(in));
			if (n < 2)
				return 1;
			print_hex(out, idbus_block(in + 1, n - 1, in[0], out));
		} else if (strcmp(cmd, "bulk") == 0) {
			n = parse_hex(rest, in, sizeof(in));
			if (n < 5)
				return 1;
			print_hex(out, bulk_frame(in[0], in[1], in[2], in[3], in[4], in + 5, n - 5, out));
		} else if (strcmp(cmd, "parse") == 0) {
			struct bulk_reply r;

			n = parse_hex(rest, in, sizeof(in));
			if (bulk_parse(in, n, &r))
				printf("%02x %u %02x %u %u %zu\n", r.kind, r.seq, r.op, r.ep, r.more, r.len);
			else
				printf("bad\n");
		} else if (strcmp(cmd, "iap2") == 0) {
			n = parse_hex(rest, in, sizeof(in));
			if (n < 4)
				return 1;
			print_hex(out, iap2_packet(in[0], in[1], in[2], in[3], in + 4, n - 4, out));
		} else if (strcmp(cmd, "control") == 0) {
			char *id = strsep(&rest, " \n");
			uint16_t msgid = (uint16_t)strtoul(id, NULL, 16);

			n = rest ? parse_hex(rest, in, sizeof(in)) : 0;
			print_hex(out, iap2_control(msgid, in, n, out));
		} else if (strcmp(cmd, "power") == 0) {
			n = parse_hex(rest, in, sizeof(in));
			print_hex(out, power_update(in, n, out));
		} else if (strcmp(cmd, "forward") == 0) {
			n = parse_hex(rest, in, sizeof(in));
			printf("%s\n", report_forwarded(in, n) ? "yes" : "no");
		} else if (strcmp(cmd, "feed") == 0) {
			struct iap2_rx rx = {.n = 0};
			char *chunk;

			while ((chunk = strsep(&rest, "|"))) {
				n = parse_hex(chunk, in, sizeof(in));
				iap2_feed(&rx, in, n, test_packet, NULL);
			}
		} else if (strcmp(cmd, "find") == 0) {
			struct chip_paths p;

			rest[strcspn(rest, "\n")] = 0;
			if (find_chip(rest, &p))
				print_paths(stdout, &p);
			else
				printf("none\n");
		} else if (strcmp(cmd, "args") == 0) {
			char *argv[32] = {"orchard-smart-connector"}, *tok;
			int argc = 1;
			struct chip_paths p;
			bool named;

			while (argc < 31 && (tok = strsep(&rest, " \n")))
				if (*tok)
					argv[argc++] = tok;
			if (parse_chip_args(argc, argv, &p, &named) && named)
				print_paths(stdout, &p);
			else
				printf("bad\n");
		} else {
			fprintf(stderr, "unknown test command: %s\n", cmd);
			return 1;
		}
	}
	return 0;
}

static void usage(void)
{
	fprintf(stderr, "usage: orchard-smart-connector [--test]\n"
			"       orchard-smart-connector [--bus N --address A [--reset CHIP:LINE|none]\n"
			"                               [--irq CHIP:LINE|none]] [--probe-only]\n");
}

int main(int argc, char **argv)
{
	struct chip_paths p;
	bool named, probe = false;

	if (argc == 2 && strcmp(argv[1], "--test") == 0)
		return run_test();
	for (int i = 1; i < argc; i++) {
		if (strcmp(argv[i], "--probe-only") == 0) {
			probe = true;
		} else if (strcmp(argv[i], "--bus") && strcmp(argv[i], "--address") &&
			   strcmp(argv[i], "--reset") && strcmp(argv[i], "--irq")) {
			usage();
			return 2;
		} else {
			i++;
		}
	}
	if (!parse_chip_args(argc, argv, &p, &named)) {
		usage();
		return 2;
	}
	if (!named && !find_chip("", &p)) {
		fprintf(stderr, "orchard-smart-connector: no %s in the device tree\n", COMPATIBLE);
		return 0;
	}
	fprintf(stderr, "orchard-smart-connector: ");
	print_paths(stderr, &p);
#ifdef __linux__
	if (probe)
		return probe_only(&p);
#endif
	usage();
	return 2;
}
