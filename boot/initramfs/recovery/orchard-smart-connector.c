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
#include <signal.h>
#include <sys/ioctl.h>
#include <sys/random.h>
#include <linux/gpio.h>
#include <linux/hid.h>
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
/* The most data one frame carries: the TX block ends at 0x61 and starts no
 * lower than 0x20, so the frame (6 bytes of header) is at most 0x40 long. */
#define BULK_TX_MAX 58

/* 0 when the data does not fit into one frame. */
static size_t bulk_frame(uint8_t seq, bool more, uint8_t rxlen, uint8_t op, uint8_t ep,
			 const uint8_t *data, size_t len, uint8_t *out)
{
	size_t n = 0;

	if (len > BULK_TX_MAX)
		return 0;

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
	unsigned answered = 0;

	/* Each one once, however often the case asks: out holds at most 36 bytes. */
	for (size_t at = 0; at + 4 <= len;) {
		size_t plen = (size_t)start_params[at] << 8 | start_params[at + 1];
		uint16_t id = (uint16_t)(start_params[at + 2] << 8 | start_params[at + 3]);

		if (plen < 4)
			break;
		for (size_t k = 0; k < sizeof(known) / sizeof(known[0]); k++) {
			if (known[k].id != id || answered & 1u << k)
				continue;
			answered |= 1u << k;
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

/* The report ID of the case's Keyboard Power input, or 0 if it has none in
 * a report of its own. A report counts when its only non-constant input
 * fields name usage 0x07:0x66 with a Usage item (the key array's usage range
 * spans 0x66 too, so a range is not one). The Rugged Combo 3's is report 2. */
static int power_report_id(const uint8_t *desc, size_t len)
{
	unsigned page = 0, id = 0;
	bool power = false, other = false;
	uint8_t has_power[32] = {0}, has_other[32] = {0};

	for (size_t at = 0; at < len;) {
		uint8_t prefix = desc[at];
		size_t size = (size_t[]){0, 1, 2, 4}[prefix & 3];
		uint32_t value = 0;

		if (prefix == 0xfe) {
			if (at + 1 >= len)
				break;
			at += 3 + (size_t)desc[at + 1];
			continue;
		}
		if (at + 1 + size > len)
			break;
		for (size_t i = 0; i < size; i++)
			value |= (uint32_t)desc[at + 1 + i] << (8 * i);
		switch (prefix & 0xfc) {
		case 0x04:	/* Usage Page */
			page = value;
			break;
		case 0x84:	/* Report ID */
			id = value & 0xff;
			break;
		case 0x08:	/* Usage */
			if ((size == 4 ? value >> 16 : page) == 0x07 && (value & 0xffff) == 0x66)
				power = true;
			else
				other = true;
			break;
		case 0x18: case 0x28:	/* Usage Minimum, Maximum */
			other = true;
			break;
		case 0x80:	/* Input */
			if (!(value & 1)) {	/* not a constant (padding) field */
				if (power && !other)
					has_power[id / 8] |= (uint8_t)(1u << (id % 8));
				else
					has_other[id / 8] |= (uint8_t)(1u << (id % 8));
			}
			power = other = false;
			break;
		case 0x90: case 0xa0: case 0xb0: case 0xc0:	/* other main items */
			power = other = false;
			break;
		}
		at += 1 + size;
	}
	for (unsigned r = 1; r < 256; r++)
		if (has_power[r / 8] & (1u << (r % 8)) && !(has_other[r / 8] & (1u << (r % 8))))
			return (int)r;
	return 0;
}

/* The Keyboard Power report comes with the first key after a pause, and
 * passed on it would suspend the iPad. */
static bool report_forwarded(const uint8_t *report, size_t len, int power_id)
{
	return len > 0 && !(power_id && report[0] == power_id);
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

/* The host's side of the iAP2 link and its control session, as far as a
 * keyboard case needs it: answer the case's SYN with its own link
 * parameters, then send AuthenticationSucceeded before anything else (any
 * other first message restarts the case) and StartIdentification, accept the
 * identification and answer StartPowerUpdates. */
#define IAP2_SYN 0x80
#define IAP2_ACK 0x40
#define IAP2_RST 0x10
#define IAP2_CONTROL_SESSION 1

struct iap2_link_ops {
	int (*send)(void *ctx, const uint8_t *packet, size_t n);
	int (*identified)(void *ctx, const char *name, const char *description);
	void (*ready)(void *ctx);
};

struct iap2_link {
	const struct iap2_link_ops *ops;
	void *ctx;
	uint8_t seq, ack;
	bool linked;
	int sent_first; /* how many of AuthenticationSucceeded, StartIdentification */
	uint8_t msg[1024];
	size_t msg_n;
	int err;
};

static void iap2_link_init(struct iap2_link *l, const struct iap2_link_ops *ops, void *ctx)
{
	memset(l, 0, sizeof(*l));
	l->ops = ops;
	l->ctx = ctx;
	l->seq = 0x2b;
}

static int iap2_send(struct iap2_link *l, uint8_t ctl, uint8_t session, const uint8_t *payload, size_t len)
{
	uint8_t p[IAP2_MAX];

	if (len + 10 > sizeof(p))
		return -EMSGSIZE;
	if (len || (ctl & IAP2_SYN))
		l->seq++;
	return l->ops->send(l->ctx, p, iap2_packet(ctl, l->seq, l->ack, session, payload, len, p));
}

static int iap2_send_control(struct iap2_link *l, uint16_t msgid, const uint8_t *params, size_t len)
{
	uint8_t m[256];

	if (len + 6 > sizeof(m))
		return -EMSGSIZE;
	return iap2_send(l, IAP2_ACK, IAP2_CONTROL_SESSION, m, iap2_control(msgid, params, len, m));
}

/* A string parameter of a control message, if it is one. */
static void param_string(const uint8_t *v, size_t n, char *out, size_t size)
{
	size_t len = 0;

	while (len < n && v[len] && len + 1 < size && v[len] >= 0x20 && v[len] < 0x7f)
		len++;
	memcpy(out, v, len);
	out[len] = 0;
}

/* The keyboard's name from IdentificationInformation: maker and name
 * (parameters 2 and 0), and for the log its model and firmware (1 and 4). */
static void identification(const uint8_t *params, size_t len, char *name, size_t name_size,
			   char *description, size_t description_size)
{
	char product[64] = "", model[64] = "", maker[64] = "", firmware[64] = "";

	for (size_t at = 0; at + 4 <= len;) {
		size_t plen = (size_t)params[at] << 8 | params[at + 1];
		uint16_t id = (uint16_t)(params[at + 2] << 8 | params[at + 3]);
		char *field = id == 0 ? product : id == 1 ? model : id == 2 ? maker : id == 4 ? firmware : NULL;

		if (plen < 4 || at + plen > len)
			break;
		if (field)
			param_string(params + at + 4, plen - 4, field, 64);
		at += plen;
	}
	if (!*product)
		snprintf(name, name_size, "Smart Connector keyboard");
	else if (*maker && strncmp(product, maker, strlen(maker)) != 0)
		snprintf(name, name_size, "%s %s", maker, product);
	else
		snprintf(name, name_size, "%s", product);
	if (*model && *firmware)
		snprintf(description, description_size, "%s (%s, firmware %s)", name, model, firmware);
	else if (*model || *firmware)
		snprintf(description, description_size, "%s (%s%s)", name, *model ? model : "firmware ",
			 *model ? "" : firmware);
	else
		snprintf(description, description_size, "%s", name);
}

static int iap2_control_message(struct iap2_link *l, const uint8_t *m, size_t n)
{
	uint16_t msgid = (uint16_t)(m[4] << 8 | m[5]);

	if (msgid == 0x1d01) {
		char name[160], description[400];
		int err;

		identification(m + 6, n - 6, name, sizeof(name), description, sizeof(description));
		err = l->ops->identified(l->ctx, name, description);
		return err ? err : iap2_send_control(l, 0x1d02, NULL, 0);
	}
	if (msgid == 0xae00) {
		uint8_t params[64];
		int err = iap2_send_control(l, 0xae01, params, power_update(m + 6, n - 6, params));

		if (!err)
			l->ops->ready(l->ctx);
		return err;
	}
	return 0;
}

/* One packet from the case. Returns -ECONNRESET when the case resets the
 * link, or the error of an answer that could not be sent. */
static int iap2_link_packet(struct iap2_link *l, const uint8_t *p, size_t n)
{
	uint8_t ctl = p[4], seq = p[5], session = p[7];
	const uint8_t *payload = p + 9;
	size_t len = n > 9 ? n - 10 : 0;
	int err;

	if (ctl & IAP2_RST)
		return -ECONNRESET;
	if (ctl & IAP2_SYN) {
		l->ack = seq;
		return iap2_send(l, IAP2_SYN | IAP2_ACK, 0, payload, len);
	}
	if (len) {
		l->ack = seq;
		if (session == IAP2_CONTROL_SESSION) {
			if (l->msg_n + len > sizeof(l->msg))
				l->msg_n = 0;
			if (len <= sizeof(l->msg)) {
				memcpy(l->msg + l->msg_n, payload, len);
				l->msg_n += len;
			}
			while (l->msg_n >= 6 && l->msg[0] == 0x40 && l->msg[1] == 0x40) {
				size_t mlen = (size_t)l->msg[2] << 8 | l->msg[3];

				if (mlen < 6) {
					l->msg_n = 0;
					break;
				}
				if (l->msg_n < mlen)
					break;
				err = iap2_control_message(l, l->msg, mlen);
				if (err)
					return err;
				memmove(l->msg, l->msg + mlen, l->msg_n - mlen);
				l->msg_n -= mlen;
			}
			if (l->msg_n >= 2 && !(l->msg[0] == 0x40 && l->msg[1] == 0x40))
				l->msg_n = 0;
		}
		return iap2_send(l, IAP2_ACK, 0, NULL, 0);
	}
	if (ctl & IAP2_ACK) {
		static const uint16_t first[] = {0xaa05, 0x1d00};

		l->linked = true;
		/* Only the ack of what was sent last moves on: AuthenticationSucceeded
		 * must be acked before StartIdentification goes out. */
		if (l->sent_first < 2 && p[6] == l->seq)
			return iap2_send_control(l, first[l->sent_first++], NULL, 0);
	}
	return 0;
}

static void iap2_link_feed(void *ctx, const uint8_t *p, size_t n)
{
	struct iap2_link *l = ctx;

	if (!l->err)
		l->err = iap2_link_packet(l, p, n);
}

/* The pause before the next try: 5 s, then twice the last, at most 5 min. */
static int backoff_next(int previous_s)
{
	if (previous_s <= 0)
		return 5;
	return previous_s >= 150 ? 300 : previous_s * 2;
}

/* The pause after a session: none when the case was taken off (the next
 * try waits for it to come back), a fresh start after a session that ran a
 * minute, else the next step of the backoff. */
static int pause_after(int pause_s, bool removed, long long ran_ms)
{
	if (removed)
		return 0;
	return backoff_next(ran_ms > 60000 ? 0 : pause_s);
}

/* A case that restarted answers every read with BA at once, dozens a
 * second; a healthy one leaves the read open. Ten BAs, each within a second
 * of the one before, mean it restarted. */
struct ba_watch {
	int n;
	long long last;
};

static bool ba_restarted(struct ba_watch *w, long long now)
{
	if (w->n && now - w->last > 1000)
		w->n = 0;
	w->n++;
	w->last = now;
	return w->n >= 10;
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

/* Whether a node under the device tree at dir is compatible with COMPATIBLE,
 * also before its I2C client is registered. */
static bool in_device_tree(const char *dir, int depth)
{
	char path[1024];
	uint8_t compat[512];
	size_t n;
	DIR *d;
	struct dirent *e;
	bool found = false;

	snprintf(path, sizeof(path), "%s/compatible", dir);
	n = read_file(path, compat, sizeof(compat));
	for (size_t at = 0; at < n; at += strnlen((char *)compat + at, n - at) + 1)
		if (strncmp((char *)compat + at, COMPATIBLE, n - at) == 0)
			return true;
	if (depth == 0 || !(d = opendir(dir)))
		return false;
	while (!found && (e = readdir(d))) {
		if (e->d_name[0] == '.' || e->d_type != DT_DIR)
			continue;
		if ((size_t)snprintf(path, sizeof(path), "%s/%s", dir, e->d_name) < sizeof(path))
			found = in_device_tree(path, depth - 1);
	}
	closedir(d);
	return found;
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
	if (c->i2c_fd < 0) {
		int err = -errno;

		fprintf(stderr, "orchard-smart-connector: %s: %s%s\n", path, strerror(-err),
			err == -ENOENT ? " (is i2c-dev loaded?)" : "");
		return err;
	}
	if (p->reset_line >= 0) {
		uint64_t flags = GPIO_V2_LINE_FLAG_OUTPUT | (p->reset_active_low ? GPIO_V2_LINE_FLAG_ACTIVE_LOW : 0);
		int fd = gpio_request(p->reset_chip, p->reset_line, flags, false);

		if (fd < 0) {
			fprintf(stderr, "orchard-smart-connector: reset line %s:%d: %s\n", p->reset_chip,
				p->reset_line, strerror(-fd));
			close(c->i2c_fd);
			c->i2c_fd = -1;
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

/* Milliseconds since boot, 64-bit also on ARMv7 (a 32-bit long would wrap
 * after 24 days). */
static long long now_ms(void)
{
	struct timespec ts;

	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (long long)ts.tv_sec * 1000 + ts.tv_nsec / 1000000;
}

static volatile sig_atomic_t stopping;

static void on_signal(int sig)
{
	(void)sig;
	stopping = 1;
}

/* Sleeps, but wakes for SIGTERM. */
static void pause_ms(long long ms)
{
	long long end = now_ms() + ms;

	while (!stopping && now_ms() < end)
		sleep_ms(ms > 100 ? 100 : (unsigned)ms);
}

#define BULK_RX 0x3a              /* the largest reply the host takes per part */
#define WINDOW (5 + BULK_RX)      /* a bulk reply as read from 0x20 */
#define FUNC_EA 1                 /* the case's functions (B2) */
#define FUNC_HID 2
#define FUNC_I2C 3
#define FUNC_IAP 4
#define AUTH_ADDR 0x10            /* the MFi coprocessor behind the I2C tunnel */

/* Starts an ID-bus request: clears the events, zeroes the RX window and
 * writes the request block. */
static int idbus_start(struct chip *c, const uint8_t *tx, size_t tx_len, size_t rx_len)
{
	uint8_t block[80], zero[16] = {0};
	int e = reg_get(c, 0x0d), err;

	if (e < 0)
		return e;
	if (e && (err = reg_set(c, 0x0d, (uint8_t)e)))
		return err;
	if ((err = reg_write(c, 0x20, zero, sizeof(zero))))
		return err;
	return reg_write(c, (uint8_t)(0x60 - tx_len), block, idbus_block(tx, tx_len, rx_len, block));
}

/* Waits until the engine is done (0x61 bit 7 clear). On timeout the request
 * is abandoned (0x60 = 0x01, as iPadOS does for requests nobody answers). */
static int idbus_wait(struct chip *c, int timeout_ms, unsigned step_ms)
{
	long long end = now_ms() + timeout_ms;
	int v;

	do {
		sleep_ms(step_ms);
		if ((v = reg_get(c, 0x61)) < 0)
			return v;
		if (!(v & 0x80))
			return 0;
	} while (now_ms() < end);
	reg_set(c, 0x60, 0x01);
	sleep_ms(2);
	return -ETIMEDOUT;
}

static int idbus_cmd(struct chip *c, const uint8_t *tx, size_t tx_len, uint8_t *rx, size_t rx_len)
{
	int err = idbus_start(c, tx, tx_len, rx_len);

	if (!err)
		err = idbus_wait(c, 100, 2);
	return err ? err : reg_read(c, 0x20, rx, rx_len);
}

struct session {
	struct chip *c;
	int ep[6];                /* endpoint of each function, -1: none */
	uint8_t seq, rseq;        /* bulk frames sent; the next BC expected */
	uint16_t vid, pid;
	uint8_t desc[HID_MAX_DESCRIPTOR_SIZE];
	size_t desc_len;
	int power_id;
	uint8_t output[1 + BULK_TX_MAX];	/* the last output report, until the bus is free */
	size_t output_len;
	int uhid;
	struct iap2_rx rx;
	struct iap2_link link;
	bool ready;               /* PowerUpdate sent: the handshake is done */
	bool told_multiple;
};

/* Sends one frame to a function of the case and collects the whole reply
 * (BE and its BF parts). Returns the reply's kind (0xbe, 0xba) or an error;
 * the reply's opcode and data go to op, out and out_len. */
static int bulk_send(struct session *s, int func, uint8_t op, const uint8_t *data, size_t len,
		     uint8_t *reply_op, uint8_t *out, size_t out_max, size_t *out_len)
{
	uint8_t frame[6 + BULK_TX_MAX], win[WINDOW];
	struct bulk_reply r;
	int err;

	if (s->ep[func] < 0)
		return -ENODEV;
	if (len > BULK_TX_MAX)
		return -EMSGSIZE;
	s->seq++;
	err = idbus_start(s->c, frame, bulk_frame(s->seq, false, BULK_RX, op, (uint8_t)s->ep[func], data, len, frame),
			  WINDOW);
	if (!err)
		err = idbus_wait(s->c, 1500, 5);
	if (!err)
		err = reg_read(s->c, 0x20, win, sizeof(win));
	if (err)
		return err;
	if (!bulk_parse(win, sizeof(win), &r) || r.kind == 0xbc)
		return -EPROTO;
	*reply_op = r.op;
	*out_len = 0;
	for (int parts = 0;; parts++) {
		if (r.len > BULK_RX || *out_len + r.len > out_max)
			return -EMSGSIZE;
		memcpy(out + *out_len, r.data, r.len);
		*out_len += r.len;
		if (r.kind != 0xbe || !r.more || parts == 20)
			break;
		uint8_t bf[3] = {0xbf, ++s->seq, BULK_RX};

		err = idbus_start(s->c, bf, sizeof(bf), WINDOW);
		if (!err)
			err = idbus_wait(s->c, 1000, 3);
		if (!err)
			err = reg_read(s->c, 0x20, win, sizeof(win));
		if (err)
			return err;
		if (!bulk_parse(win, sizeof(win), &r))
			return -EPROTO;
	}
	return r.kind;
}

/* An access to the MFi coprocessor through the I2C tunnel, as
 * AppleAuthCPI2C does: write the register (and data), wait 10 ms, read.
 * The coprocessor sleeps between accesses and NAKs (status 01) until it is
 * awake, so each step is tried up to 20 times. A reply can also be lost:
 * while the coprocessor signs, Bellatrix reports a new digital ID (EVENT
 * 0x08) and its Get-ID reply overwrites the start of the RX window. That
 * step is tried again too. */
static int auth_access(struct session *s, uint8_t reg, const uint8_t *wdata, size_t wlen, uint8_t *out, size_t rlen)
{
	uint8_t req[64], reply[160], op;
	size_t n;

	if (wlen + 3 > sizeof(req) || rlen + 1 > sizeof(reply))
		return -EMSGSIZE;
	for (int tries = 0; tries < 20; tries++) {
		int kind;

		req[0] = AUTH_ADDR;
		req[1] = 0;
		req[2] = reg;
		memcpy(req + 3, wdata, wlen);
		kind = bulk_send(s, FUNC_I2C, 0x71, req, wlen + 3, &op, reply, sizeof(reply), &n);
		if (kind < 0 && kind != -EPROTO)
			return kind;
		if (kind < 0 || op != 0x70 || n < 1 || !(reply[0] & 0x04)) {
			sleep_ms(10);
			continue;
		}
		if (!rlen)
			return 0;
		sleep_ms(10);
		req[1] = (uint8_t)rlen;
		kind = bulk_send(s, FUNC_I2C, 0x71, req, 2, &op, reply, sizeof(reply), &n);
		if (kind < 0 && kind != -EPROTO)
			return kind;
		if (kind > 0 && op == 0x70 && n == rlen + 1 && (reply[0] & 0x04)) {
			memcpy(out, reply + 1, rlen);
			return 0;
		}
		sleep_ms(10);
	}
	return -EIO;
}

/* The MFi authentication the case watches for: certificate, challenge,
 * signature. Nothing is checked; the case starts iAP2 once it has seen it. */
static int authenticate(struct session *s)
{
	uint8_t b[128], challenge[20], start = 0x01, len[2] = {0x00, sizeof(challenge)};
	size_t cert, got = 0;
	int err;

	if ((err = auth_access(s, 0x00, NULL, 0, b, 8)) || (err = auth_access(s, 0x30, NULL, 0, b, 2)))
		return err;
	cert = (size_t)b[0] << 8 | b[1];
	for (uint8_t reg = 0x31; got < cert && reg <= 0x3a; reg++) {
		size_t part = cert - got < 128 ? cert - got : 128;

		if ((err = auth_access(s, reg, NULL, 0, b, part)))
			return err;
		got += part;
	}
	if (getrandom(challenge, sizeof(challenge), 0) != (ssize_t)sizeof(challenge))
		return -errno;
	if ((err = auth_access(s, 0x20, len, 2, NULL, 0)) ||
	    (err = auth_access(s, 0x21, challenge, sizeof(challenge), NULL, 0)) ||
	    (err = auth_access(s, 0x10, &start, 1, NULL, 0)))
		return err;
	for (int i = 0; i < 50; i++) {
		if ((err = auth_access(s, 0x10, NULL, 0, b, 1)))
			return err;
		if (b[0] >> 4)
			break;
		sleep_ms(50);
	}
	if ((err = auth_access(s, 0x11, NULL, 0, b, 2)))
		return err;
	size_t sig = (size_t)b[0] << 8 | b[1];

	return sig <= sizeof(b) ? auth_access(s, 0x12, NULL, 0, b, sig) : -EMSGSIZE;
}

static int uhid_write(int fd, const struct uhid_event *ev)
{
	ssize_t n = write(fd, ev, sizeof(*ev));

	return n == (ssize_t)sizeof(*ev) ? 0 : n < 0 ? -errno : -EIO;
}

static int uhid_open_device(const char *name, uint16_t vid, uint16_t pid, const uint8_t *desc, size_t len)
{
	struct uhid_event ev;
	int fd = open("/dev/uhid", O_RDWR | O_CLOEXEC | O_NONBLOCK), err;

	if (fd < 0)
		return -errno;
	memset(&ev, 0, sizeof(ev));
	ev.type = UHID_CREATE2;
	snprintf((char *)ev.u.create2.name, sizeof(ev.u.create2.name), "%s", name);
	snprintf((char *)ev.u.create2.phys, sizeof(ev.u.create2.phys), "smart-connector");
	ev.u.create2.rd_size = (uint16_t)len;
	ev.u.create2.bus = BUS_I2C;
	ev.u.create2.vendor = vid;
	ev.u.create2.product = pid;
	memcpy(ev.u.create2.rd_data, desc, len);
	err = uhid_write(fd, &ev);
	if (err) {
		close(fd);
		return err;
	}
	return fd;
}

static void uhid_send_input(int fd, const uint8_t *r, size_t n)
{
	struct uhid_event ev;

	memset(&ev, 0, sizeof(ev));
	ev.type = UHID_INPUT2;
	ev.u.input2.size = (uint16_t)n;
	memcpy(ev.u.input2.data, r, n);
	uhid_write(fd, &ev);
}

static void uhid_close_device(int fd)
{
	struct uhid_event ev;

	if (fd < 0)
		return;
	memset(&ev, 0, sizeof(ev));
	ev.type = UHID_DESTROY;
	uhid_write(fd, &ev);
	close(fd);
}

/* What the kernel asks of the keyboard: output reports go to the case as
 * SetReport; GetReport and SetReport requests are refused (the case does
 * not answer GetReport). */
/* Answers the kernel's requests on /dev/uhid at once, without the bus: it
 * waits up to 5 s for GET_REPORT and SET_REPORT, which the case does not
 * serve here. An output report (keyboard LEDs) is kept, the last one only,
 * until uhid_send_output can use the bus. */
static void uhid_requests(struct session *s)
{
	struct uhid_event ev, reply;

	while (s->uhid >= 0 && read(s->uhid, &ev, sizeof(ev)) > 0) {
		memset(&reply, 0, sizeof(reply));
		if (ev.type == UHID_OUTPUT && ev.u.output.size > 0 && ev.u.output.size < sizeof(s->output)) {
			s->output[0] = ev.u.output.rtype == UHID_FEATURE_REPORT ? 3 : 2;
			memcpy(s->output + 1, ev.u.output.data, ev.u.output.size);
			s->output_len = ev.u.output.size + 1u;
		} else if (ev.type == UHID_GET_REPORT) {
			reply.type = UHID_GET_REPORT_REPLY;
			reply.u.get_report_reply.id = ev.u.get_report.id;
			reply.u.get_report_reply.err = EIO;
			uhid_write(s->uhid, &reply);
		} else if (ev.type == UHID_SET_REPORT) {
			reply.type = UHID_SET_REPORT_REPLY;
			reply.u.set_report_reply.id = ev.u.set_report.id;
			reply.u.set_report_reply.err = EIO;
			uhid_write(s->uhid, &reply);
		}
	}
}

/* Sends the kept output report as SetReport (op 0x10); only while no read is
 * pending, since a frame takes the whole TX window. */
static void uhid_send_output(struct session *s)
{
	uint8_t op, out[8];
	size_t n;

	if (!s->output_len)
		return;
	bulk_send(s, FUNC_HID, 0x10, s->output, s->output_len, &op, out, sizeof(out), &n);
	s->output_len = 0;
}

/* The link's packets go to the case's iAP function, at most 50 bytes per
 * frame, as the prototype sent them. */
static int session_send_iap2(void *ctx, const uint8_t *p, size_t n)
{
	struct session *s = ctx;

	for (size_t at = 0; at < n; at += 50) {
		uint8_t op, out[16];
		size_t got;
		int kind = bulk_send(s, FUNC_IAP, 0x01, p + at, n - at < 50 ? n - at : 50, &op, out, sizeof(out), &got);

		if (kind < 0)
			return kind;
		if (kind != 0xbe)
			return -ECONNABORTED;
	}
	return 0;
}

static int session_identified(void *ctx, const char *name, const char *description)
{
	struct session *s = ctx;

	fprintf(stderr, "orchard-smart-connector: %s\n", description);
	if (s->uhid >= 0)
		return 0;
	s->uhid = uhid_open_device(name, s->vid, s->pid, s->desc, s->desc_len);
	return s->uhid < 0 ? s->uhid : 0;
}

static void session_ready(void *ctx)
{
	struct session *s = ctx;

	if (!s->ready)
		fprintf(stderr, "orchard-smart-connector: keyboard ready\n");
	s->ready = true;
}

static const struct iap2_link_ops session_link = {session_send_iap2, session_identified, session_ready};

/* Brings the case's session up to where it waits for iAP2 (Design step 4,
 * docs/bring-up/smart-connector.md): ID, power, the endpoint of each
 * function, HID start, External Accessory start, MFi authentication. */
static int session_start(struct session *s, struct chip *c)
{
	uint8_t r[8], out[600], op;
	size_t n;
	int err, kind;

	memset(s, 0, sizeof(*s));
	s->c = c;
	s->rseq = 1;
	s->uhid = -1;
	for (int i = 0; i < 6; i++)
		s->ep[i] = -1;
	iap2_link_init(&s->link, &session_link, s);
	if ((err = idbus_cmd(c, (const uint8_t[]){0x74, 0, 0}, 3, r, 7)))
		return err;
	if (r[0] != 0x75)
		return -ENODEV;
	if ((err = idbus_cmd(c, (const uint8_t[]){0x72}, 1, r, 5)) ||
	    (err = idbus_cmd(c, (const uint8_t[]){0x70, 0x80, 0x00}, 3, r, 1)) ||
	    (err = idbus_cmd(c, (const uint8_t[]){0x72}, 1, r, 5)) ||
	    (err = idbus_cmd(c, (const uint8_t[]){0xb0}, 1, r, 3)))
		return err;
	if (r[0] != 0xb1)
		return -EPROTO;
	for (uint8_t ep = 0, count = r[2]; ep < count && ep < 16; ep++) {
		if ((err = idbus_cmd(c, (const uint8_t[]){0xb2, ep}, 2, r, 4)))
			return err;
		if (r[0] == 0xb3 && r[1] == ep && r[2] == 0 && r[3] < 6)
			s->ep[r[3]] = ep;
	}
	if (s->ep[FUNC_HID] < 0 || s->ep[FUNC_I2C] < 0 || s->ep[FUNC_IAP] < 0)
		return -ENODEV;
	kind = bulk_send(s, FUNC_HID, 0x0c, NULL, 0, &op, out, sizeof(out), &n);
	if (kind < 0)
		return kind;
	if (kind != 0xbe || op != 0x0d || n < 6 || n - 5 > sizeof(s->desc))
		return -EPROTO;
	s->vid = (uint16_t)(out[0] << 8 | out[1]);
	s->pid = (uint16_t)(out[2] << 8 | out[3]);
	s->desc_len = n - 5;
	memcpy(s->desc, out + 5, s->desc_len);
	s->power_id = power_report_id(s->desc, s->desc_len);
	if ((err = reg_set(c, 0x02, 0x01)))
		return err;
	if (s->ep[FUNC_EA] >= 0) {
		if ((kind = bulk_send(s, FUNC_EA, 0x0d, NULL, 0, &op, out, sizeof(out), &n)) < 0 ||
		    (kind = bulk_send(s, FUNC_EA, 0x3f, NULL, 0, &op, out, sizeof(out), &n)) < 0)
			return kind;
	}
	return authenticate(s);
}

static const uint8_t IAP2_DETECT[] = {0xff, 0x55, 0x02, 0x00, 0xee, 0x10};

/* One BC from the case. */
static int session_data(struct session *s, const struct bulk_reply *r)
{
	if (r->ep == s->ep[FUNC_HID] && r->op == 0x11) {
		if (s->uhid >= 0 && report_forwarded(r->data, r->len, s->power_id))
			uhid_send_input(s->uhid, r->data, r->len);
	} else if (r->ep == s->ep[FUNC_HID] && r->op == 0x22) {
		if (!s->told_multiple)
			fprintf(stderr, "orchard-smart-connector: dropped a multiple-report read (0x22)\n");
		s->told_multiple = true;
	} else if (r->ep == s->ep[FUNC_IAP] && r->op == 0x02) {
		if (r->len == sizeof(IAP2_DETECT) && memcmp(r->data, IAP2_DETECT, r->len) == 0)
			return session_send_iap2(s, IAP2_DETECT, sizeof(IAP2_DETECT));
		iap2_feed(&s->rx, r->data, r->len, iap2_link_feed, &s->link);
		return s->link.err;
	}
	return 0;
}

/* Reads the case until something ends the session; returns why. A BB stays
 * open until the case has something to say; the engine is polled every
 * 5 ms for half a second after data, else every 20 ms, and STATUS once a
 * second. */
static const char *session_run(struct session *s, long long started)
{
	static char why[96];
	long long last_data = 0, last_status = now_ms();
	struct ba_watch ba = {0, 0};
	int gone = 0, odd = 0, err;

	while (!stopping) {
		uint8_t bb[3] = {0xbb, s->rseq, BULK_RX}, win[WINDOW];
		struct bulk_reply r;
		int v = 0x80;

		uhid_requests(s);
		uhid_send_output(s);
		if ((err = idbus_start(s->c, bb, sizeof(bb), WINDOW)))
			goto i2c_error;
		for (;;) {
			long long now = now_ms();

			if (stopping)
				return "stopped";
			uhid_requests(s);
			sleep_ms(now - last_data < 500 ? 5 : 20);
			if ((v = reg_get(s->c, 0x61)) < 0) {
				err = v;
				goto i2c_error;
			}
			if (!(v & 0x80))
				break;
			if (now - last_status >= 1000) {
				last_status = now;
				if ((v = reg_get(s->c, 0x0c)) < 0) {
					err = v;
					goto i2c_error;
				}
				gone = v == 0x80 ? 0 : gone + 1;
				if (gone >= 3)
					return "case removed";
			}
			if (!s->ready && now - started > 30000)
				return "no handshake within 30 s";
		}
		if ((err = reg_read(s->c, 0x20, win, sizeof(win))))
			goto i2c_error;
		if (!bulk_parse(win, sizeof(win), &r) || r.len > BULK_RX) {
			if (++odd >= 50)
				return "unreadable replies";
			continue;
		}
		odd = 0;
		if (r.kind == 0xba) {
			if (s->ready && ba_restarted(&ba, now_ms()))
				return "case restarted";
			if (!s->ready && now_ms() - started > 30000)
				return "no handshake within 30 s";
			sleep_ms(20);
			continue;
		}
		if (r.kind != 0xbc)
			continue;
		ba.n = 0;
		s->rseq++;
		last_data = now_ms();
		if ((err = session_data(s, &r))) {
			snprintf(why, sizeof(why), "%s", err == -ECONNRESET ? "iAP2 link reset by the case" : strerror(-err));
			return why;
		}
	}
	return "stopped";

i2c_error:
	snprintf(why, sizeof(why), "I2C: %s", strerror(-err));
	return why;
}

static void chip_close(struct chip *c)
{
	if (c->i2c_fd >= 0)
		close(c->i2c_fd);
	if (c->reset_fd >= 0)
		close(c->reset_fd);
}

/* Pauses with the controller open, and ends the pause early when the case is
 * taken off: the next try then waits for it instead of the pause. */
static bool pause_or_removed(struct chip *c, long long ms)
{
	long long until = now_ms() + ms;

	while (!stopping && now_ms() < until) {
		int v;

		pause_ms(until - now_ms() < 1000 ? until - now_ms() : 1000);
		v = reg_get(c, 0x0c);
		if (v >= 0 && v != 0x80)
			return true;
	}
	return false;
}

/* /dev/uhid, which every session needs, checked before the case is touched. */
static bool uhid_there(void)
{
	int fd = open("/dev/uhid", O_RDWR | O_CLOEXEC);

	if (fd < 0) {
		fprintf(stderr, "orchard-smart-connector: /dev/uhid: %s%s\n", strerror(errno),
			errno == ENOENT ? " (is uhid loaded?)" : "");
		return false;
	}
	close(fd);
	return true;
}

/* Waits for a case, brings its keyboard up and reads it, again and again. */
static int serve(const struct chip_paths *p)
{
	struct sigaction sa = {.sa_handler = on_signal};
	struct session s;
	int pause_s = 0;
	bool told_waiting = false;

	sigaction(SIGTERM, &sa, NULL);
	sigaction(SIGINT, &sa, NULL);
	signal(SIGPIPE, SIG_IGN);
	while (!stopping) {
		struct chip c;
		const char *why;
		long long started;
		int err;

		if (!uhid_there()) {
			pause_s = backoff_next(pause_s);
			pause_ms(pause_s * 1000LL);
			continue;
		}
		if ((err = chip_open(p, &c))) {
			pause_s = backoff_next(pause_s);
			pause_ms(pause_s * 1000LL);
			continue;
		}
		if ((err = chip_reset(&c))) {
			fprintf(stderr, "orchard-smart-connector: controller: %s\n", strerror(-err));
			chip_close(&c);
			pause_s = backoff_next(pause_s);
			pause_ms(pause_s * 1000LL);
			continue;
		}
		for (int i = 0; i < 100 && reg_get(&c, 0x0c) != 0x80; i++)
			sleep_ms(10);
		if (reg_get(&c, 0x0c) != 0x80) {
			if (!told_waiting)
				fprintf(stderr, "orchard-smart-connector: waiting for a case\n");
			told_waiting = true;
			while (!stopping && reg_get(&c, 0x0c) != 0x80)
				pause_ms(1000);
			chip_close(&c);
			continue;
		}
		told_waiting = false;
		started = now_ms();
		err = session_start(&s, &c);
		why = err ? strerror(-err) : session_run(&s, started);
		uhid_close_device(s.uhid);
		if (stopping) {
			chip_close(&c);
			break;
		}
		fprintf(stderr, "orchard-smart-connector: session ended: %s\n", why);
		pause_s = pause_after(pause_s, strcmp(why, "case removed") == 0, now_ms() - started);
		if (pause_s && pause_or_removed(&c, pause_s * 1000LL))
			pause_s = 0;
		chip_close(&c);
	}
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

static int test_send(void *ctx, const uint8_t *p, size_t n)
{
	(void)ctx;
	printf("send %02x %02x %02x %02x", p[4], p[5], p[6], p[7]);
	for (size_t i = 9; i + 1 < n; i++)
		printf(" %02x", p[i]);
	printf("\n");
	return 0;
}

static int test_identified(void *ctx, const char *name, const char *description)
{
	(void)ctx;
	(void)name;
	printf("ident %s\n", description);
	return 0;
}

static void test_ready(void *ctx)
{
	(void)ctx;
	printf("ready\n");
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
		} else if (strcmp(cmd, "powerid") == 0) {
			n = parse_hex(rest, in, sizeof(in));
			printf("%d\n", power_report_id(in, n));
		} else if (strcmp(cmd, "forward") == 0) {
			int id = atoi(strsep(&rest, " \n"));

			n = rest ? parse_hex(rest, in, sizeof(in)) : 0;
			printf("%s\n", report_forwarded(in, n, id) ? "yes" : "no");
		} else if (strcmp(cmd, "pause") == 0) {
			int removed = atoi(strsep(&rest, " \n")), pause_s = rest ? atoi(strsep(&rest, " \n")) : 0;

			printf("%d\n", pause_after(pause_s, removed, rest ? atoll(rest) : 0));
		} else if (strcmp(cmd, "restart") == 0) {
			struct ba_watch w = {0, 0};
			char *tok;
			bool first = true;

			while ((tok = strsep(&rest, " \n")))
				if (*tok) {
					printf(first ? "%s" : " %s", ba_restarted(&w, atoll(tok)) ? "yes" : "no");
					first = false;
				}
			printf("\n");
		} else if (strcmp(cmd, "feed") == 0) {
			struct iap2_rx rx = {.n = 0};
			char *chunk;

			while ((chunk = strsep(&rest, "|"))) {
				n = parse_hex(chunk, in, sizeof(in));
				iap2_feed(&rx, in, n, test_packet, NULL);
			}
		} else if (strcmp(cmd, "backoff") == 0) {
			char *tok;
			bool first = true;

			while ((tok = strsep(&rest, " \n")))
				if (*tok) {
					printf(first ? "%d" : " %d", backoff_next(atoi(tok)));
					first = false;
				}
			printf("\n");
		} else if (strcmp(cmd, "link") == 0) {
			static const struct iap2_link_ops ops = {test_send, test_identified, test_ready};
			struct iap2_rx rx = {.n = 0};
			struct iap2_link link;
			char *chunk;

			iap2_link_init(&link, &ops, NULL);
			while (!link.err && (chunk = strsep(&rest, "|"))) {
				n = parse_hex(chunk, in, sizeof(in));
				iap2_feed(&rx, in, n, iap2_link_feed, &link);
			}
			if (link.err == -ECONNRESET)
				printf("reset\n");
			else if (link.err)
				printf("error %d\n", link.err);
		} else if (strcmp(cmd, "dtnode") == 0) {
			rest[strcspn(rest, "\n")] = 0;
			printf("%s\n", in_device_tree(rest, 8) ? "yes" : "no");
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
		if (!in_device_tree("/sys/firmware/devicetree/base", 8)) {
			fprintf(stderr, "orchard-smart-connector: no %s in the device tree\n", COMPATIBLE);
			return 0;
		}
		/* The node is there, its I2C client not yet (the bus driver binds
		 * later): wait for it, and fail so the service is started again. */
		for (int i = 0; i < 30 && !find_chip("", &p); i++)
			sleep_ms(1000);
		if (!find_chip("", &p)) {
			fprintf(stderr, "orchard-smart-connector: %s is in the device tree, but no I2C client for it\n",
				COMPATIBLE);
			return 1;
		}
	}
	fprintf(stderr, "orchard-smart-connector: ");
	print_paths(stderr, &p);
#ifdef __linux__
	return probe ? probe_only(&p) : serve(&p);
#else
	(void)probe;
	fprintf(stderr, "orchard-smart-connector: Linux only\n");
	return 2;
#endif
}
