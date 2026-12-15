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

#include <errno.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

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
		} else {
			fprintf(stderr, "unknown test command: %s\n", cmd);
			return 1;
		}
	}
	return 0;
}

int main(int argc, char **argv)
{
	if (argc == 2 && strcmp(argv[1], "--test") == 0)
		return run_test();
	fprintf(stderr, "usage: orchard-smart-connector [--test]\n");
	return 2;
}
