/* The install receiver: the device side of docs/install-protocol.md (protocol 1: GPT disks, and
 * the LwVM disks of the 32-bit boards).
 *
 *   orchard-install-usb              in the install boot (boot/initramfs/install/run), on the
 *                                    FunctionFS instance mounted at /dev/usb-ffs/install
 *   orchard-install-usb --test DIR   tests only: a Unix socket DIR/socket, one connection per USB
 *                                    session; disk, files and programs under DIR (see `configure`)
 *
 * The host stages files (Put), sends the plan (Plan), which this checks against the live GPT and
 * writes, then streams the root image (Stream) through orchard-write. Once the image verifies, a
 * worker finishes by itself: filesystem identity and size, the finishing program inside the new root
 * (install_device.py finish, as the SSH install runs it), unmount, and /run/orchard/done, after which
 * the boot hook continues into the installed system. No command from the host runs here, and the
 * contents of secrets.json are never read by this program: the finishing program reads and deletes it.
 * Static, no libraries but libc; the SHA-256 and the JSON reader are the small ones below.
 */
#define _GNU_SOURCE
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <limits.h>
#include <poll.h>
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#ifndef BLKFLSBUF
#define BLKFLSBUF _IO(0x12, 97)     /* linux/fs.h: drop a block device's cached data */
#endif
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <sysexits.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <endian.h>
#include <sys/mount.h>
#include <linux/usb/functionfs.h>
#endif

#define PROTOCOL 1
#define MAX_PAYLOAD (1u << 20)
#define MAX_NAME 100
#define MAX_STAGED 32
#define MAX_READ (256u << 10)   /* a Read's bytes: their hex text fills half a message */
#define REPORT_EVERY (64ull << 20)
#define XBOOTLDR "bc13c2ff-59e6-4262-a352-b275fd6f7172"
#define ROOT_ARM64 "b921b045-1df0-41c3-af44-4c6f280d3fae"
#define LINUX_DATA "0fc63daf-8483-4772-8e79-3d69d8477de4"
#define FFS_DIR "/dev/usb-ffs/install"

/* The 32-bit Apple SoCs (A4 to A6) all start Linux through the 32-bit m1n1 route, which publishes
 * no live ADT, and share the DWC2 USB controller, which loses framing with large FunctionFS
 * requests. Both workarounds below follow the architecture, so every 32-bit board gets them. */
#ifndef ARM32
#ifdef __arm__
#define ARM32 1
#else
#define ARM32 0
#endif
#endif

enum { INFO = 0x01, INSPECT = 0x02, PUT = 0x03, PLAN = 0x04, STREAM = 0x05, DATA = 0x06, READ = 0x07,
       PREWRITTEN = 0x08, OK = 0x81, ERROR = 0x82, EVENT = 0x83 };
enum phase { READY, PLANNED, STREAM_INCOMPLETE, FINISHING, DONE, FAILED };
static const char *phase_names[] = {"ready", "planned", "stream-incomplete", "finishing", "done", "failed"};

/* Where everything is: the install boot's paths, or a test directory's. */
static struct {
    int test;
    char dir[256], disk[256], run[256], tools[256], newroot[256], ecid[256], adt[256], compatible[256],
        boot_id[256];
    unsigned sector;     /* tests: the disk image's sector size */
    unsigned own_finish_limit;   /* seconds a root's own finishing program may take */
} cfg;

static void die(const char *what)
{
    fprintf(stderr, "orchard-install-usb: %s: %s\n", what, strerror(errno));
    exit(1);
}

static void *grow(void *p, size_t size)
{
    p = realloc(p, size ? size : 1);
    if (!p)
        die("out of memory");
    return p;
}

static void join(char *out, size_t size, const char *dir, const char *name)
{
    if ((size_t)snprintf(out, size, "%s/%s", dir, name) >= size) {
        errno = ENAMETOOLONG;
        die(name);
    }
}

static double monotonic_seconds(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

static double uptime(void)
{
    FILE *f = fopen("/proc/uptime", "r");
    double value = 0;
    if (f && fscanf(f, "%lf", &value) == 1) {
        fclose(f);
        return value;
    }
    if (f)
        fclose(f);
    return monotonic_seconds();
}

/* A point in /run/orchard/timeline, beside the boot hook's. */
static void mark(const char *what)
{
    char path[300];
    join(path, sizeof(path), cfg.run, "timeline");
    FILE *f = fopen(path, "a");
    if (f) {
        fprintf(f, "%.2f %s\n", uptime(), what);
        fclose(f);
    }
    fprintf(stderr, "orchard-install-usb: %s\n", what);
}

/* --- growable text ---------------------------------------------------------------------------- */

struct buf { char *data; size_t size, cap; };

static void add(struct buf *b, const void *p, size_t n)
{
    if (b->size + n + 1 > b->cap) {
        b->cap = (b->size + n + 1) * 2;
        b->data = grow(b->data, b->cap);
    }
    memcpy(b->data + b->size, p, n);
    b->size += n;
    b->data[b->size] = 0;
}

static void add_text(struct buf *b, const char *text)
{
    add(b, text, strlen(text));
}

static void addf(struct buf *b, const char *format, ...)
{
    char small[512];
    va_list args;
    va_start(args, format);
    int n = vsnprintf(small, sizeof(small), format, args);
    va_end(args);
    if (n < (int)sizeof(small)) {
        add(b, small, n);
        return;
    }
    char *large = grow(NULL, n + 1);
    va_start(args, format);
    vsnprintf(large, n + 1, format, args);
    va_end(args);
    add(b, large, n);
    free(large);
}

/* Length of the valid UTF-8 sequence at p, or 0. */
static int utf8_length(const unsigned char *p, size_t left)
{
    int n = p[0] < 0x80 ? 1 : (p[0] & 0xe0) == 0xc0 ? 2 : (p[0] & 0xf0) == 0xe0 ? 3 : (p[0] & 0xf8) == 0xf0 ? 4 : 0;
    if (!n || (size_t)n > left || (n == 2 && p[0] < 0xc2))
        return 0;
    for (int i = 1; i < n; i++)
        if ((p[i] & 0xc0) != 0x80)
            return 0;
    if ((n == 3 && p[0] == 0xe0 && p[1] < 0xa0) || (n == 3 && p[0] == 0xed && p[1] >= 0xa0) ||
        (n == 4 && p[0] == 0xf0 && p[1] < 0x90) || (n == 4 && (p[0] > 0xf4 || (p[0] == 0xf4 && p[1] >= 0x90))))
        return 0;
    return n;
}

/* A JSON string; bytes that are not UTF-8 become U+FFFD, as Python's errors='replace'. */
static void add_string(struct buf *b, const char *s)
{
    if (!s) {
        add_text(b, "null");
        return;
    }
    add_text(b, "\"");
    for (const unsigned char *p = (const unsigned char *)s; *p;) {
        int n = utf8_length(p, strlen((const char *)p));
        if (!n) {
            add_text(b, "\xef\xbf\xbd");
            p++;
        } else if (*p == '"' || *p == '\\') {
            addf(b, "\\%c", *p++);
        } else if (*p < 0x20) {
            addf(b, "\\u%04x", *p++);
        } else {
            add(b, p, n);
            p += n;
        }
    }
    add_text(b, "\"");
}

/* --- SHA-256 (FIPS 180-4) and CRC-32 ----------------------------------------------------------- */

static const uint32_t K[64] = {
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,
    0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,
    0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,
    0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,
    0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,
    0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};
#define ROR(x, n) (((x) >> (n)) | ((x) << (32 - (n))))

struct sha { uint32_t state[8]; unsigned char partial[64]; size_t partial_size; uint64_t total; };

static void sha_init(struct sha *s)
{
    static const uint32_t start[8] = {0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
    memcpy(s->state, start, sizeof(start));
    s->partial_size = 0;
    s->total = 0;
}

static void sha_block(struct sha *s, const unsigned char *p)
{
    uint32_t w[64], v[8];
    for (int i = 0; i < 16; i++)
        w[i] = (uint32_t)p[i * 4] << 24 | p[i * 4 + 1] << 16 | p[i * 4 + 2] << 8 | p[i * 4 + 3];
    for (int i = 16; i < 64; i++)
        w[i] = w[i - 16] + (ROR(w[i - 15], 7) ^ ROR(w[i - 15], 18) ^ w[i - 15] >> 3) + w[i - 7] +
               (ROR(w[i - 2], 17) ^ ROR(w[i - 2], 19) ^ w[i - 2] >> 10);
    memcpy(v, s->state, sizeof(v));
    for (int i = 0; i < 64; i++) {
        uint32_t t1 = v[7] + (ROR(v[4], 6) ^ ROR(v[4], 11) ^ ROR(v[4], 25)) + ((v[4] & v[5]) ^ (~v[4] & v[6])) + K[i] + w[i];
        uint32_t t2 = (ROR(v[0], 2) ^ ROR(v[0], 13) ^ ROR(v[0], 22)) + ((v[0] & v[1]) ^ (v[0] & v[2]) ^ (v[1] & v[2]));
        v[7] = v[6]; v[6] = v[5]; v[5] = v[4]; v[4] = v[3] + t1;
        v[3] = v[2]; v[2] = v[1]; v[1] = v[0]; v[0] = t1 + t2;
    }
    for (int i = 0; i < 8; i++)
        s->state[i] += v[i];
}

static void sha_update(struct sha *s, const void *data, size_t n)
{
    const unsigned char *p = data;
    s->total += n;
    while (n) {
        if (!s->partial_size && n >= 64) {
            sha_block(s, p);
            p += 64; n -= 64;
            continue;
        }
        size_t take = 64 - s->partial_size < n ? 64 - s->partial_size : n;
        memcpy(s->partial + s->partial_size, p, take);
        s->partial_size += take; p += take; n -= take;
        if (s->partial_size == 64) {
            sha_block(s, s->partial);
            s->partial_size = 0;
        }
    }
}

static void sha_hex(struct sha *s, char hex[65])
{
    uint64_t bits = s->total * 8;
    unsigned char pad[64] = {0x80}, length[8];
    sha_update(s, pad, (s->partial_size < 56 ? 56 : 120) - s->partial_size);
    for (int i = 0; i < 8; i++)
        length[i] = bits >> (56 - i * 8);
    sha_update(s, length, 8);
    for (int i = 0; i < 8; i++)
        sprintf(hex + i * 8, "%08x", s->state[i]);
}

static uint32_t crc32(const void *data, size_t n)
{
    static uint32_t table[256];
    if (!table[1])
        for (uint32_t i = 0; i < 256; i++) {
            uint32_t c = i;
            for (int k = 0; k < 8; k++)
                c = c & 1 ? 0xedb88320 ^ (c >> 1) : c >> 1;
            table[i] = c;
        }
    uint32_t c = 0xffffffff;
    for (const unsigned char *p = data; n--; p++)
        c = table[(c ^ *p) & 0xff] ^ (c >> 8);
    return c ^ 0xffffffff;
}

/* --- JSON, just enough to read requests, plans, maps and the finishing program's events -------- */

enum { J_NULL, J_BOOL, J_NUM, J_STR, J_ARR, J_OBJ };
struct json {
    int type, boolean, integral;
    long long integer;
    double number;
    char *string;
    size_t count;
    struct json *items;
    char **keys;
};
struct parser { const char *p, *end; int depth; };

static void skip_space(struct parser *ps)
{
    while (ps->p < ps->end && (*ps->p == ' ' || *ps->p == '\t' || *ps->p == '\n' || *ps->p == '\r'))
        ps->p++;
}

static int hex4(const char *p, unsigned *out)
{
    *out = 0;
    for (int i = 0; i < 4; i++) {
        int c = p[i], v = isdigit(c) ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : c >= 'A' && c <= 'F' ? c - 'A' + 10 : -1;
        if (v < 0)
            return -1;
        *out = *out << 4 | v;
    }
    return 0;
}

static void add_codepoint(struct buf *b, unsigned c)
{
    unsigned char u[4];
    int n = c < 0x80 ? 1 : c < 0x800 ? 2 : c < 0x10000 ? 3 : 4;
    if (n == 1)
        u[0] = c;
    else {
        for (int i = n - 1; i > 0; i--, c >>= 6)
            u[i] = 0x80 | (c & 0x3f);
        u[0] = (n == 2 ? 0xc0 : n == 3 ? 0xe0 : 0xf0) | c;
    }
    add(b, u, n);
}

static int parse_string(struct parser *ps, char **out)
{
    struct buf b = {0};
    add_text(&b, "");
    ps->p++;
    while (ps->p < ps->end && *ps->p != '"') {
        unsigned char c = *ps->p;
        if (c < 0x20)
            goto bad;
        if (c != '\\') {
            int n = utf8_length((const unsigned char *)ps->p, ps->end - ps->p);
            if (!n)
                goto bad;
            add(&b, ps->p, n);
            ps->p += n;
            continue;
        }
        if (++ps->p >= ps->end)
            goto bad;
        const char *simple = strchr("\"\\/bfnrt", *ps->p);
        if (simple && *ps->p) {
            add(&b, &"\"\\/\b\f\n\r\t"[simple - "\"\\/bfnrt"], 1);
            ps->p++;
            continue;
        }
        unsigned code, low;
        if (*ps->p != 'u' || ps->end - ps->p < 5 || hex4(ps->p + 1, &code))
            goto bad;
        ps->p += 5;
        if (code >= 0xd800 && code < 0xdc00) {
            if (ps->end - ps->p < 6 || ps->p[0] != '\\' || ps->p[1] != 'u' || hex4(ps->p + 2, &low) ||
                low < 0xdc00 || low >= 0xe000)
                goto bad;
            ps->p += 6;
            code = 0x10000 + ((code - 0xd800) << 10) + (low - 0xdc00);
        } else if ((code >= 0xdc00 && code < 0xe000) || code == 0) {
            goto bad;      /* lone low surrogates, and NUL, which C strings can't hold */
        }
        add_codepoint(&b, code);
    }
    if (ps->p >= ps->end)
        goto bad;
    ps->p++;
    *out = b.data;
    return 0;
bad:
    free(b.data);
    return -1;
}

static void json_free(struct json *j);

static int parse_value(struct parser *ps, struct json *out)
{
    memset(out, 0, sizeof(*out));
    skip_space(ps);
    if (ps->p >= ps->end || ++ps->depth > 32)
        return -1;
    int result = -1;
    const char *p = ps->p;
    size_t left = ps->end - p;
    if (*p == '{' || *p == '[') {
        int object = *p == '{';
        out->type = object ? J_OBJ : J_ARR;
        ps->p++;
        skip_space(ps);
        if (ps->p < ps->end && *ps->p == (object ? '}' : ']')) {
            ps->p++;
            result = 0;
            goto out;
        }
        for (;;) {
            char *key = NULL;
            if (object) {
                skip_space(ps);
                if (ps->p >= ps->end || *ps->p != '"' || parse_string(ps, &key))
                    goto out;
                skip_space(ps);
                if (ps->p >= ps->end || *ps->p != ':') {
                    free(key);
                    goto out;
                }
                ps->p++;
            }
            out->items = grow(out->items, (out->count + 1) * sizeof(*out->items));
            out->keys = grow(out->keys, (out->count + 1) * sizeof(*out->keys));
            out->keys[out->count] = key;
            if (parse_value(ps, &out->items[out->count])) {
                out->count++;
                goto out;
            }
            out->count++;
            skip_space(ps);
            if (ps->p < ps->end && *ps->p == ',') {
                ps->p++;
                continue;
            }
            if (ps->p < ps->end && *ps->p == (object ? '}' : ']')) {
                ps->p++;
                result = 0;
            }
            goto out;
        }
    } else if (*p == '"') {
        out->type = J_STR;
        result = parse_string(ps, &out->string);
    } else if (left >= 4 && !memcmp(p, "true", 4)) {
        out->type = J_BOOL; out->boolean = 1; ps->p += 4; result = 0;
    } else if (left >= 5 && !memcmp(p, "false", 5)) {
        out->type = J_BOOL; ps->p += 5; result = 0;
    } else if (left >= 4 && !memcmp(p, "null", 4)) {
        out->type = J_NULL; ps->p += 4; result = 0;
    } else if (*p == '-' || isdigit((unsigned char)*p)) {
        const char *q = p + (*p == '-');
        int digits = 0, integral = 1;
        if (q < ps->end && *q == '0')
            q++, digits = 1;
        else
            while (q < ps->end && isdigit((unsigned char)*q))
                q++, digits++;
        if (!digits)
            goto out;
        if (q < ps->end && *q == '.') {
            integral = 0;
            if (++q >= ps->end || !isdigit((unsigned char)*q))
                goto out;
            while (q < ps->end && isdigit((unsigned char)*q))
                q++;
        }
        if (q < ps->end && (*q == 'e' || *q == 'E')) {
            integral = 0;
            q++;
            if (q < ps->end && (*q == '+' || *q == '-'))
                q++;
            if (q >= ps->end || !isdigit((unsigned char)*q))
                goto out;
            while (q < ps->end && isdigit((unsigned char)*q))
                q++;
        }
        char text[64];
        if (q - p >= (long)sizeof(text))
            goto out;
        memcpy(text, p, q - p);
        text[q - p] = 0;
        out->type = J_NUM;
        out->number = strtod(text, NULL);
        out->integral = integral && digits <= 18;
        out->integer = out->integral ? strtoll(text, NULL, 10) : 0;
        ps->p = q;
        result = 0;
    }
out:
    ps->depth--;
    return result;
}

static void json_free(struct json *j)
{
    for (size_t i = 0; i < j->count; i++) {
        json_free(&j->items[i]);
        free(j->keys[i]);
    }
    free(j->items);
    free(j->keys);
    free(j->string);
    memset(j, 0, sizeof(*j));
}

/* A whole document; 0 if it is one valid JSON value. */
static int json_parse(const char *text, size_t size, struct json *out)
{
    struct parser ps = {text, text + size, 0};
    if (parse_value(&ps, out)) {
        json_free(out);
        return -1;
    }
    skip_space(&ps);
    if (ps.p != ps.end) {
        json_free(out);
        return -1;
    }
    return 0;
}

static struct json *jget(struct json *o, const char *key)
{
    if (!o || o->type != J_OBJ)
        return NULL;
    for (size_t i = o->count; i-- > 0;)       /* the last of duplicate keys, as Python */
        if (!strcmp(o->keys[i], key))
            return &o->items[i];
    return NULL;
}

static const char *jstr(struct json *o, const char *key)
{
    struct json *v = jget(o, key);
    return v && v->type == J_STR ? v->string : NULL;
}

static int jint(struct json *o, const char *key, long long *out)
{
    struct json *v = jget(o, key);
    if (!v || v->type != J_NUM || !v->integral)
        return -1;
    *out = v->integer;
    return 0;
}

static struct json *jobj(struct json *o, const char *key)
{
    struct json *v = jget(o, key);
    return v && v->type == J_OBJ ? v : NULL;
}

/* --- outgoing messages: one writer thread, so no one waits on a host that isn't reading --------- */

struct message { struct message *next; int droppable; size_t size; unsigned char data[]; };
static pthread_mutex_t out_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t out_changed = PTHREAD_COND_INITIALIZER;
static struct message *queue_head, *queue_tail;
static int queued, out_fd = -1, writing;

/* One message as one write, so it is one USB transfer. A JSON payload is padded with a space when
 * the message would be a whole number of 64-byte packets: then every message ends in a short packet
 * and a host reading into a large buffer never waits for the next one. */
static void send_message(int type, const struct buf *payload, int droppable)
{
    size_t size = payload ? payload->size : 0, pad = (8 + size) % 64 == 0;
    struct message *m = grow(NULL, sizeof(*m) + 8 + size + pad);
    m->next = NULL;
    m->droppable = droppable;
    m->size = 8 + size + pad;
    m->data[0] = type;
    m->data[1] = m->data[2] = m->data[3] = 0;
    uint32_t length = size + pad;
    for (int i = 0; i < 4; i++)
        m->data[4 + i] = length >> (8 * i);
    if (size)
        memcpy(m->data + 8, payload->data, size);
    if (pad)
        m->data[8 + size] = ' ';
    pthread_mutex_lock(&out_lock);
    if (droppable && queued > 2) {
        free(m);
    } else {
        if (queue_tail)
            queue_tail->next = m;
        else
            queue_head = m;
        queue_tail = m;
        queued++;
        pthread_cond_broadcast(&out_changed);
    }
    pthread_mutex_unlock(&out_lock);
}

static void *writer_thread(void *unused)
{
    (void)unused;
    for (;;) {
        pthread_mutex_lock(&out_lock);
        while (!queue_head)
            pthread_cond_wait(&out_changed, &out_lock);
        struct message *m = queue_head;
        queue_head = m->next;
        if (!queue_head)
            queue_tail = NULL;
        queued--;
        int fd = out_fd;
        writing = 1;
        pthread_mutex_unlock(&out_lock);
        for (size_t done = 0; fd >= 0 && done < m->size;) {
            ssize_t n = write(fd, m->data + done, m->size - done);
            if (n < 0 && errno == EINTR)
                continue;
            if (n <= 0)
                break;           /* the host is gone; the message with it */
            done += n;
        }
        free(m);
        pthread_mutex_lock(&out_lock);
        writing = 0;
        pthread_cond_broadcast(&out_changed);
        pthread_mutex_unlock(&out_lock);
    }
    return NULL;
}

#define KEEP_FD (-2)
/* A new session: what was queued for the last one is dropped. WAIT: until nothing writes to the old fd. */
static void output_reset(int fd, int wait)
{
    pthread_mutex_lock(&out_lock);
    while (queue_head) {
        struct message *m = queue_head;
        queue_head = m->next;
        free(m);
    }
    queue_tail = NULL;
    queued = 0;
    while (wait && writing)
        pthread_cond_wait(&out_changed, &out_lock);
    if (fd != KEEP_FD)
        out_fd = fd;
    pthread_mutex_unlock(&out_lock);
}

static void output_drain(int milliseconds)
{
    for (int i = 0; i < milliseconds / 10; i++) {
        pthread_mutex_lock(&out_lock);
        int busy = queue_head || writing;
        pthread_mutex_unlock(&out_lock);
        if (!busy)
            return;
        usleep(10000);
    }
}

static void answer_ok(const char *json)
{
    struct buf b = {0};
    add(&b, json, strlen(json));
    send_message(OK, &b, 0);
    free(b.data);
}

static void answer_error(const char *code, const char *message)
{
    struct buf b = {0};
    add_text(&b, "{\"code\": ");
    add_string(&b, code);
    add_text(&b, ", \"message\": ");
    add_string(&b, message);
    add_text(&b, "}");
    send_message(ERROR, &b, 0);
    free(b.data);
    fprintf(stderr, "orchard-install-usb: refused: %s: %s\n", code, message);
}

/* --- state ---------------------------------------------------------------------------------- */

static pthread_mutex_t state_lock = PTHREAD_MUTEX_INITIALIZER;
static enum phase phase = READY;
static int streaming;
static uint64_t stream_written, stream_bytes;
static char *record;                       /* the completion record, JSON */
static char error_code[32], error_message[300];
static char staged[MAX_STAGED][MAX_NAME + 1];
static int staged_count;
static char device_ecid[20], board[128], boot_id[64];
static int identity_ok;
static char identity_problem[200];

/* The plan, as written to plan.json, and what Plan found out. */
static struct json plan;
static int have_plan;
static char root_node[300], boot_node[300];

static void emit_event(const struct buf *b, int droppable)
{
    send_message(EVENT, b, droppable);
}

/* Stop for good: the phase is failed with CODE, and the host hears it once. Caller holds no lock. */
static void fail(const char *code, const char *format, ...)
{
    va_list args;
    pthread_mutex_lock(&state_lock);
    phase = FAILED;
    streaming = 0;
    snprintf(error_code, sizeof(error_code), "%s", code);
    va_start(args, format);
    vsnprintf(error_message, sizeof(error_message), format, args);
    va_end(args);
    struct buf b = {0};
    add_text(&b, "{\"event\": \"failed\", \"code\": ");
    add_string(&b, error_code);
    add_text(&b, ", \"message\": ");
    add_string(&b, error_message);
    add_text(&b, "}");
    pthread_mutex_unlock(&state_lock);
    emit_event(&b, 0);
    free(b.data);
    fprintf(stderr, "orchard-install-usb: failed: %s: %s\n", code, error_message);
    mark("install failed");
}

static void set_phase(enum phase next)
{
    pthread_mutex_lock(&state_lock);
    phase = next;
    pthread_mutex_unlock(&state_lock);
}

static enum phase current_phase(void)
{
    pthread_mutex_lock(&state_lock);
    enum phase p = phase;
    pthread_mutex_unlock(&state_lock);
    return p;
}

static void cut_silent_stream(void);

static void *heartbeat_thread(void *unused)
{
    (void)unused;
    for (;;) {
        sleep(1);
        cut_silent_stream();
        struct buf b = {0}, s = {0};
        pthread_mutex_lock(&state_lock);
        addf(&b, "{\"event\": \"heartbeat\", \"phase\": \"%s\"}", phase_names[phase]);
        if (streaming)
            addf(&s, "{\"event\": \"stream\", \"written\": %" PRIu64 ", \"bytes\": %" PRIu64 "}", stream_written, stream_bytes);
        pthread_mutex_unlock(&state_lock);
        emit_event(&b, 1);
        if (s.size)
            emit_event(&s, 1);
        free(b.data);
        free(s.data);
    }
    return NULL;
}

/* --- files ---------------------------------------------------------------------------------- */

static int read_file(const char *path, struct buf *out, size_t limit)
{
    int fd = open(path, O_RDONLY | O_CLOEXEC);
    if (fd < 0)
        return -1;
    char chunk[65536];
    ssize_t n;
    while ((n = read(fd, chunk, sizeof(chunk))) > 0) {
        if (out->size + n > limit) {
            close(fd);
            errno = EFBIG;
            return -1;
        }
        add(out, chunk, n);
    }
    close(fd);
    if (!out->data)
        add_text(out, "");
    return n < 0 ? -1 : 0;
}

static int write_all(int fd, const void *data, size_t size)
{
    for (const char *p = data; size;) {
        ssize_t n = write(fd, p, size);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return -1;
        p += n;
        size -= n;
    }
    return 0;
}

/* A file in /run/orchard, root's alone, replaced whole. */
static int write_private(const char *name, const void *data, size_t size)
{
    char path[300], part[310];
    join(path, sizeof(path), cfg.run, name);
    snprintf(part, sizeof(part), "%s.part", path);
    int fd = open(part, O_WRONLY | O_CREAT | O_TRUNC | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0)
        return -1;
    fchmod(fd, 0600);
    int bad = write_all(fd, data, size) || fsync(fd);
    close(fd);
    if (bad || rename(part, path)) {
        unlink(part);
        return -1;
    }
    return 0;
}

static int copy_private(const char *from, const char *name)
{
    struct buf b = {0};
    int result = read_file(from, &b, 64u << 20) ? -1 : write_private(name, b.data, b.size);
    free(b.data);
    return result;
}

static int exists(const char *dir, const char *name)
{
    char path[300];
    struct stat st;
    join(path, sizeof(path), dir, name);
    return !stat(path, &st) && S_ISREG(st.st_mode);
}

/* A plain file name for /run/orchard: letters, digits, '.', '-', '_'; none of the receiver's own. */
static int plain_name(const char *name)
{
    static const char *reserved[] = {"done", "plan.json", "timeline", "os-release", "root.map", "write.log",
                                     "finish.log", "install.log", "install-usb.log", "install_device.py",
                                     "boot-entries", "unit-id", NULL};
    size_t n = strlen(name);
    if (!n || n > MAX_NAME || name[0] == '.')
        return 0;
    for (const char *p = name; *p; p++)
        if (!isalnum((unsigned char)*p) && *p != '.' && *p != '-' && *p != '_')
            return 0;
    if (n > 5 && !strcmp(name + n - 5, ".part"))
        return 0;
    for (int i = 0; reserved[i]; i++)
        if (!strcmp(name, reserved[i]))
            return 0;
    return 1;
}

/* The staged name a plan path means: "/run/orchard/NAME", or NULL. */
static const char *staged_name(const char *path)
{
    if (!path || strncmp(path, "/run/orchard/", 13) || !plain_name(path + 13))
        return NULL;
    return path + 13;
}

static int sha_text(const char *s)
{
    if (!s || strlen(s) != 64)
        return 0;
    for (; *s; s++)
        if (!isdigit((unsigned char)*s) && !(*s >= 'a' && *s <= 'f'))
            return 0;
    return 1;
}

/* --- this device ---------------------------------------------------------------------------- */

/* The ECID in an Apple device tree: /chosen's unique-chip-id. A 32-bit board's valid tree may omit
 * that property, so absence and an invalid or ambiguous tree are separate results. */
struct adt { const unsigned char *data; size_t size, position; int budget, chosen, found; uint64_t ecid; };

static uint32_t le32(const unsigned char *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }
static uint64_t le64(const unsigned char *p) { return le32(p) | (uint64_t)le32(p + 4) << 32; }

static int adt_node(struct adt *a, int depth, int parent_is_root, int *is_root)
{
    if (--a->budget < 0 || depth > 64 || a->position + 8 > a->size)
        return -1;
    uint32_t props = le32(a->data + a->position), children = le32(a->data + a->position + 4);
    a->position += 8;
    if (props > 4096 || children > 4096)
        return -1;
    char name[33] = "";
    int named = 0;
    const unsigned char *chip = NULL;
    uint32_t chip_size = 0;
    for (uint32_t i = 0; i < props; i++) {
        if (a->position + 36 > a->size)
            return -1;
        const unsigned char *label = a->data + a->position;
        uint32_t size = le32(label + 32) & 0xffffff;
        a->position += 36;
        if (a->position + ((size + 3) & ~3u) > a->size)
            return -1;
        if (!strncmp((const char *)label, "name", 32)) {
            if (named++)
                return -1;
            size_t n = size < 32 ? size : 32;
            memcpy(name, a->data + a->position, n);
            name[n] = 0;
        } else if (!strncmp((const char *)label, "unique-chip-id", 32)) {
            if (chip)
                return -1;
            chip = a->data + a->position;
            chip_size = size;
        }
        a->position += (size + 3) & ~3u;
    }
    if (!named || !name[0])
        return -1;
    int root = depth == 0 && !strcmp(name, "device-tree");
    if (parent_is_root && !strcmp(name, "chosen")) {
        a->chosen++;
        if (chip) {
            if (chip_size != 8)
                return -1;
            a->found++;
            a->ecid = le64(chip);
        }
    }
    for (uint32_t i = 0; i < children; i++)
        if (adt_node(a, depth + 1, root, NULL))
            return -1;
    if (is_root)
        *is_root = root;
    return 0;
}

/* m1n1 publishes the ADT MTD rounded up to a page (16 KiB on arm64, 4 KiB on the 32-bit
 * boards), so the tree ends inside the MTD's last page and what follows it is not tree. */
#define ADT_MTD_PAGE (16u << 10)

/* 1 with an ECID, 0 for a valid tree whose sole chosen node omits it, -1 otherwise. */
static int adt_ecid(const unsigned char *data, size_t size, uint64_t *ecid)
{
    struct adt a = {data, size, 0, 100000, 0, 0, 0};
    int root = 0;
    if (size < 8 || size > 16u << 20 || adt_node(&a, 0, 0, &root) || size - a.position >= ADT_MTD_PAGE ||
        !root || a.chosen != 1 ||
        a.found > 1 || (a.found && !a.ecid))
        return -1;
    *ecid = a.ecid;
    return a.found;
}

/* The live ADT m1n1 passes as an MTD named "adt", as the recovery's identity.py reads it. */
/* 1 for one live ADT, 0 when this kernel publishes none, -1 for an unreadable or ambiguous inventory. */
static int live_adt(char *path, size_t size, size_t *bytes)
{
    FILE *f = fopen("/proc/mtd", "r");
    char line[200];
    int found = 0;
    /* A kernel without MTD has no ADT partition to read: not an Apple device's (tank). */
    if (!f)
        return errno == ENOENT ? 0 : -1;
    while (fgets(line, sizeof(line), f)) {
        unsigned number, length, erase;
        char name[64];
        if (sscanf(line, "mtd%u: %x %x \"%63[^\"]\"", &number, &length, &erase, name) == 4 && !strcmp(name, "adt")) {
            if (length < 8 || length > (16u << 20)) {
                fclose(f);
                return -1;
            }
            snprintf(path, size, "/dev/mtd%u", number);
            *bytes = length;
            found++;
        }
    }
    int failed = ferror(f);
    fclose(f);
    return failed || found > 1 ? -1 : found;
}

static void first_line(const char *path, char *out, size_t size)
{
    struct buf b = {0};
    out[0] = 0;
    if (!read_file(path, &b, 65536)) {
        size_t n = strcspn(b.data, "\n");
        if (n >= size)
            n = size - 1;
        memcpy(out, b.data, n);
        out[n] = 0;
    }
    free(b.data);
}

/* The ECID is sealed into this one-boot add-on after the host selects the unit in DFU. */
static int add_on_ecid(uint64_t *value)
{
    int fd = open(cfg.ecid, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
    struct stat info;
    unsigned char raw[18];
    size_t used = 0;
    uid_t owner = cfg.test ? geteuid() : 0;

    if (fd < 0 || fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_uid != owner ||
        info.st_nlink != 1 || (info.st_mode & 0022)) {
        if (fd >= 0)
            close(fd);
        return -1;
    }
    while (used < sizeof(raw)) {
        ssize_t got = read(fd, raw + used, sizeof(raw) - used);
        if (got < 0 && errno == EINTR)
            continue;
        if (got < 0) {
            close(fd);
            return -1;
        }
        if (!got)
            break;
        used += got;
    }
    close(fd);
    if (used < 2 || used > 17 || raw[used - 1] != '\n')
        return -1;
    uint64_t parsed = 0;
    for (size_t i = 0; i + 1 < used; i++) {
        if (!isdigit(raw[i]) && !(raw[i] >= 'a' && raw[i] <= 'f'))
            return -1;
        unsigned digit = isdigit(raw[i]) ? raw[i] - '0' : raw[i] - 'a' + 10;
        if (parsed > (UINT64_MAX - digit) / 16)
            return -1;
        parsed = parsed * 16 + digit;
    }
    if (!parsed)
        return -1;
    *value = parsed;
    return 0;
}

/* Who this is (board, boot ID, ECID), and whether it is the device the add-on was made for. */
static void identify(void)
{
    char compatible[128];
    first_line(cfg.compatible, compatible, sizeof(compatible));    /* the first string ends at its NUL */
    snprintf(board, sizeof(board), "%s", strncmp(compatible, "apple,", 6) ? compatible : compatible + 6);
    /* An ADT comes from iBoot: a 32-bit board may lack its ECID, and another maker's board has none
     * at all. The unit is then the one the computer started this system on. */
    int without_adt = ARM32 || strncmp(compatible, "apple,", 6);
    first_line(cfg.boot_id, boot_id, sizeof(boot_id));
    char adt[64];
    uint64_t wanted = 0;
    int wanted_ok = !add_on_ecid(&wanted);
    struct buf blob = {0};
    size_t limit = 16u << 20;
    uint64_t ecid = 0;
    int source = cfg.test ? (access(cfg.adt, F_OK) ? 0 : 1) : live_adt(adt, sizeof(adt), &limit);
    int adt_identity = -1;
    if (source == 1) {
        const char *path = cfg.test ? cfg.adt : adt;
        if (read_file(path, &blob, limit))
            source = -1;
        else
            adt_identity = adt_ecid((const unsigned char *)blob.data, blob.size, &ecid);
    }
    free(blob.data);
    if (adt_identity == 1)
        snprintf(device_ecid, sizeof(device_ecid), "%" PRIx64, ecid);
    if (!wanted_ok)
        snprintf(identity_problem, sizeof(identity_problem), "The add-on ECID is missing or unprotected");
    else if (source < 0 || (source == 1 && adt_identity < 0))
        snprintf(identity_problem, sizeof(identity_problem), "This device's ADT is malformed or ambiguous");
    else if (adt_identity == 1 && ecid != wanted)
        snprintf(identity_problem, sizeof(identity_problem), "The add-on is for ECID %" PRIx64 ", this device is %" PRIx64,
                 wanted, ecid);
    else if ((source == 0 || adt_identity == 0) && !without_adt)
        snprintf(identity_problem, sizeof(identity_problem), "This device's ECID could not be read from its ADT");
    else {
        if (source == 0 || adt_identity == 0)
            snprintf(device_ecid, sizeof(device_ecid), "%" PRIx64, wanted);
        identity_ok = 1;
    }
}

/* --- the disk ------------------------------------------------------------------------------- */

/* A UFS chip's units show up as disks of their own, in any order (sda is not always the same one):
 * the main one holds more than half of the chip, whose size its host controller reports
 * (geometry_descriptor/raw_device_capacity, in 512-byte sectors as the disk's size). */
static int ufs_main_unit(const char *name)
{
    char link[300], path[PATH_MAX + 64], text[32], *host;
    snprintf(link, sizeof(link), "/sys/class/block/%.200s", name);
    char *real = realpath(link, NULL);
    int main_unit = 0;
    if (real && (host = strstr(real, "/host"))) {
        *host = 0;
        snprintf(path, sizeof(path), "%s/geometry_descriptor/raw_device_capacity", real);
        first_line(path, text, sizeof(text));
        uint64_t chip = strtoull(text, NULL, 0);
        snprintf(path, sizeof(path), "/sys/class/block/%.200s/size", name);
        first_line(path, text, sizeof(text));
        main_unit = chip && strtoull(text, NULL, 10) > chip / 2;
    }
    free(real);
    return main_unit;
}

/* nvme<N>n1 (A9 and later) or asp<N>n1 (A7-A8X): the first namespace, where iOS and Linux live.
 * applesftl<N> on the 32-bit boards: the flash behind its translation layer. mmcblk<N> on a phone
 * with soldered eMMC (Qualcomm, MediaTek): only one whose card says it is eMMC (`MMC`), never an SD
 * card, and never its boot0/boot1/rpmb areas, which are named apart. sd<X> on a phone with UFS:
 * its main unit (see ufs_main_unit), never a USB disk. */
static int internal_disk(const char *name)
{
    if (!strncmp(name, "sd", 2) && islower((unsigned char)name[2])) {
        const char *q = name + 2;
        while (islower((unsigned char)*q))
            q++;
        return !*q && ufs_main_unit(name);
    }
    int flash = !strncmp(name, "applesftl", 9), mmc = !strncmp(name, "mmcblk", 6);
    const char *p = flash ? name + 9 : mmc ? name + 6 : !strncmp(name, "nvme", 4) ? name + 4 :
                    !strncmp(name, "asp", 3) ? name + 3 : NULL;
    if (!p || !isdigit((unsigned char)*p))
        return 0;
    while (isdigit((unsigned char)*p))
        p++;
    if (mmc) {
        char path[300], kind[16];
        snprintf(path, sizeof(path), "/sys/class/block/%s/device/type", name);
        first_line(path, kind, sizeof(kind));
        return !*p && !strcmp(kind, "MMC");
    }
    return flash ? !*p : !strcmp(p, "n1");
}

static int find_disk(char *message, size_t size)
{
    if (cfg.disk[0])
        return 0;
    /* An install into a disk file on the computer (the add-on's install/disk): orchard-disk-usb
     * attaches it and writes its node to RUN/disk once the computer serves it. */
    char marker[300];
    join(marker, sizeof(marker), cfg.tools, "disk");
    if (!access(marker, F_OK)) {
        char record[300], node[256];
        join(record, sizeof(record), cfg.run, "disk");
        for (int tries = 0; tries < 1200; tries++) {
            first_line(record, node, sizeof(node));
            if (!strncmp(node, "/dev/", 5)) {
                snprintf(cfg.disk, sizeof(cfg.disk), "%s", node);
                return 0;
            }
            usleep(100000);
        }
        snprintf(message, size, "The disk file on the computer was not attached within 120 s");
        return -1;
    }
    for (int tries = 0; tries < 300; tries++) {
        DIR *d = opendir("/sys/class/block");
        struct dirent *e;
        char found[2][256];
        int count = 0;
        while (d && (e = readdir(d))) {
            char partition[400];
            snprintf(partition, sizeof(partition), "/sys/class/block/%s/partition", e->d_name);
            if (internal_disk(e->d_name) && access(partition, F_OK)) {
                if (count < 2)
                    snprintf(found[count], sizeof(found[count]), "%s", e->d_name);
                count++;
            }
        }
        if (d)
            closedir(d);
        if (count > 1) {
            snprintf(message, size, "More than one internal disk: %.60s, %.60s", found[0], found[1]);
            return -1;
        }
        if (count == 1) {
            snprintf(cfg.disk, sizeof(cfg.disk), "/dev/%.200s", found[0]);
            return 0;
        }
        usleep(100000);
    }
    snprintf(message, size, "Storage did not come up within 30 s");
    return -1;
}

static unsigned sector_size(void)
{
    if (cfg.test)
        return cfg.sector;
    char path[300], text[32];
    snprintf(path, sizeof(path), "/sys/class/block/%s/queue/logical_block_size", strrchr(cfg.disk, '/') + 1);
    first_line(path, text, sizeof(text));
    return (unsigned)strtoul(text, NULL, 10);
}

static uint64_t disk_bytes(int fd)
{
    struct stat st;
    if (fstat(fd, &st))
        return 0;
#ifdef BLKGETSIZE64
    uint64_t bytes;
    if (S_ISBLK(st.st_mode) && !ioctl(fd, BLKGETSIZE64, &bytes))
        return bytes;
#endif
    return st.st_size;
}

/* Partition NUMBER of the disk, or with VIEW of its LwVM view disk (applesftl<N>lwvm, the
 * kernel's disk of the scattered LwVM partitions, OrchardLinux/linux#333). */
static void node_path_of(int view, char *out, size_t size, int number)
{
    char disk[300];
    snprintf(disk, sizeof(disk), "%s%s", cfg.disk, view ? "lwvm" : "");
    size_t n = strlen(disk);
    snprintf(out, size, isdigit((unsigned char)disk[n - 1]) ? "%sp%d" : "%s%d", disk, number);
}

static void node_path(char *out, size_t size, int number)
{
    node_path_of(0, out, size, number);
}

static int read_exact_at(int fd, void *data, size_t size, uint64_t offset)
{
    for (char *p = data; size;) {
        ssize_t n = pread(fd, p, size, offset);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return -1;
        p += n; size -= n; offset += n;
    }
    return 0;
}

static int write_exact_at(int fd, const void *data, size_t size, uint64_t offset)
{
    for (const char *p = data; size;) {
        ssize_t n = pwrite(fd, p, size, offset);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return -1;
        p += n; size -= n; offset += n;
    }
    return 0;
}

/* GUIDs as GPT stores them (mixed endian) and as text. */
static void guid_text(const unsigned char *b, char out[37])
{
    snprintf(out, 37, "%08x-%04x-%04x-%02x%02x-%02x%02x%02x%02x%02x%02x", le32(b), b[4] | b[5] << 8, b[6] | b[7] << 8,
             b[8], b[9], b[10], b[11], b[12], b[13], b[14], b[15]);
}

static int guid_bytes(const char *text, unsigned char out[16])
{
    static const int order[16] = {3, 2, 1, 0, 5, 4, 7, 6, 8, 9, 10, 11, 12, 13, 14, 15};
    unsigned char raw[16];
    if (!text || strlen(text) != 36)
        return -1;
    for (int i = 0, j = 0; i < 36; i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (text[i] != '-')
                return -1;
            continue;
        }
        int c = tolower((unsigned char)text[i]), v = isdigit(c) ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
        if (v < 0)
            return -1;
        if (j % 2 == 0)
            raw[j / 2] = v << 4;
        else
            raw[j / 2] |= v;
        j++;
    }
    for (int i = 0; i < 16; i++)
        out[i] = raw[order[i]];
    return 0;
}

static int same_guid(const char *a, const char *b)
{
    return a && b && !strcasecmp(a, b);
}

struct part { int number; uint64_t start, blocks; char type[37], partuuid[37], name[160]; };
struct range { uint64_t start, blocks; };
struct gpt {
    unsigned sector;
    unsigned char *header, *entries;
    uint32_t header_size, count, entry_size;
    uint64_t current, alternate, first, last, entries_lba;
    char sha[65];
    struct part parts[128];
    int nparts;
    struct range free[130];
    int nfree;
};

static void gpt_free(struct gpt *g)
{
    free(g->header);
    free(g->entries);
    g->header = g->entries = NULL;
}

/* A partition name, UTF-16LE in the entry, as UTF-8. */
static void entry_name(const unsigned char *raw, char *out, size_t size)
{
    struct buf b = {0};
    add_text(&b, "");
    for (int i = 0; i < 36; i++) {
        unsigned c = raw[i * 2] | raw[i * 2 + 1] << 8;
        if (!c)
            break;
        if (c >= 0xd800 && c < 0xdc00 && i + 1 < 36) {
            unsigned low = raw[i * 2 + 2] | raw[i * 2 + 3] << 8;
            if (low >= 0xdc00 && low < 0xe000) {
                add_codepoint(&b, 0x10000 + ((c - 0xd800) << 10) + (low - 0xdc00));
                i++;
                continue;
            }
        }
        add_codepoint(&b, c >= 0xd800 && c < 0xe000 ? 0xfffd : c);
    }
    snprintf(out, size, "%s", b.data);
    free(b.data);
}

static int by_start(const void *a, const void *b)
{
    const struct part *x = a, *y = b;
    return x->start < y->start ? -1 : x->start > y->start;
}

/* The disk's GPT, as install_device.parse_gpt reads it, after checking both CRCs. */
static int read_gpt(int fd, struct gpt *g, char *message, size_t size)
{
    memset(g, 0, sizeof(*g));
    g->sector = sector_size();
    if (g->sector < 512 || g->sector > 65536 || (g->sector & (g->sector - 1))) {
        snprintf(message, size, "Unusable sector size %u", g->sector);
        return -1;
    }
    g->header = grow(NULL, g->sector);
    if (read_exact_at(fd, g->header, g->sector, g->sector)) {
        snprintf(message, size, "Reading the partition table failed: %s", strerror(errno));
        return -1;
    }
    if (memcmp(g->header, "EFI PART", 8)) {
        snprintf(message, size, "%s has no GPT", cfg.disk);
        return -1;
    }
    g->header_size = le32(g->header + 12);
    g->current = le64(g->header + 24);
    g->alternate = le64(g->header + 32);
    g->first = le64(g->header + 40);
    g->last = le64(g->header + 48);
    g->entries_lba = le64(g->header + 72);
    g->count = le32(g->header + 80);
    g->entry_size = le32(g->header + 84);
    if (g->header_size < 92 || g->header_size > g->sector || g->count > 1024 || g->entry_size != 128 ||
        g->first > g->last) {
        snprintf(message, size, "Unsupported GPT header");
        return -1;
    }
    unsigned char *copy = grow(NULL, g->header_size);
    memcpy(copy, g->header, g->header_size);
    memset(copy + 16, 0, 4);
    int header_ok = crc32(copy, g->header_size) == le32(g->header + 16);
    free(copy);
    size_t table = (size_t)g->count * g->entry_size;
    g->entries = grow(NULL, table);
    if (read_exact_at(fd, g->entries, table, g->entries_lba * g->sector)) {
        snprintf(message, size, "Reading the partition entries failed: %s", strerror(errno));
        return -1;
    }
    if (!header_ok || crc32(g->entries, table) != le32(g->header + 88)) {
        snprintf(message, size, "The GPT's checksums are wrong");
        return -1;
    }
    for (uint32_t i = 0; i < g->count; i++) {
        const unsigned char *raw = g->entries + (size_t)i * g->entry_size;
        static const unsigned char zero[16];
        if (!memcmp(raw, zero, 16))
            continue;
        if (g->nparts == 128) {
            snprintf(message, size, "More than 128 partitions");
            return -1;
        }
        struct part *p = &g->parts[g->nparts++];
        p->number = i + 1;
        p->start = le64(raw + 32);
        p->blocks = le64(raw + 40) - p->start + 1;
        guid_text(raw, p->type);
        guid_text(raw + 16, p->partuuid);
        entry_name(raw + 56, p->name, sizeof(p->name));
    }
    qsort(g->parts, g->nparts, sizeof(g->parts[0]), by_start);
    uint64_t cursor = g->first;
    for (int i = 0; i < g->nparts; i++) {
        if (g->parts[i].start > cursor)
            g->free[g->nfree++] = (struct range){cursor, g->parts[i].start - cursor};
        if (g->parts[i].start + g->parts[i].blocks > cursor)
            cursor = g->parts[i].start + g->parts[i].blocks;
    }
    if (cursor <= g->last)
        g->free[g->nfree++] = (struct range){cursor, g->last - cursor + 1};
    struct sha s;
    sha_init(&s);
    sha_update(&s, g->header, g->header_size);
    sha_update(&s, g->entries, table);
    sha_hex(&s, g->sha);
    return 0;
}

/* Filesystem, UUID and label from a partition's first 4 KiB, as install_direct.probe. */
static void probe(int fd, uint64_t offset, struct buf *b)
{
    unsigned char s[4096];
    char text[40], label[20];
    if (read_exact_at(fd, s, sizeof(s), offset)) {
        add_text(b, ", \"fs\": null, \"fs_uuid\": null, \"label\": null");
        return;
    }
    if (s[1080] == 0x53 && s[1081] == 0xef) {
        snprintf(text, sizeof(text), "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x",
                 s[1128], s[1129], s[1130], s[1131], s[1132], s[1133], s[1134], s[1135], s[1136], s[1137], s[1138],
                 s[1139], s[1140], s[1141], s[1142], s[1143]);
        memcpy(label, s + 1144, 16);
        label[16] = 0;
        add_text(b, ", \"fs\": \"ext4\", \"fs_uuid\": ");
        add_string(b, text);
        add_text(b, ", \"label\": ");
        add_string(b, label[0] ? label : NULL);
    } else if (!memcmp(s + 82, "FAT32   ", 8)) {
        snprintf(text, sizeof(text), "%02X%02X%02X%02X", s[70], s[69], s[68], s[67]);
        memcpy(label, s + 71, 11);
        int n = 11;
        while (n && label[n - 1] == ' ')
            n--;
        int start = 0;
        while (start < n && label[start] == ' ')
            start++;
        label[n] = 0;
        add_text(b, ", \"fs\": \"vfat\", \"fs_uuid\": ");
        add_string(b, text);
        add_text(b, ", \"label\": ");
        add_string(b, label[start] ? label + start : NULL);
    } else if (!memcmp(s + 32, "NXSB", 4)) {
        add_text(b, ", \"fs\": \"apfs\", \"fs_uuid\": null, \"label\": null");
    } else {
        add_text(b, ", \"fs\": null, \"fs_uuid\": null, \"label\": null");
    }
}

/* --- LwVM, the 32-bit boards' partition scheme ------------------------------------------------
 * One 4 KiB header at the start of the medium and a copy at the end of its first chunk. The host
 * reads the header (it is sent whole) and computes a new one; this checks the pair, hands it over,
 * and writes a new header only where it leaves every existing entry and every taken chunk as it is,
 * or where the plan erases every entry by name and the new header is Linux's alone. */

#define LWVM_HEADER 4096
#define LWVM_FREE 0xf111
static const unsigned char LWVM_MAGIC[16] = {0x6a, 0x90, 0x88, 0xcf, 0x8a, 0xfd, 0x63, 0x0a,
                                             0xe3, 0x51, 0xe2, 0x48, 0x87, 0xe0, 0xb9, 0x8b};

struct lwvm { unsigned char header[LWVM_HEADER]; uint64_t media, chunk; unsigned sector; char sha[65]; };
struct seen { int number; uint64_t start, sectors; };

static uint64_t lwvm_chunk(uint64_t media)
{
    if (media < 8192 || media % LWVM_HEADER)
        return 0;
    uint64_t shifted = (media - 1) >> 10, chunk = 1;
    if (!shifted || shifted > 0xffffffffull)
        return 0;
    while (shifted) {
        chunk <<= 1;
        shifted >>= 1;
    }
    return chunk >= 2 * LWVM_HEADER && media / chunk >= 2 ? chunk : 0;
}

static int lwvm_sound(const unsigned char *h)
{
    unsigned char checked[LWVM_HEADER];
    memcpy(checked, h, LWVM_HEADER);
    memset(checked + 0x2c, 0, 4);
    return !memcmp(h, LWVM_MAGIC, 16) && crc32(checked, LWVM_HEADER) == le32(h + 0x2c);
}

static int is_lwvm(int fd)
{
    unsigned char magic[16];
    return !read_exact_at(fd, magic, sizeof(magic), 0) && !memcmp(magic, LWVM_MAGIC, 16);
}

/* Both copies of the header, which have to agree, and the medium they describe. */
static int read_lwvm(int fd, struct lwvm *l, char *message, size_t size)
{
    unsigned char copy[LWVM_HEADER];
    memset(l, 0, sizeof(*l));
    l->sector = sector_size();
    l->media = disk_bytes(fd);
    l->chunk = lwvm_chunk(l->media);
    if (!l->sector || !l->chunk) {
        snprintf(message, size, "%s: the size of the LwVM medium is unsupported", cfg.disk);
        return -1;
    }
    if (read_exact_at(fd, l->header, LWVM_HEADER, 0) || read_exact_at(fd, copy, LWVM_HEADER, l->chunk - LWVM_HEADER)) {
        snprintf(message, size, "Reading the LwVM headers failed: %s", strerror(errno));
        return -1;
    }
    if (memcmp(l->header, copy, LWVM_HEADER) || !lwvm_sound(l->header) || le64(l->header + 0x20) != l->media) {
        snprintf(message, size, "%s: the LwVM header pair is incomplete, disagrees or is for another medium", cfg.disk);
        return -1;
    }
    struct sha h;
    sha_init(&h);
    sha_update(&h, l->header, LWVM_HEADER);
    sha_hex(&h, l->sha);
    return 0;
}

/* The partitions the kernel added on the disk, or with VIEW on its LwVM view disk: number, start
 * and size in 512-byte sectors. Tests list them in DIR/partitions (DIR/view-partitions), one
 * "NUMBER START SECTORS" per line. */
static int kernel_partitions_of(int view, struct seen *out, int most)
{
    int count = 0;
    if (cfg.test) {
        char path[400];
        struct buf b = {0};
        join(path, sizeof(path), cfg.dir, view ? "view-partitions" : "partitions");
        if (!read_file(path, &b, 65536)) {
            add(&b, "", 1);
            for (char *line = b.data; line && *line && count < most; line = strchr(line, '\n') ? strchr(line, '\n') + 1 : NULL)
                if (sscanf(line, "%d %" SCNu64 " %" SCNu64, &out[count].number, &out[count].start, &out[count].sectors) == 3)
                    count++;
        }
        free(b.data);
        return count;
    }
    char name[300], directory[400];
    snprintf(name, sizeof(name), "%s%s", strrchr(cfg.disk, '/') + 1, view ? "lwvm" : "");
    snprintf(directory, sizeof(directory), "/sys/class/block/%s", name);
    DIR *d = opendir(directory);
    struct dirent *e;
    while (d && (e = readdir(d)) && count < most) {
        if (strncmp(e->d_name, name, strlen(name)))
            continue;
        char path[700], text[32];
        snprintf(path, sizeof(path), "%s/%s/partition", directory, e->d_name);
        first_line(path, text, sizeof(text));
        if (!text[0])
            continue;
        out[count].number = atoi(text);
        snprintf(path, sizeof(path), "%s/%s/start", directory, e->d_name);
        first_line(path, text, sizeof(text));
        out[count].start = strtoull(text, NULL, 10);
        snprintf(path, sizeof(path), "%s/%s/size", directory, e->d_name);
        first_line(path, text, sizeof(text));
        out[count].sectors = strtoull(text, NULL, 10);
        count++;
    }
    if (d)
        closedir(d);
    return count;
}

static int kernel_partitions(struct seen *out, int most)
{
    return kernel_partitions_of(0, out, most);
}

/* Inspect on an LwVM disk: the header as it is, for the host to read, and what the kernel made
 * of it: the partitions on the disk (kernel), and those whose chunks are scattered, which the
 * kernel lists on its view disk (view). */
static void inspect_lwvm(int fd)
{
    char message[300];
    struct lwvm l;
    if (read_lwvm(fd, &l, message, sizeof(message))) {
        answer_error("disk", message);
        return;
    }
    struct buf b = {0};
    add_text(&b, "{\"disk\": {\"path\": ");
    add_string(&b, cfg.disk);
    addf(&b, ", \"sector\": %u, \"bytes\": %" PRIu64 ", \"table\": \"lwvm\", \"table_sha256\": \"%s\", "
             "\"chunk_bytes\": %" PRIu64 ", \"header\": \"", l.sector, l.media, l.sha, l.chunk);
    for (int i = 0; i < LWVM_HEADER; i++)
        addf(&b, "%02x", l.header[i]);
    for (int view = 0; view < 2; view++) {
        char path[310];
        snprintf(path, sizeof(path), "%slwvm", cfg.disk);
        int from = view ? open(path, O_RDONLY | O_CLOEXEC) : fd;
        add_text(&b, view ? "], \"view\": [" : "\"}, \"kernel\": [");
        struct seen found[16];
        int count = kernel_partitions_of(view, found, 16);
        for (int i = 0; i < count; i++) {
            addf(&b, "%s{\"number\": %d, \"start\": %" PRIu64 ", \"sectors\": %" PRIu64, i ? ", " : "",
                 found[i].number, found[i].start, found[i].sectors);
            probe(from, found[i].start * 512, &b);
            add_text(&b, "}");
        }
        if (view && from >= 0)
            close(from);
    }
    add_text(&b, "]}");
    send_message(OK, &b, 0);
    free(b.data);
}

static int open_disk(int flags, char *message, size_t size)
{
    if (find_disk(message, size))
        return -1;
    int fd = open(cfg.disk, flags | O_CLOEXEC);
    if (fd < 0)
        snprintf(message, size, "Opening %s failed: %s", cfg.disk, strerror(errno));
    return fd;
}

static void inspect(void)
{
    char message[300];
    struct gpt g;
    int fd = open_disk(O_RDONLY, message, sizeof(message));
    if (fd < 0) {
        answer_error("disk", message);
        return;
    }
    if (is_lwvm(fd)) {
        inspect_lwvm(fd);
        close(fd);
        return;
    }
    if (read_gpt(fd, &g, message, sizeof(message))) {
        gpt_free(&g);
        close(fd);
        answer_error("disk", message);
        return;
    }
    struct buf b = {0};
    add_text(&b, "{\"disk\": {\"path\": ");
    add_string(&b, cfg.disk);
    addf(&b, ", \"sector\": %u, \"first\": %" PRIu64 ", \"last\": %" PRIu64 ", \"table_sha256\": \"%s\", \"bytes\": %" PRIu64
             "}, \"partitions\": [", g.sector, g.first, g.last, g.sha, disk_bytes(fd));
    for (int i = 0; i < g.nparts; i++) {
        struct part *p = &g.parts[i];
        addf(&b, "%s{\"number\": %d, \"start\": %" PRIu64 ", \"blocks\": %" PRIu64 ", \"type\": \"%s\", \"partuuid\": \"%s\", "
                 "\"name\": ", i ? ", " : "", p->number, p->start, p->blocks, p->type, p->partuuid);
        add_string(&b, p->name);
        probe(fd, p->start * g.sector, &b);
        add_text(&b, "}");
    }
    add_text(&b, "], \"free\": [");
    for (int i = 0; i < g.nfree; i++)
        addf(&b, "%s{\"start\": %" PRIu64 ", \"blocks\": %" PRIu64 "}", i ? ", " : "", g.free[i].start, g.free[i].blocks);
    add_text(&b, "]}");
    send_message(OK, &b, 0);
    free(b.data);
    gpt_free(&g);
    close(fd);
}

/* iOS's System on an LwVM disk, as Read takes it: entry NUMBER where the kernel shows it (*FD
 * becomes the view disk for a scattered one), and only with an HFS+ volume header. Data is
 * encrypted and has none. */
static int read_lwvm(int fd, struct lwvm *l, char *message, size_t size);
static int lwvm_place(const unsigned char *header, uint64_t chunk, int number, int *view, uint64_t *start,
                      uint64_t *bytes);

static int lwvm_volume(int *fd, long long number, uint64_t *start, uint64_t *size)
{
    char message[300], path[310];
    struct lwvm l;
    unsigned char magic[2];
    int view = 0;
    if (read_lwvm(*fd, &l, message, sizeof(message)) || number > 8 ||
        lwvm_place(l.header, l.chunk, (int)number, &view, start, size))
        return -1;
    if (view) {
        snprintf(path, sizeof(path), "%slwvm", cfg.disk);
        close(*fd);
        *fd = open(path, O_RDONLY | O_CLOEXEC);
    }
    if (*fd < 0 || *size < 1536 || read_exact_at(*fd, magic, sizeof(magic), *start + 1024))
        return -1;
    return memcmp(magic, "H+", 2) && memcmp(magic, "HX", 2) ? -1 : 0;
}

/* Read: raw bytes of one of iOS's volumes, as hex, before anything is written: an APFS partition
 * of a GPT disk, or an HFS+ one of an LwVM disk. The
 * host copies the phone's own firmware files (a recipe's `unit` section) out of iOS's volumes with
 * it while iOS is still there; its APFS reader runs there, not here. Read-only, and only APFS. */
static void do_read(struct json *j)
{
    long long number, offset, bytes;
    if (jint(j, "partition", &number) || jint(j, "offset", &offset) || jint(j, "bytes", &bytes) || number < 1 ||
        offset < 0 || bytes < 1 || bytes > (long long)MAX_READ) {
        answer_error("bad-read", "Read needs a partition, an offset and 1 to 262144 bytes");
        return;
    }
    char message[300];
    int fd = open_disk(O_RDONLY, message, sizeof(message));
    if (fd < 0) {
        answer_error("disk", message);
        return;
    }
    static struct gpt g;    /* large; one Read at a time */
    memset(&g, 0, sizeof(g));
    uint64_t start = 0, size = 0;
    int readable = 0;
    if (is_lwvm(fd)) {
        readable = !lwvm_volume(&fd, number, &start, &size);
    } else if (!read_gpt(fd, &g, message, sizeof(message))) {
        unsigned char head[36];
        for (int i = 0; i < g.nparts; i++)
            if (g.parts[i].number == number) {
                start = g.parts[i].start * g.sector;
                size = g.parts[i].blocks * g.sector;
                readable = !read_exact_at(fd, head, sizeof(head), start) && !memcmp(head + 32, "NXSB", 4);
            }
    }
    if (!readable || (uint64_t)offset > size || (uint64_t)bytes > size - (uint64_t)offset) {
        gpt_free(&g);
        close(fd);
        answer_error("bad-read", "Read reads inside an iOS volume only");
        return;
    }
    unsigned char *data = malloc((size_t)bytes);
    if (!data || read_exact_at(fd, data, (size_t)bytes, start + (uint64_t)offset)) {
        free(data);
        gpt_free(&g);
        close(fd);
        answer_error("disk", "Reading the disk failed");
        return;
    }
    static const char digits[] = "0123456789abcdef";
    struct buf b = {0};
    addf(&b, "{\"partition\": %lld, \"offset\": %lld, \"bytes\": %lld, \"data\": \"", number, offset, bytes);
    char pair[2];
    for (long long i = 0; i < bytes; i++) {
        pair[0] = digits[data[i] >> 4];
        pair[1] = digits[data[i] & 15];
        add(&b, pair, 2);
    }
    add_text(&b, "\"}");
    send_message(OK, &b, 0);
    free(b.data);
    free(data);
    gpt_free(&g);
    close(fd);
}

/* --- the plan ------------------------------------------------------------------------------- */

/* An empty FAT32 filesystem as (offset, bytes) regions: install_device.fat32_regions. */
struct region { uint64_t offset; size_t size; unsigned char *data; };

static void put16(unsigned char *p, unsigned v) { p[0] = v; p[1] = v >> 8; }
static void put32(unsigned char *p, uint32_t v) { for (int i = 0; i < 4; i++) p[i] = v >> (8 * i); }
static void put64(unsigned char *p, uint64_t v) { for (int i = 0; i < 8; i++) p[i] = v >> (8 * i); }

static int fat32_regions(uint64_t blocks, unsigned sector, uint32_t volume_id, struct region out[6])
{
    const unsigned reserved = 8, fats = 2;
    uint64_t fat_sectors = 1, clusters;
    if (blocks > 0xffffffffu || blocks < reserved + 2)
        return -1;
    for (;;) {
        clusters = blocks - reserved - fats * fat_sectors;
        uint64_t needed = ((clusters + 2) * 4 + sector - 1) / sector;
        if (needed <= fat_sectors)
            break;
        fat_sectors = needed;
    }
    if (clusters < 65525)
        return -1;
    unsigned char *boot = calloc(1, sector), *info = calloc(1, sector), *fat = calloc(fat_sectors, sector);
    if (!boot || !info || !fat)
        die("out of memory");
    memcpy(boot, "\xeb\x58\x90ORCHARD ", 11);
    put16(boot + 11, sector);
    boot[13] = 1;
    put16(boot + 14, reserved);
    boot[16] = fats;
    boot[21] = 0xf8;
    put16(boot + 24, 32);
    put16(boot + 26, 64);
    put32(boot + 32, blocks);
    put32(boot + 36, fat_sectors);
    put32(boot + 44, 2);
    put16(boot + 48, 1);
    put16(boot + 50, 6);
    boot[64] = 0x80;
    boot[66] = 0x29;
    put32(boot + 67, volume_id);
    memcpy(boot + 71, "BOOT       FAT32   ", 19);
    boot[510] = 0x55;
    boot[511] = 0xaa;
    put32(info, 0x41615252);
    put32(info + 484, 0x61417272);
    put32(info + 488, clusters - 1);
    put32(info + 492, 3);
    put32(info + 508, 0xaa550000);
    put32(fat, 0x0ffffff8);
    put32(fat + 4, 0x0fffffff);
    put32(fat + 8, 0x0fffffff);
    out[0] = (struct region){0, sector, boot};
    out[1] = (struct region){sector, sector, info};
    out[2] = (struct region){6 * (uint64_t)sector, sector, boot};
    out[3] = (struct region){7 * (uint64_t)sector, sector, info};
    out[4] = (struct region){reserved * (uint64_t)sector, fat_sectors * sector, fat};
    out[5] = (struct region){(reserved + fat_sectors) * (uint64_t)sector, fat_sectors * sector, fat};
    return 0;     /* the root cluster, one empty sector, follows the second FAT */
}

struct planned {
    long long root_start, root_blocks, boot_start, boot_blocks, remove_number, root_number, boot_number;
    const char *root_partuuid, *root_label, *boot_partuuid, *remove_partuuid;
    int boot_create;
    /* The root goes into a partition that is there, which keeps its place, identity and name: the
     * table is not written (a phone whose bootloader expects its maker's layout, `in-place`). */
    int root_in_place;
    /* The plan's `erase`: partitions deleted from the table (by number), any type. Only when the
     * user approved erasing iOS for the whole disk (docs/install-protocol.md, Plan). */
    unsigned char erased[129];
    uint32_t volume_id;
};

static int text_ok(const char *s, size_t max)
{
    return s && *s && strlen(s) <= max && !strpbrk(s, "\n\r");
}

/* A partition the plan names to keep its place (`create` false on a GPT disk): exactly as inspected,
 * by number, identity, place and GPT name. Returns 0 and its number, or -1. */
static int in_place_part(struct json *spec, struct gpt *g, long long *number)
{
    long long start, blocks;
    if (jint(spec, "number", number) || jint(spec, "start", &start) || jint(spec, "blocks", &blocks) ||
        !jstr(spec, "partuuid") || !jstr(spec, "name"))
        return -1;
    for (int i = 0; i < g->nparts; i++)
        if (g->parts[i].number == *number)
            return same_guid(g->parts[i].partuuid, jstr(spec, "partuuid")) && g->parts[i].start == (uint64_t)start &&
                   g->parts[i].blocks == (uint64_t)blocks && !strcmp(g->parts[i].name, jstr(spec, "name")) ? 0 : -1;
    return -1;
}

/* install_device.check_plan against the live table, and what the plan must say for this protocol.
 * Returns the error code, or NULL. */
static const char *check_plan(struct json *p, struct gpt *g, struct planned *out, char *message, size_t size)
{
    long long value;
    struct json *disk = jobj(p, "disk"), *root = jobj(p, "root"), *boot = jobj(p, "boot"), *remove = jget(p, "remove");
    memset(out, 0, sizeof(*out));
    if (jint(p, "version", &value) || value != 2) {
        snprintf(message, size, "Unsupported plan version");
        return "plan-version";
    }
    struct json *root_create = jget(root, "create");
    out->root_in_place = root_create && root_create->type == J_BOOL && !root_create->boolean;
    if (!disk || (!boot && !out->root_in_place) || (jstr(disk, "table") && strcmp(jstr(disk, "table"), "gpt"))) {
        snprintf(message, size, "This receiver installs on GPT disks only (protocol 1)");
        return "plan-version";
    }
    if (!jstr(disk, "table_sha256") || strcmp(jstr(disk, "table_sha256"), g->sha) || jint(disk, "sector", &value) ||
        value != g->sector) {
        snprintf(message, size, "The partition table changed since it was inspected; inspect again");
        return "layout-changed";
    }
#define MISMATCH(...) do { snprintf(message, size, __VA_ARGS__); return "plan-mismatch"; } while (0)
    if (!jstr(disk, "path") || strcmp(jstr(disk, "path"), cfg.disk))
        MISMATCH("The plan is for another disk");
    if (!root || jint(root, "start", &out->root_start) || jint(root, "blocks", &out->root_blocks) ||
        out->root_start <= 0 || out->root_blocks <= 0)
        MISMATCH("The plan's root is incomplete");
    out->root_partuuid = jstr(root, "partuuid");
    out->root_label = jstr(root, "label");
    unsigned char guid[16];
    if (guid_bytes(out->root_partuuid, guid) || guid_bytes(jstr(root, "fs_uuid"), guid) ||
        !text_ok(out->root_label, 16) || (jstr(root, "fs") && strcmp(jstr(root, "fs"), "ext4")))
        MISMATCH("The plan's root is incomplete");
    if (out->root_in_place) {
        /* The partitions the system takes, exactly as inspected, by number, identity, place and name:
         * the root, and the boot partition if the plan names one (`fs` ext2, made by the finishing
         * program, which has the root's mke2fs); without one the boot files live in the root's
         * /boot. Nothing else is named, and no table is written. */
        struct json *erase = jget(p, "erase");
        if (in_place_part(root, g, &out->root_number))
            MISMATCH("The partition the root goes into is not the inspected one");
        if ((jget(p, "boot") && jget(p, "boot")->type != J_NULL && !boot) || (remove && remove->type != J_NULL) ||
            (erase && erase->type != J_NULL))
            MISMATCH("A system in partitions that stay changes no other partition");
        if (boot) {
            struct json *create = jget(boot, "create");
            out->boot_partuuid = jstr(boot, "partuuid");
            if (!create || create->type != J_BOOL || create->boolean || in_place_part(boot, g, &out->boot_number) ||
                out->boot_number == out->root_number || !jstr(boot, "fs") || strcmp(jstr(boot, "fs"), "ext2") ||
                guid_bytes(jstr(boot, "fs_uuid"), guid))
                MISMATCH("The boot partition is not an inspected partition the plan makes ext2");
        }
        goto files;
    }
    struct json *create = jget(boot, "create");
    out->boot_create = create && create->type == J_BOOL && create->boolean;
    out->boot_partuuid = jstr(boot, "partuuid");
    if (guid_bytes(out->boot_partuuid, guid))
        MISMATCH("The plan's boot partition is incomplete");
    if (out->boot_create) {
        const char *volume = jstr(boot, "fs_uuid");
        char *end = NULL;
        if (jint(boot, "start", &out->boot_start) || jint(boot, "blocks", &out->boot_blocks) || out->boot_start <= 0 ||
            out->boot_blocks <= 0 || !volume || strlen(volume) != 8)
            MISMATCH("The plan's boot partition is incomplete");
        out->volume_id = strtoul(volume, &end, 16);
        if (*end)
            MISMATCH("The plan's boot partition is incomplete");
        struct region regions[6];
        if (fat32_regions(out->boot_blocks, g->sector, 0, regions))
            MISMATCH("The boot partition is too small for FAT32");
        free(regions[0].data); free(regions[1].data); free(regions[4].data);
        if (out->boot_start + out->boot_blocks > out->root_start && out->root_start + out->root_blocks > out->boot_start)
            MISMATCH("The new partitions overlap");
    }
    /* Ranges the new partitions may take: free space, the one replaced Linux partition, and the
     * partitions the plan erases. */
    struct range allowed[260];
    int n = 0;
    for (int i = 0; i < g->nfree; i++)
        allowed[n++] = g->free[i];
    if (remove && remove->type != J_NULL) {
        out->remove_partuuid = jstr(remove, "partuuid");
        struct part *match = NULL;
        if (!jint(remove, "number", &out->remove_number))
            for (int i = 0; i < g->nparts; i++)
                if (g->parts[i].number == out->remove_number)
                    match = &g->parts[i];
        if (!match || !same_guid(match->partuuid, out->remove_partuuid) ||
            !(same_guid(match->type, ROOT_ARM64) || same_guid(match->type, LINUX_DATA)))
            MISMATCH("The partition to replace is not the inspected Linux partition");
        allowed[n++] = (struct range){match->start, match->blocks};
    }
    struct json *erase = jget(p, "erase");
    if (erase && erase->type != J_NULL) {
        if (erase->type != J_ARR || !erase->count || erase->count > 128)
            MISMATCH("The plan's erase is not a list of partitions");
        for (size_t e = 0; e < erase->count; e++) {
            struct json *item = &erase->items[e];
            long long number, start, blocks;
            struct part *match = NULL;
            if (item->type != J_OBJ || jint(item, "number", &number) || jint(item, "start", &start) ||
                jint(item, "blocks", &blocks) || number < 1 || number > 128)
                MISMATCH("A partition to erase is incomplete");
            for (int i = 0; i < g->nparts; i++)
                if (g->parts[i].number == number)
                    match = &g->parts[i];
            if (!match || !same_guid(match->partuuid, jstr(item, "partuuid")) || match->start != (uint64_t)start ||
                match->blocks != (uint64_t)blocks)
                MISMATCH("A partition to erase is not the inspected one");
            if (out->erased[number] || (out->remove_partuuid && number == out->remove_number))
                MISMATCH("A partition is named twice");
            out->erased[number] = 1;
            allowed[n++] = (struct range){match->start, match->blocks};
        }
    }
    /* Ranges that touch are one: erased partitions and the free space after them. */
    for (int i = 1; i < n; i++)
        for (int j = i; j > 0 && allowed[j].start < allowed[j - 1].start; j--) {
            struct range t = allowed[j];
            allowed[j] = allowed[j - 1];
            allowed[j - 1] = t;
        }
    int merged = 0;
    for (int i = 0; i < n; i++) {
        if (merged && allowed[merged - 1].start + allowed[merged - 1].blocks >= allowed[i].start) {
            uint64_t end = allowed[i].start + allowed[i].blocks;
            if (end > allowed[merged - 1].start + allowed[merged - 1].blocks)
                allowed[merged - 1].blocks = end - allowed[merged - 1].start;
        } else {
            allowed[merged++] = allowed[i];
        }
    }
    n = merged;
    for (int k = 0; k < 1 + out->boot_create; k++) {
        uint64_t start = k ? out->boot_start : out->root_start, end = start + (k ? out->boot_blocks : out->root_blocks);
        int inside = 0;
        for (int i = 0; i < n; i++)
            inside |= allowed[i].start <= start && end <= allowed[i].start + allowed[i].blocks;
        if (!inside)
            MISMATCH("A new partition lies outside free space and the replaced partition");
    }
    if (!out->boot_create) {
        int found = 0;
        for (int i = 0; i < g->nparts; i++)
            found |= same_guid(g->parts[i].partuuid, out->boot_partuuid) && same_guid(g->parts[i].type, XBOOTLDR) &&
                     !out->erased[g->parts[i].number];
        if (!found)
            MISMATCH("The boot partition to reuse is missing");
    }
files:;
    /* Every file the install reads is staged in /run/orchard under a plain name. */
    struct json *image = jobj(p, "image"), *map = jobj(image, "map"), *layer = jobj(p, "layer");
    struct json *files[3] = {layer, jobj(p, "firmware"), jobj(p, "kernel_package")};
    if (!image || jint(image, "bytes", &value) || value <= 0 || !sha_text(jstr(image, "sha256")))
        MISMATCH("The plan's image is incomplete");
    if (!map || jint(map, "block_size", &value) || value != 4096 || !jget(map, "ranges") ||
        jget(map, "ranges")->type != J_ARR)
        MISMATCH("The plan's image has no map of 4 KiB blocks (image.map, root.map.json's content)");
    if (!layer)
        MISMATCH("The plan names no platform layer");
    if (jget(p, "finish") && jget(p, "finish")->type != J_NULL && (!jstr(p, "finish") || strcmp(jstr(p, "finish"), "own")))
        MISMATCH("The plan's finish is not \"own\"");
    if (jget(p, "firmware") && jget(p, "firmware")->type != J_NULL && !files[1])
        MISMATCH("The plan's firmware is not a file");
    if (jget(p, "kernel_package") && jget(p, "kernel_package")->type != J_NULL && !files[2])
        MISMATCH("The plan's kernel package is not a file");
    for (int i = 0; i < 3; i++)
        if (files[i] && (!staged_name(jstr(files[i], "path")) || jint(files[i], "bytes", &value) || value < 0 ||
                         !sha_text(jstr(files[i], "sha256"))))
            MISMATCH("Every file the plan names must be a staged file, /run/orchard/NAME, with its bytes and sha256");
    if (!jobj(p, "entry"))
        MISMATCH("The plan has no boot entry");
    if (jget(p, "account") && jget(p, "account")->type != J_NULL && !jobj(p, "account"))
        MISMATCH("The plan's account is not an object");
#undef MISMATCH
    return NULL;
}

/* The entry of a new partition, as install_direct.entry_bytes. */
static void entry_bytes(unsigned char *raw, const char *type, const char *partuuid, uint64_t start, uint64_t blocks,
                        const char *name)
{
    memset(raw, 0, 128);
    guid_bytes(type, raw);
    guid_bytes(partuuid, raw + 16);
    put64(raw + 32, start);
    put64(raw + 40, start + blocks - 1);
    size_t units = 0;
    for (const unsigned char *p = (const unsigned char *)name; *p && units < 36;) {
        int n = utf8_length(p, strlen((const char *)p));
        unsigned c = n == 1 ? p[0] : n == 2 ? (p[0] & 0x1f) << 6 | (p[1] & 0x3f) :
                     n == 3 ? (p[0] & 0x0f) << 12 | (p[1] & 0x3f) << 6 | (p[2] & 0x3f) :
                     (p[0] & 0x07) << 18 | (p[1] & 0x3f) << 12 | (p[2] & 0x3f) << 6 | (p[3] & 0x3f);
        p += n ? n : 1;
        if (c >= 0x10000) {
            if (units + 2 > 36)
                break;
            c -= 0x10000;
            put16(raw + 56 + units++ * 2, 0xd800 + (c >> 10));
            c = 0xdc00 + (c & 0x3ff);
        }
        put16(raw + 56 + units++ * 2, c);
    }
}

/* A header for one copy of the table: install_direct.new_tables's `sealed`. */
static void sealed(const struct gpt *g, unsigned char *out, uint64_t this, uint64_t other, uint64_t where, uint32_t crc)
{
    memset(out, 0, g->sector);
    memcpy(out, g->header, g->header_size);
    put64(out + 24, this);
    put64(out + 32, other);
    put64(out + 72, where);
    put32(out + 88, crc);
    put32(out + 16, 0);
    put32(out + 16, crc32(out, g->header_size));
}

static int all_nodes(const int *numbers, int count)
{
    for (int i = 0; i < count; i++) {
        char node[300];
        node_path(node, sizeof(node), numbers[i]);
        if (access(node, F_OK))
            return 0;
    }
    return 1;
}

/* Write the plan's partitions into both copies of the GPT (the backup first, as install_direct
 * writes them), wait for their nodes and read the table back. Returns the error code, or NULL. */
static const char *write_partitions(int fd, struct gpt *g, struct planned *pl, struct buf *present,
                                    char *message, size_t size)
{
    size_t table_size = (size_t)g->count * g->entry_size;
    unsigned char *table = grow(NULL, table_size);
    memcpy(table, g->entries, table_size);
    if (pl->remove_partuuid)
        memset(table + (pl->remove_number - 1) * g->entry_size, 0, g->entry_size);
    for (int number = 1; number <= 128 && number <= (int)g->count; number++)
        if (pl->erased[number])
            memset(table + (number - 1) * g->entry_size, 0, g->entry_size);
    int numbers[2], wanted = 1 + pl->boot_create, found = 0;
    for (int number = 1; number <= 128 && found < 2; number++) {
        int used = 0;
        for (int i = 0; i < g->nparts; i++)
            used |= g->parts[i].number == number && !(pl->remove_partuuid && number == pl->remove_number) &&
                    !pl->erased[number];
        if (!used)
            numbers[found++] = number;
    }
    if (found < 2 || numbers[1] > (int)g->count) {
        free(table);
        snprintf(message, size, "The partition table is full");
        return "plan-mismatch";
    }
    int next = 0, root_number, boot_number = 0;
    if (pl->boot_create) {
        boot_number = numbers[next++];
        entry_bytes(table + (boot_number - 1) * g->entry_size, XBOOTLDR, pl->boot_partuuid, pl->boot_start,
                    pl->boot_blocks, "boot");
    }
    root_number = numbers[next++];
    entry_bytes(table + (root_number - 1) * g->entry_size, ROOT_ARM64, pl->root_partuuid, pl->root_start,
                pl->root_blocks, pl->root_label);
    uint32_t crc = crc32(table, table_size);
    unsigned char *header = grow(NULL, g->sector);
    size_t padded = (table_size + g->sector - 1) / g->sector * g->sector;
    unsigned char *entries = calloc(1, padded);
    if (!entries)
        die("out of memory");
    memcpy(entries, table, table_size);
    int bad = write_exact_at(fd, entries, padded, (g->last + 1) * g->sector);
    sealed(g, header, g->alternate, g->current, g->last + 1, crc);
    bad = bad || write_exact_at(fd, header, g->sector, g->alternate * g->sector);
    bad = bad || write_exact_at(fd, entries, padded, g->entries_lba * g->sector);
    sealed(g, header, g->current, g->alternate, g->entries_lba, crc);
    bad = bad || write_exact_at(fd, header, g->sector, g->current * g->sector) || fsync(fd);
    free(header);
    free(entries);
    free(table);
    if (bad) {
        snprintf(message, size, "Writing the partition table failed: %s", strerror(errno));
        return "disk";
    }
    mark("partition table written");
    /* A re-read right after the write can be refused while the disk settles, so keep asking. */
    int created[2] = {root_number, boot_number};
    for (int tries = 0; tries < 150; tries++) {
#ifdef BLKRRPART
        ioctl(fd, BLKRRPART);
#endif
        if (all_nodes(created, wanted))
            break;
        usleep(100000);
    }
    if (!all_nodes(created, wanted)) {
        snprintf(message, size, "The new partitions did not appear");
        return "disk";
    }
    struct gpt now;
    if (read_gpt(fd, &now, message, size)) {
        gpt_free(&now);
        return "disk";
    }
    for (int k = 0; k < wanted; k++) {
        const char *partuuid = k ? pl->boot_partuuid : pl->root_partuuid;
        uint64_t start = k ? pl->boot_start : pl->root_start, blocks = k ? pl->boot_blocks : pl->root_blocks;
        int ok = 0;
        for (int i = 0; i < now.nparts; i++)
            ok |= same_guid(now.parts[i].partuuid, partuuid) && now.parts[i].start == start && now.parts[i].blocks == blocks;
        if (!ok) {
            gpt_free(&now);
            snprintf(message, size, "A new partition is not as planned");
            return "disk";
        }
    }
    /* The partitions that stay, for the finishing program's old-entry cleanup. */
    add_text(present, "[");
    for (int i = 0, first = 1; i < now.nparts; i++) {
        if (pl->remove_partuuid && same_guid(now.parts[i].partuuid, pl->remove_partuuid))
            continue;
        int gone = 0;
        for (int k = 0; k < g->nparts; k++)
            gone |= pl->erased[g->parts[k].number] && same_guid(g->parts[k].partuuid, now.parts[i].partuuid);
        if (gone)
            continue;
        addf(present, "%s\"%s\"", first ? "" : ", ", now.parts[i].partuuid);
        first = 0;
        if (same_guid(now.parts[i].partuuid, pl->boot_partuuid))
            boot_number = now.parts[i].number;
    }
    add_text(present, "]");
    gpt_free(&now);
    node_path(root_node, sizeof(root_node), root_number);
    node_path(boot_node, sizeof(boot_node), boot_number);
    return NULL;
}

/* A system in partitions that stay (`root_in_place`): the table is as inspected, so every partition
 * stays, and the root's node is the one the kernel shows already. The boot partition, if any, is the
 * finishing program's to format and mount; until then /boot is a directory of the root. Returns the
 * error code, or NULL. */
static const char *in_place(struct gpt *g, struct planned *pl, struct buf *present, char *message, size_t size)
{
    int numbers[2] = {(int)pl->root_number, (int)pl->boot_number};
    if (!all_nodes(numbers, 1 + (pl->boot_number > 0))) {
        snprintf(message, size, "Partition %d or %d has no node", numbers[0], numbers[1]);
        return "disk";
    }
    add_text(present, "[");
    for (int i = 0; i < g->nparts; i++)
        addf(present, "%s\"%s\"", i ? ", " : "", g->parts[i].partuuid);
    add_text(present, "]");
    node_path(root_node, sizeof(root_node), numbers[0]);
    boot_node[0] = 0;
    mark("root goes into a partition that stays; the table is unchanged");
    return NULL;
}

/* An identifier as LwVM stores it: sixteen bytes in network order. */
static void lwvm_uuid_text(const unsigned char *b, char out[37])
{
    snprintf(out, 37, "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x", b[0], b[1], b[2], b[3],
             b[4], b[5], b[6], b[7], b[8], b[9], b[10], b[11], b[12], b[13], b[14], b[15]);
}

static int hex_bytes(const char *text, unsigned char *out, size_t size)
{
    if (!text || strlen(text) != size * 2)
        return -1;
    for (size_t i = 0; i < size; i++) {
        unsigned value;
        if (!isxdigit((unsigned char)text[i * 2]) || !isxdigit((unsigned char)text[i * 2 + 1]) ||
            sscanf(text + i * 2, "%2x", &value) != 1)
            return -1;
        out[i] = value;
    }
    return 0;
}

/* Whether NEXT is OLD with entries added over free chunks and nothing else changed: the entries
 * that were there, every chunk that was taken, and the rest of the header stay byte for byte. */
static int lwvm_only_adds(const unsigned char *old, const unsigned char *next, int *old_count, int *new_count)
{
    *old_count = le32(old + 0x28);
    *new_count = le32(next + 0x28);
    if (!lwvm_sound(next) || *old_count < 1 || *new_count <= *old_count || *new_count > 8)
        return 0;
    if (memcmp(old, next, 0x28) || memcmp(old + 0x30, next + 0x30, 0x200 - 0x30) ||
        memcmp(old + 0x200, next + 0x200, (size_t)*old_count * 128) ||
        memcmp(old + 0x200 + *new_count * 128, next + 0x200 + *new_count * 128, 0x800 - 0x200 - (size_t)*new_count * 128))
        return 0;
    for (int physical = 0; physical < 1024; physical++) {
        unsigned was = old[0x800 + physical * 2] | old[0x801 + physical * 2] << 8;
        unsigned now = next[0x800 + physical * 2] | next[0x801 + physical * 2] << 8;
        if (was == now)
            continue;
        if (was != LWVM_FREE || (int)(now >> 12) < *old_count || (int)(now >> 12) >= *new_count)
            return 0;
    }
    return 1;
}

/* Whether entry NUMBER (index NUMBER - 1) of HEADER owns exactly the chunks FIRST..FIRST + CHUNKS - 1, in order. */
static int lwvm_owns_run(const unsigned char *header, int number, uint64_t first, uint64_t chunks)
{
    uint64_t owned = 0;
    for (int physical = 0; physical < 1024; physical++) {
        unsigned word = header[0x800 + physical * 2] | header[0x801 + physical * 2] << 8;
        if ((int)(word >> 12) != number - 1)
            continue;
        if ((uint64_t)physical < first || (uint64_t)physical >= first + chunks || (word & 0xfff) != physical - first)
            return 0;
        owned++;
    }
    return owned == chunks;
}

/* The physical chunk of every logical chunk of entry NUMBER of HEADER, in OUT (1024 entries);
 * returns how many it owns, or -1 when they are not logical chunks 0, 1, ... each once. */
static int lwvm_chunks_of(const unsigned char *header, int number, uint16_t *out)
{
    int owned = 0;
    for (int i = 0; i < 1024; i++)
        out[i] = 0xffff;
    for (int physical = 0; physical < 1024; physical++) {
        unsigned word = header[0x800 + physical * 2] | header[0x801 + physical * 2] << 8;
        if ((int)(word >> 12) != number - 1)
            continue;
        unsigned logical = word & 0xfff;
        if (logical >= 1024 || out[logical] != 0xffff)
            return -1;
        out[logical] = physical;
        owned++;
    }
    for (int i = 0; i < owned; i++)
        if (out[i] == 0xffff)
            return -1;
    return owned;
}

/* Where the kernel shows entry NUMBER of HEADER (as orchard_formats::lwvm::place): an entry whose
 * chunks lie in order and back to back on the disk at its first chunk (block/partitions/lwvm.c),
 * a scattered one on the view disk, which lists the scattered entries after its header chunk in
 * the header's order, each in one piece (OrchardLinux/linux#333). START and BYTES in bytes. */
static int lwvm_place(const unsigned char *header, uint64_t chunk, int number, int *view, uint64_t *start,
                      uint64_t *bytes)
{
    int count = le32(header + 0x28);
    uint64_t before = 0;
    uint16_t at[1024];
    if (number < 1 || number > count || count > 8 || !chunk)
        return -1;
    for (int i = 1; i <= number; i++) {
        const unsigned char *raw = header + 0x200 + (i - 1) * 128;
        uint64_t size = le64(raw + 40) - le64(raw + 32), chunks = (size + chunk - 1) / chunk;
        int owned = lwvm_chunks_of(header, i, at), in_order = owned > 0;
        if (le64(raw + 40) <= le64(raw + 32) || owned < 0 || (uint64_t)owned != chunks)
            return -1;
        for (int k = 1; k < owned; k++)
            in_order = in_order && at[k] == at[0] + k;
        if (i < number) {
            before += in_order ? 0 : chunks;
            continue;
        }
        *view = !in_order;
        *start = in_order ? at[0] * chunk : (1 + before) * chunk;
        *bytes = size;
    }
    return 0;
}

/* Whether the kernel shows entry NUMBER of HEADER where lwvm_place says, as SECTORS sectors of
 * SECTOR bytes there; *VIEW says on which disk. */
static int kernel_shows(const unsigned char *header, uint64_t chunk, int number, uint64_t sectors, unsigned sector,
                        int *view)
{
    struct seen found[16];
    uint64_t start, bytes;
    if (lwvm_place(header, chunk, number, view, &start, &bytes) || bytes != sectors * sector)
        return 0;
    int count = kernel_partitions_of(*view, found, 16);
    for (int i = 0; i < count; i++)
        if (found[i].number == number)
            return found[i].start == start / 512 && found[i].sectors == bytes / 512;
    return 0;
}

/* Whether NEXT is OLD with its last entry, the Linux entry ROOT (the root, in one piece or
 * scattered), cut to ROOT_BLOCKS sectors and one new entry over chunks it gave up: the split a
 * host plans when one Linux entry holds all the space Linux has (resize-hfs, or a partition made
 * by hand). The new entry takes a run of the root's chunks that lie back to back, BOOT_FIRST on,
 * in their LwVM order, and the root's virtual range from the cut to its old end; the root keeps
 * its identity, kind, name, start and every other chunk, in their order. Every other byte stays
 * as it is. */
static int lwvm_splits_tail(const unsigned char *old, const unsigned char *next, int root, uint64_t root_blocks,
                            uint64_t boot_first, unsigned sector, uint64_t chunk, int *old_count, int *new_count)
{
    *old_count = le32(old + 0x28);
    *new_count = le32(next + 0x28);
    if (!lwvm_sound(next) || *old_count < 1 || root != *old_count || *new_count != *old_count + 1 || *new_count > 8 ||
        !chunk)
        return 0;
    const size_t at = 0x200 + (size_t)(root - 1) * 128, slot = 0x200 + (size_t)*old_count * 128;
    char type[37], kind[37];
    lwvm_uuid_text(old + at, type);
    lwvm_uuid_text(next + slot, kind);
    uint64_t begin = le64(old + at + 32), end = le64(old + at + 40), cut = begin + root_blocks * sector;
    if (strcasecmp(type, LINUX_DATA) || le64(old + at + 48) || root_blocks == 0 || cut <= begin || cut >= end ||
        strcasecmp(kind, XBOOTLDR) || (end - cut) % chunk ||
        le64(next + at + 40) != cut || le64(next + slot + 32) != cut || le64(next + slot + 40) != end ||
        le64(next + slot + 48))
        return 0;
    /* Bytes outside the count and checksum, the root's end, the new slot and the map stay. */
    for (size_t i = 0; i < 0x800; i++) {
        int may = (i >= 0x28 && i < 0x30) || (i >= at + 40 && i < at + 48) || (i >= slot && i < slot + 128);
        if (!may && old[i] != next[i])
            return 0;
    }
    /* Only chunks of the root change, and only to the new entry or to another place in the root. */
    for (int physical = 0; physical < 1024; physical++) {
        unsigned was = old[0x800 + physical * 2] | old[0x801 + physical * 2] << 8;
        unsigned now = next[0x800 + physical * 2] | next[0x801 + physical * 2] << 8;
        if (was != now && ((int)(was >> 12) != root - 1 ||
                           ((int)(now >> 12) != root - 1 && (int)(now >> 12) != *old_count)))
            return 0;
    }
    uint16_t before[1024], after[1024];
    int had = lwvm_chunks_of(old, root, before), kept = lwvm_chunks_of(next, root, after);
    int moved = (int)((end - cut) / chunk), window = -1;
    if (had < 0 || kept < 0 || (uint64_t)had != (end - begin + chunk - 1) / chunk || kept != had - moved ||
        (uint64_t)kept != (cut - begin + chunk - 1) / chunk || !lwvm_owns_run(next, *new_count, boot_first, moved))
        return 0;
    for (int l = 0; l < had && window < 0; l++)
        if (before[l] == boot_first)
            window = l;
    if (window < 0 || window + moved > had)
        return 0;
    for (int l = 0, k = 0; l < had; l++) {
        if (l >= window && l < window + moved) {
            if (before[l] != boot_first + (uint64_t)(l - window))
                return 0;
        } else if (after[k++] != before[l]) {
            return 0;
        }
    }
    return 1;
}

/* Whether entry NUMBER of HEADER is the partition PARTUUID over the chunks FIRST.., in order. */
static int lwvm_entry_is(const unsigned char *header, int number, const char *partuuid, uint64_t first, uint64_t chunks,
                         uint64_t chunk)
{
    const unsigned char *raw = header + 0x200 + (number - 1) * 128;
    char text[37];
    lwvm_uuid_text(raw + 16, text);
    return !strcasecmp(text, partuuid) && le64(raw + 40) - le64(raw + 32) == chunks * chunk &&
           lwvm_owns_run(header, number, first, chunks);
}

/* The kernel's partition NUMBER on the disk, where the plan has it. */
static int kernel_has(int number, uint64_t start, uint64_t blocks, unsigned sector)
{
    struct seen found[16];
    int count = kernel_partitions(found, 16);
    for (int i = 0; i < count; i++)
        if (found[i].number == number)
            return found[i].start == start * sector / 512 && found[i].sectors == blocks * sector / 512;
    return 0;
}

/* An entry's name as JSON carries it: UTF-16 code units, little-endian, to UTF-8. */
static void lwvm_name_text(const unsigned char *raw, char out[112])
{
    size_t n = 0;
    for (int i = 0; i < 36; i++) {
        unsigned unit = raw[56 + i * 2] | raw[57 + i * 2] << 8;
        if (!unit)
            break;
        if (unit < 0x80) {
            out[n++] = (char)unit;
        } else if (unit < 0x800) {
            out[n++] = (char)(0xc0 | unit >> 6);
            out[n++] = (char)(0x80 | (unit & 0x3f));
        } else {
            out[n++] = (char)(0xe0 | unit >> 12);
            out[n++] = (char)(0x80 | (unit >> 6 & 0x3f));
            out[n++] = (char)(0x80 | (unit & 0x3f));
        }
    }
    out[n] = 0;
}

/* Whether ERASE names every entry of OLD, each once and as it is: number, identity, kind, name
 * and size in sectors. A host erases nothing it did not show its user. Returns 0, or -1 with why. */
static int lwvm_erases_all(const unsigned char *old, struct json *erase, unsigned sector, char *message, size_t size)
{
    int count = le32(old + 0x28), named[8] = {0};
    if (count < 1 || count > 8) {
        snprintf(message, size, "The LwVM table has %d entries; one to eight are supported", count);
        return -1;
    }
    if (erase->type != J_ARR) {
        snprintf(message, size, "The plan's erase is not a list of partitions");
        return -1;
    }
    for (size_t e = 0; e < erase->count; e++) {
        struct json *item = &erase->items[e];
        long long number, blocks;
        char type[37], identity[37], name[112];
        if (item->type != J_OBJ || jint(item, "number", &number) || jint(item, "blocks", &blocks) ||
            !jstr(item, "partuuid") || !jstr(item, "type") || !jstr(item, "name")) {
            snprintf(message, size, "A partition to erase is incomplete: it has number, partuuid, type, name and blocks");
            return -1;
        }
        if (number < 1 || number > count) {
            snprintf(message, size, "The plan erases entry %lld; the LwVM table has %d", number, count);
            return -1;
        }
        const unsigned char *raw = old + 0x200 + (number - 1) * 128;
        lwvm_uuid_text(raw, type);
        lwvm_uuid_text(raw + 16, identity);
        lwvm_name_text(raw, name);
        if (strcasecmp(identity, jstr(item, "partuuid")) || strcasecmp(type, jstr(item, "type")) ||
            strcmp(name, jstr(item, "name")) || blocks <= 0 ||
            (uint64_t)blocks * sector != le64(raw + 40) - le64(raw + 32)) {
            snprintf(message, size, "Entry %lld to erase is not the inspected one (%s)", number, name);
            return -1;
        }
        if (named[number - 1]) {
            snprintf(message, size, "Entry %lld is named twice in the plan's erase", number);
            return -1;
        }
        named[number - 1] = 1;
    }
    for (int i = 0; i < count; i++)
        if (!named[i]) {
            char name[112];
            lwvm_name_text(old + 0x200 + i * 128, name);
            snprintf(message, size, "The plan's erase leaves out entry %d (%s); a whole-disk plan names every entry "
                     "of the LwVM table", i + 1, name);
            return -1;
        }
    return 0;
}

/* Whether NEXT is the header of a disk that is Linux's alone, for the medium of OLD: the same
 * medium (signature, identity, size and the bytes before the entries), exactly the two entries
 * ROOT (Linux) and BOOT (XBOOTLDR), without attributes, their ranges whole chunks inside the
 * medium and apart, nothing after them, and a map as the kernel's write fence takes it
 * (drivers/mtd/apple-sftl-lwvm.c): chunk 0 the headers' own (0xf000), every chunk of the medium
 * an entry's or free (0xf111), the rest past the medium (0xf3ff). Which chunks each entry owns
 * the caller checks against the plan. Returns 0, or -1 with why. */
static int lwvm_linux_alone(const unsigned char *old, const unsigned char *next, uint64_t media, uint64_t chunk,
                            int root, int boot, char *message, size_t size)
{
    if (memcmp(next, LWVM_MAGIC, 16)) {
        snprintf(message, size, "The new LwVM header is not an LwVM header");
        return -1;
    }
    if (le64(next + 0x20) != media) {
        snprintf(message, size, "The new LwVM header is for a medium of %" PRIu64 " bytes; this one has %" PRIu64,
                 le64(next + 0x20), media);
        return -1;
    }
    if (!lwvm_sound(next)) {
        snprintf(message, size, "The new LwVM header's checksum is wrong");
        return -1;
    }
    if (memcmp(old, next, 0x20) || memcmp(old + 0x30, next + 0x30, 0x200 - 0x30)) {
        snprintf(message, size, "The new LwVM header changes the medium's identity or its bytes before the entries");
        return -1;
    }
    int count = le32(next + 0x28);
    if (count != 2 || root + boot != 3 || (root != 1 && root != 2)) {
        snprintf(message, size, "The new LwVM header has %d entries; a whole-disk plan has two, the root and the boot "
                 "partition, as entries 1 and 2", count);
        return -1;
    }
    for (int number = 1; number <= 2; number++) {
        const unsigned char *raw = next + 0x200 + (number - 1) * 128;
        char type[37];
        lwvm_uuid_text(raw, type);
        if (strcasecmp(type, number == root ? LINUX_DATA : XBOOTLDR)) {
            snprintf(message, size, "Entry %d of the new LwVM header is not the plan's %s: its kind is %s", number,
                     number == root ? "root, a Linux partition" : "boot partition, XBOOTLDR", type);
            return -1;
        }
        uint64_t begin = le64(raw + 32), end = le64(raw + 40);
        if (le64(raw + 48) || begin < LWVM_HEADER || begin % LWVM_HEADER || end <= begin || end > media ||
            (end - begin) % chunk) {
            snprintf(message, size, "Entry %d of the new LwVM header has attributes or a range that is not whole "
                     "chunks inside the medium", number);
            return -1;
        }
    }
    if (le64(next + 0x200 + 32) < le64(next + 0x280 + 40) && le64(next + 0x280 + 32) < le64(next + 0x200 + 40)) {
        snprintf(message, size, "The entries of the new LwVM header overlap");
        return -1;
    }
    for (size_t i = 0x200 + 2 * 128; i < 0x800; i++)
        if (next[i]) {
            snprintf(message, size, "The new LwVM header carries bytes after its two entries");
            return -1;
        }
    for (int physical = 0; physical < 1024; physical++) {
        unsigned word = next[0x800 + physical * 2] | next[0x801 + physical * 2] << 8;
        if (!physical ? word != 0xf000
                      : word >> 12 == 0xf ? word != ((uint64_t)physical < media / chunk ? LWVM_FREE : 0xf3ff)
                                          : (int)(word >> 12) >= count || (uint64_t)physical >= media / chunk) {
            snprintf(message, size, !physical ? "The new LwVM header gives chunk 0, the headers' own, away"
                                              : "The new LwVM header's chunk map is wrong at chunk %d", physical);
            return -1;
        }
    }
    return 0;
}

/* Whether the pair on the disk is a whole-disk plan's header write, stopped between the copies:
 * one copy is the plan's new header, the other the table the plan was made against (its
 * table_sha256). L then has that old table, and the plan is checked against it and carried out
 * like any other: both copies are written again. */
static int lwvm_interrupted(int fd, struct json *p, struct lwvm *l)
{
    struct json *disk = jobj(p, "disk"), *erase = jget(p, "erase");
    unsigned char copies[2][LWVM_HEADER], next[LWVM_HEADER];
    const char *sha = disk ? jstr(disk, "table_sha256") : NULL;
    if (!l->sector || !l->chunk || !erase || erase->type == J_NULL || !sha ||
        hex_bytes(jstr(disk, "header"), next, LWVM_HEADER) ||
        read_exact_at(fd, copies[0], LWVM_HEADER, 0) || read_exact_at(fd, copies[1], LWVM_HEADER, l->chunk - LWVM_HEADER))
        return 0;
    for (int old = 0; old < 2; old++) {
        struct sha h;
        sha_init(&h);
        sha_update(&h, copies[old], LWVM_HEADER);
        sha_hex(&h, l->sha);
        if (strcmp(l->sha, sha) || memcmp(copies[!old], next, LWVM_HEADER) || !lwvm_sound(copies[old]) ||
            le64(copies[old] + 0x20) != l->media)
            continue;
        memcpy(l->header, copies[old], LWVM_HEADER);
        return 1;
    }
    return 0;
}

/* Whether the kernel takes a write to the first sector of the partition at START: it is read and
 * written back as it is. The SFTL driver refuses a write to a chunk that an iOS partition owned
 * when the kernel started, unless it opens its write fence for a table that is Linux's alone.
 * Tests say no with a file DIR/fence-closed. */
static int lwvm_writable(int fd, uint64_t start, unsigned sector)
{
    if (cfg.test) {
        char path[400];
        join(path, sizeof(path), cfg.dir, "fence-closed");
        if (!access(path, F_OK))
            return 0;
    }
    unsigned char *page = malloc(sector);
    int fine = page && !read_exact_at(fd, page, sector, start) && !write_exact_at(fd, page, sector, start) && !fsync(fd);
    free(page);
    return fine;
}

/* Plan on an LwVM disk. The root goes into a Linux partition that is there, in one piece or
 * scattered (root.scattered: on the kernel's view disk, where the plan has it), or into a new
 * entry; a boot partition, where the plan has one, is there or is a new entry too, always in one
 * piece. New entries come as the whole new header (disk.header), computed by the host, which this
 * takes only if it adds entries over free chunks, or splits the root as lwvm_splits_tail says,
 * and changes nothing else. A plan whose erase names every entry takes the whole disk: its header
 * has the root and the boot partition alone (lwvm_erases_all, lwvm_linux_alone), and after the
 * write the kernel has to take writes to both. The copy at the end of the first chunk is
 * written first, then the primary, each read back. Stopped between the two, the copies disagree
 * and the disk is refused until someone looks; a whole-disk plan sent again completes its own
 * write (lwvm_interrupted). */
static void do_plan_lwvm(int fd, struct json *p, const char *text, size_t size)
{
    char message[300];
    const char *code = NULL;
    struct lwvm l;
    long long value, root_number = 0, root_start = 0, root_blocks = 0, boot_number = 0, boot_start = 0, boot_blocks = 0;
    struct json *disk = jobj(p, "disk"), *root = jobj(p, "root"), *boot = jobj(p, "boot");
    int root_create, root_split, root_scattered, root_view = 0, boot_create = 0;
    uint32_t volume_id = 0;
    unsigned char next[LWVM_HEADER], back[LWVM_HEADER], guid[16];
    int had = 0, have = 0, erase_all;
#define STOP(c, ...) do { snprintf(message, sizeof(message), __VA_ARGS__); code = c; goto out; } while (0)
    if (read_lwvm(fd, &l, message, sizeof(message))) {
        if (!lwvm_interrupted(fd, p, &l)) {
            code = "disk";
            goto out;
        }
        mark("the LwVM header copies disagree as this plan's interrupted write left them; completing it");
    }
    if (jint(p, "version", &value) || value != 2 || !disk || !jstr(disk, "table") || strcmp(jstr(disk, "table"), "lwvm"))
        STOP("plan-version", "The disk is an LwVM disk; the plan is not for one");
    if (!jstr(disk, "table_sha256") || strcmp(jstr(disk, "table_sha256"), l.sha) || jint(disk, "sector", &value) ||
        value != l.sector)
        STOP("layout-changed", "The partition table changed since it was inspected; inspect again");
    if (!jstr(disk, "path") || strcmp(jstr(disk, "path"), cfg.disk))
        STOP("plan-mismatch", "The plan is for another disk");
    if (jget(p, "remove") && jget(p, "remove")->type != J_NULL)
        STOP("plan-mismatch", "On an LwVM disk no partition is removed");
    erase_all = jget(p, "erase") && jget(p, "erase")->type != J_NULL;
    if (erase_all && lwvm_erases_all(l.header, jget(p, "erase"), l.sector, message, sizeof(message))) {
        code = "plan-mismatch";
        goto out;
    }
    if (!root || jint(root, "number", &root_number) || jint(root, "start", &root_start) || jint(root, "blocks", &root_blocks) ||
        root_number < 1 || root_number > 8 || root_start <= 0 || root_blocks <= 0 || guid_bytes(jstr(root, "partuuid"), guid) ||
        guid_bytes(jstr(root, "fs_uuid"), guid) || !text_ok(jstr(root, "label"), 16))
        STOP("plan-mismatch", "The plan's root is incomplete");
    root_create = jget(root, "create") && jget(root, "create")->type == J_BOOL && jget(root, "create")->boolean;
    root_split = jget(root, "split") && jget(root, "split")->type == J_BOOL && jget(root, "split")->boolean;
    root_scattered = jget(root, "scattered") && jget(root, "scattered")->type == J_BOOL &&
                     jget(root, "scattered")->boolean;
    if (root_create && root_scattered)
        STOP("plan-mismatch", "A new LwVM entry lies in one piece");
    if (boot) {
        boot_create = jget(boot, "create") && jget(boot, "create")->type == J_BOOL && jget(boot, "create")->boolean;
        const char *volume = jstr(boot, "fs_uuid");
        char *end = NULL;
        if (jint(boot, "number", &boot_number) || jint(boot, "start", &boot_start) || jint(boot, "blocks", &boot_blocks) ||
            boot_number < 1 || boot_number > 8 || boot_number == root_number || boot_start <= 0 || boot_blocks <= 0 ||
            guid_bytes(jstr(boot, "partuuid"), guid))
            STOP("plan-mismatch", "The plan's boot partition is incomplete");
        if (boot_create) {
            if (!volume || strlen(volume) != 8)
                STOP("plan-mismatch", "The plan's boot partition is incomplete");
            volume_id = strtoul(volume, &end, 16);
            struct region regions[6];
            if (*end || fat32_regions(boot_blocks, l.sector, 0, regions))
                STOP("plan-mismatch", "The boot partition is too small for FAT32");
            free(regions[0].data); free(regions[1].data); free(regions[4].data);
        }
    }
    struct json *image = jobj(p, "image"), *map = jobj(image, "map"), *layer = jobj(p, "layer");
    struct json *files[3] = {layer, jobj(p, "firmware"), jobj(p, "kernel_package")};
    if (!image || jint(image, "bytes", &value) || value <= 0 || !sha_text(jstr(image, "sha256")) || !map ||
        jint(map, "block_size", &value) || value != 4096 || !jget(map, "ranges") || jget(map, "ranges")->type != J_ARR ||
        !layer || !jobj(p, "entry"))
        STOP("plan-mismatch", "The plan's image, layer or boot entry is incomplete");
    if (jget(p, "finish") && jget(p, "finish")->type != J_NULL && (!jstr(p, "finish") || strcmp(jstr(p, "finish"), "own")))
        STOP("plan-mismatch", "The plan's finish is not \"own\"");
    for (int i = 0; i < 3; i++)
        if (files[i] && (!staged_name(jstr(files[i], "path")) || jint(files[i], "bytes", &value) || value < 0 ||
                         !sha_text(jstr(files[i], "sha256"))))
            STOP("plan-mismatch", "Every file the plan names must be a staged file, /run/orchard/NAME, with its bytes and sha256");

    memcpy(next, l.header, LWVM_HEADER);
    had = have = le32(l.header + 0x28);
    /* The root's size as the kernel shows it now: a split root still has its old end. */
    long long root_now = root_blocks;
    if (root_split) {
        if (root_create || !boot || !boot_create || root_number != had)
            STOP("plan-mismatch", "A split takes the boot partition from the tail of the last entry, the root");
        root_now = (long long)((le64(l.header + 0x200 + (root_number - 1) * 128 + 40) -
                                le64(l.header + 0x200 + (root_number - 1) * 128 + 32)) / l.sector);
    }
    if (erase_all) {
        /* The new header, which has the root and the boot partition alone, over chunks in one piece each. */
        if (!root_create || !boot || !boot_create || root_split)
            STOP("plan-mismatch", "A whole-disk plan creates the root and the boot partition");
        if (hex_bytes(jstr(disk, "header"), next, LWVM_HEADER))
            STOP("plan-mismatch", "A whole-disk plan carries the new LwVM header, 8192 hex digits");
        if (lwvm_linux_alone(l.header, next, l.media, l.chunk, root_number, boot_number, message, sizeof(message))) {
            code = "plan-mismatch";
            goto out;
        }
        had = le32(l.header + 0x28);
        have = 2;
        for (int k = 0; k < 2; k++) {
            long long number = k ? boot_number : root_number, start = k ? boot_start : root_start,
                      blocks = k ? boot_blocks : root_blocks;
            if ((start * l.sector) % l.chunk || (blocks * l.sector) % l.chunk ||
                !lwvm_entry_is(next, number, jstr(k ? boot : root, "partuuid"), start * l.sector / l.chunk,
                               blocks * l.sector / l.chunk, l.chunk))
                STOP("plan-mismatch", "Entry %lld of the new LwVM header is not the plan's %s: its identity, size or "
                     "chunks differ", number, k ? "boot partition" : "root");
        }
    } else if (root_create || boot_create) {
        /* The new header, which may only add the planned entries over free chunks, or split the
         * root's tail off into the boot partition. */
        if (hex_bytes(jstr(disk, "header"), next, LWVM_HEADER) || le64(next + 0x20) != l.media ||
            (root_split ? (boot_start * l.sector) % l.chunk ||
                          !lwvm_splits_tail(l.header, next, root_number, root_blocks, boot_start * l.sector / l.chunk,
                                            l.sector, l.chunk, &had, &have)
                        : !lwvm_only_adds(l.header, next, &had, &have) || have != had + root_create + boot_create))
            STOP("plan-mismatch", root_split ? "The new LwVM header does more than split the root's tail into the boot partition"
                                             : "The new LwVM header does more than add the planned entries over free space");
        for (int k = 0; k < 2; k++) {
            long long number = k ? boot_number : root_number, start = k ? boot_start : root_start,
                      blocks = k ? boot_blocks : root_blocks;
            if (!(k ? boot_create : root_create))
                continue;
            if (number <= had || number > have || (start * l.sector) % l.chunk || (blocks * l.sector) % l.chunk ||
                !lwvm_entry_is(next, number, jstr(k ? boot : root, "partuuid"), start * l.sector / l.chunk,
                               blocks * l.sector / l.chunk, l.chunk))
                STOP("plan-mismatch", "A new LwVM entry is not as planned");
        }
    }
    /* The root lies where the plan has it in the table as it will be: on the disk, or on the view
     * disk when its chunks are scattered. */
    {
        uint64_t start, bytes;
        if (lwvm_place(next, l.chunk, root_number, &root_view, &start, &bytes) || root_view != root_scattered ||
            start != (uint64_t)root_start * l.sector || bytes != (uint64_t)root_blocks * l.sector)
            STOP("plan-mismatch", "The plan's root is not where the LwVM table puts it");
    }
    /* What is reused has to be the kernel's partition where the table has it, an entry of its kind;
     * a boot partition in one piece, which m1n1 reads. */
    for (int k = 0; k < 2; k++) {
        long long number = k ? boot_number : root_number;
        int view = 0;
        if ((k && !boot) || (k ? boot_create : root_create))
            continue;
        char type[37], identity[37];
        lwvm_uuid_text(l.header + 0x200 + (number - 1) * 128, type);
        lwvm_uuid_text(l.header + 0x200 + (number - 1) * 128 + 16, identity);
        if (number > had || strcasecmp(identity, jstr(k ? boot : root, "partuuid")) ||
            strcasecmp(type, k ? XBOOTLDR : LINUX_DATA) || le64(l.header + 0x200 + (number - 1) * 128 + 48) ||
            !kernel_shows(l.header, l.chunk, number, k ? boot_blocks : root_now, l.sector, &view) ||
            (k && (view || !kernel_has(number, boot_start, boot_blocks, l.sector))))
            STOP("plan-mismatch", k ? "The boot partition to reuse is not the inspected one"
                                    : "The partition to replace is not the inspected Linux partition");
    }
    if (root_create || boot_create) {
        const uint64_t places[2] = {l.chunk - LWVM_HEADER, 0};
        for (int k = 0; k < 2; k++) {
            if (write_exact_at(fd, next, LWVM_HEADER, places[k]) || fsync(fd) ||
                read_exact_at(fd, back, LWVM_HEADER, places[k]) || memcmp(back, next, LWVM_HEADER)) {
                snprintf(message, sizeof(message), "The LwVM header %s reads back differently or was not written; "
                         "the table is in an uncertain state", k ? "primary" : "copy");
                code = "disk";
                fail("disk", "%s", message);    /* only a fresh start and a look at the disk are safe */
                goto out;
            }
        }
        mark("partition table written");
        if (!cfg.test || erase_all) {
            int created[2], wanted = 0;
            if (root_create)
                created[wanted++] = root_number;
            if (boot_create)
                created[wanted++] = boot_number;
            /* A re-read right after the write can be refused while the disk settles, so keep asking.
             * The view disk reads the new table too: a split changes a scattered root there. */
            char view_disk[310];
            int view = 0;
            snprintf(view_disk, sizeof(view_disk), "%slwvm", cfg.disk);
            for (int tries = 0; tries < (cfg.test ? 0 : 150) && (!all_nodes(created, wanted) ||
                                                ((root_create || root_split) &&
                                                 !kernel_shows(next, l.chunk, root_number, root_blocks, l.sector, &view)) ||
                                                (erase_all && kernel_partitions_of(0, (struct seen[16]){{0}}, 16) != 2));
                 tries++) {
#ifdef BLKRRPART
                ioctl(fd, BLKRRPART);
                int other = open(view_disk, O_RDONLY | O_CLOEXEC);
                if (other >= 0) {
                    ioctl(other, BLKRRPART);
                    close(other);
                }
#endif
                usleep(100000);
            }
            if (!all_nodes(created, wanted) ||
                ((root_create || root_split) && !kernel_shows(next, l.chunk, root_number, root_blocks, l.sector, &view)) ||
                (boot_create && !kernel_has(boot_number, boot_start, boot_blocks, l.sector)) ||
                (erase_all && (kernel_partitions_of(0, (struct seen[16]){{0}}, 16) != 2 ||
                               kernel_partitions_of(1, (struct seen[16]){{0}}, 16) != 0))) {
                snprintf(message, sizeof(message), "The kernel does not show the new partitions where they were planned");
                code = "disk";
                fail("disk", "%s", message);
                goto out;
            }
            if (erase_all && (!lwvm_writable(fd, root_start * l.sector, l.sector) ||
                              !lwvm_writable(fd, boot_start * l.sector, l.sector))) {
                snprintf(message, sizeof(message), "The new partition table is written and iOS is erased, but this "
                         "kernel keeps iOS's part of the disk read-only until a restart; restart the device and run "
                         "the install again");
                code = "disk";
                fail("disk", "%s", message);
                goto out;
            }
        }
    }
    if (boot_create) {
        struct region regions[6];
        fat32_regions(boot_blocks, l.sector, volume_id, regions);
        int bad = 0;
        for (int i = 0; i < 6; i++)
            bad = bad || write_exact_at(fd, regions[i].data, regions[i].size, boot_start * l.sector + regions[i].offset);
        if (!bad) {
            /* the root cluster, one sector after the FATs, is empty */
            unsigned char *zero = calloc(1, l.sector);
            bad = write_exact_at(fd, zero, l.sector, boot_start * l.sector + regions[5].offset + regions[5].size);
            free(zero);
        }
        bad = bad || fsync(fd);
        free(regions[0].data); free(regions[1].data); free(regions[4].data);
        if (bad) {
            snprintf(message, sizeof(message), "Writing the boot filesystem failed: %s", strerror(errno));
            code = "disk";
            fail("disk", "%s", message);
            goto out;
        }
    }
    {
        /* plan.json is the plan as sent, with every entry's identity (`present`) added. */
        struct buf saved = {0};
        size_t end = size;
        while (end && text[end - 1] != '}')
            end--;
        add(&saved, text, end - 1);
        add_text(&saved, ", \"present\": [");
        for (int i = 0; i < have; i++) {
            char identity[37];
            lwvm_uuid_text(next + 0x200 + i * 128 + 16, identity);
            addf(&saved, "%s\"%s\"", i ? ", " : "", identity);
        }
        add_text(&saved, "]}\n");
        if (write_private("plan.json", saved.data, saved.size)) {
            snprintf(message, sizeof(message), "Keeping the plan failed: %s", strerror(errno));
            code = "disk";
            fail("disk", "%s", message);
        } else {
            json_free(&plan);
            if (json_parse(saved.data, saved.size, &plan))
                die("plan.json");
            have_plan = 1;
        }
        free(saved.data);
    }
#undef STOP
out:
    if (code) {
        answer_error(code, message);
        return;
    }
    node_path_of(root_view, root_node, sizeof(root_node), root_number);
    boot_node[0] = 0;
    if (boot)
        node_path(boot_node, sizeof(boot_node), boot_number);
    set_phase(PLANNED);
    mark("planned");
    char ok[700];
    snprintf(ok, sizeof(ok), "{\"root\": \"%s\", \"boot\": \"%s\"}", root_node, boot_node);
    answer_ok(ok);
}

static void do_plan(const char *text, size_t size)
{
    char message[300];
    struct json p;
    if (json_parse(text, size, &p) || p.type != J_OBJ) {
        json_free(&p);
        answer_error("protocol", "The plan is not a JSON object");
        return;
    }
    int fd = open_disk(O_RDWR, message, sizeof(message));
    if (fd < 0) {
        json_free(&p);
        answer_error("disk", message);
        return;
    }
    if (is_lwvm(fd)) {
        do_plan_lwvm(fd, &p, text, size);
        close(fd);
        json_free(&p);
        return;
    }
    struct gpt g;
    struct planned pl;
    const char *code = read_gpt(fd, &g, message, sizeof(message)) ? "disk" : check_plan(&p, &g, &pl, message, sizeof(message));
    struct buf present = {0};
    if (!code && pl.root_in_place) {
        code = in_place(&g, &pl, &present, message, sizeof(message));
    } else if (!code) {
        code = write_partitions(fd, &g, &pl, &present, message, sizeof(message));
        if (code && !strcmp(code, "disk")) {
            fail("disk", "%s", message);    /* the table may be half written: only a fresh start is safe */
        }
    }
    if (!code && pl.boot_create) {
        struct region regions[6];
        fat32_regions(pl.boot_blocks, g.sector, pl.volume_id, regions);
        int bad = 0;
        for (int i = 0; i < 6; i++)
            bad = bad || write_exact_at(fd, regions[i].data, regions[i].size, pl.boot_start * g.sector + regions[i].offset);
        if (!bad) {
            /* the root cluster, one sector after the FATs, is empty */
            unsigned char *zero = calloc(1, g.sector);
            bad = write_exact_at(fd, zero, g.sector, pl.boot_start * g.sector + regions[5].offset + regions[5].size);
            free(zero);
        }
        bad = bad || fsync(fd);
        free(regions[0].data); free(regions[1].data); free(regions[4].data);
        if (bad) {
            code = "disk";
            snprintf(message, sizeof(message), "Writing the boot filesystem failed: %s", strerror(errno));
            fail("disk", "%s", message);
        }
    }
    if (!code) {
        /* plan.json is the plan as sent, with the partitions that stay (`present`) added. */
        size_t end = size;
        while (end && text[end - 1] != '}')
            end--;
        struct buf saved = {0};
        add(&saved, text, end - 1);
        add_text(&saved, ", \"present\": ");
        add(&saved, present.data, present.size);
        add_text(&saved, "}\n");
        if (write_private("plan.json", saved.data, saved.size)) {
            code = "disk";
            snprintf(message, sizeof(message), "Keeping the plan failed: %s", strerror(errno));
            fail("disk", "%s", message);
        } else {
            json_free(&plan);
            if (json_parse(saved.data, saved.size, &plan))
                die("plan.json");
            have_plan = 1;
        }
        free(saved.data);
    }
    gpt_free(&g);
    close(fd);
    json_free(&p);
    free(present.data);
    if (code) {
        answer_error(code, message);
        return;
    }
    set_phase(PLANNED);
    mark("planned");
    char ok[700];
    snprintf(ok, sizeof(ok), "{\"root\": \"%s\", \"boot\": \"%s\"}", root_node, boot_node);
    answer_ok(ok);
}

/* --- transfers: Put and Stream -------------------------------------------------------------- */

#ifndef STREAM_SILENCE_SECONDS
#define STREAM_SILENCE_SECONDS 180
#endif

/* The link, heartbeat and child watcher serialize transfer changes, including cuts. */
static pthread_mutex_t transfer_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t writer_done = PTHREAD_COND_INITIALIZER;
static struct {
    int kind;                 /* 0, PUT or STREAM */
    uint64_t bytes, received, reported;
    char sha[65], name[MAX_NAME + 1];
    struct sha ctx;
    int fd;                   /* the .part file, or the writer's stdin */
    pid_t writer;
    int writer_status, cutting;
    double last_data;         /* monotonic time of Stream or its most recent Data */
    const char *code;         /* set once the transfer has failed; the rest is read and dropped */
    char message[200];
} transfer;

static void finish_put(void);

static void start_put(struct json *request)
{
    long long bytes;
    const char *name = jstr(request, "name"), *sha = jstr(request, "sha256");
    enum phase p = current_phase();
    if (p != READY && p != PLANNED) {
        answer_error("bad-state", "Put is allowed when ready or planned");
        return;
    }
    if (!name || !plain_name(name)) {
        answer_error("bad-name", "A staged file needs a plain name: letters, digits, '.', '-', '_'");
        return;
    }
    if (jint(request, "bytes", &bytes) || bytes < 0 || !sha_text(sha)) {
        answer_error("protocol", "Put needs bytes and a lowercase hex sha256");
        return;
    }
    struct statvfs fs;
    if (!statvfs(cfg.run, &fs) && (uint64_t)bytes + (8u << 20) > (uint64_t)fs.f_bavail * fs.f_frsize) {
        answer_error("too-large", "The file does not fit in the device's memory");
        return;
    }
    char path[300], part[310];
    join(path, sizeof(path), cfg.run, name);
    snprintf(part, sizeof(part), "%s.part", path);
    unlink(part);
    int fd = open(part, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0) {
        answer_error("disk", strerror(errno));
        return;
    }
    fchmod(fd, 0600);
    memset(&transfer, 0, sizeof(transfer));
    transfer.kind = PUT;
    transfer.fd = fd;
    transfer.bytes = bytes;
    snprintf(transfer.sha, sizeof(transfer.sha), "%s", sha);
    snprintf(transfer.name, sizeof(transfer.name), "%s", name);
    sha_init(&transfer.ctx);
    answer_ok("{}");
    if (!bytes)
        finish_put();
}

static void finish_put(void)
{
    char hex[65], path[300], part[310];
    sha_hex(&transfer.ctx, hex);
    join(path, sizeof(path), cfg.run, transfer.name);
    snprintf(part, sizeof(part), "%s.part", path);
    int bad = close(transfer.fd);
    transfer.kind = 0;
    if (transfer.code || bad) {
        unlink(part);
        answer_error(transfer.code ? transfer.code : "too-large", transfer.code ? transfer.message : "Writing the file failed");
        return;
    }
    if (strcmp(hex, transfer.sha)) {
        unlink(part);
        answer_error("sha-mismatch", "The file's bytes don't match its sha256");
        return;
    }
    if (rename(part, path)) {
        unlink(part);
        answer_error("disk", strerror(errno));
        return;
    }
    pthread_mutex_lock(&state_lock);
    int known = 0;
    for (int i = 0; i < staged_count; i++)
        known |= !strcmp(staged[i], transfer.name);
    if (!known && staged_count < MAX_STAGED)
        snprintf(staged[staged_count++], MAX_NAME + 1, "%s", transfer.name);
    pthread_mutex_unlock(&state_lock);
    struct buf b = {0};
    add_text(&b, "{\"name\": ");
    add_string(&b, transfer.name);
    addf(&b, ", \"bytes\": %" PRIu64 "}", transfer.bytes);
    send_message(OK, &b, 0);
    free(b.data);
}

/* The plan's image map (root.map.json's content) as orchard-write's "START COUNT" lines, as
 * service.py makes them; the ranges must be in order and fit in the root partition. */
static const char *write_map(struct json *map, char *message, size_t size)
{
    long long root_blocks, sector;
    struct json *ranges = jget(map, "ranges");
    if (jint(jobj(&plan, "root"), "blocks", &root_blocks) || root_blocks <= 0 ||
        jint(jobj(&plan, "disk"), "sector", &sector) || sector <= 0 ||
        (uint64_t)root_blocks > UINT64_MAX / (uint64_t)sector) {
        snprintf(message, size, "The planned root range overflows");
        return "plan-mismatch";
    }
    uint64_t end = 0, limit = (uint64_t)root_blocks * (uint64_t)sector / 4096;
    struct buf text = {0};
    add_text(&text, "");
    for (size_t i = 0; i < ranges->count; i++) {
        struct json *r = &ranges->items[i];
        if (r->type != J_ARR || r->count != 2 || r->items[0].type != J_NUM || !r->items[0].integral ||
            r->items[1].type != J_NUM || !r->items[1].integral || r->items[0].integer < 0 ||
            r->items[1].integer <= 0 || (uint64_t)r->items[0].integer < end) {
            free(text.data);
            snprintf(message, size, "The image map's ranges are out of order");
            return "plan-mismatch";
        }
        uint64_t start = r->items[0].integer, count = r->items[1].integer;
        if (start > limit || count > limit - start) {
            free(text.data);
            snprintf(message, size, "The image does not fit in the root partition");
            return "too-large";
        }
        end = start + count;
        addf(&text, "%lld %lld\n", r->items[0].integer, r->items[1].integer);
    }
    int bad = write_private("root.map", text.data, text.size);
    free(text.data);
    if (bad) {
        snprintf(message, size, "Keeping the map failed");
        return "disk";
    }
    return NULL;
}

static void writer_failed(void)
{
    char log[300], message[sizeof(error_message)];
    struct buf b = {0};
    const char *line = NULL;
    join(log, sizeof(log), cfg.run, "write.log");
    if (!read_file(log, &b, 1 << 20) && b.size) {
        while (b.size && (b.data[b.size - 1] == '\n' || b.data[b.size - 1] == '\r'))
            b.data[--b.size] = 0;
        line = strrchr(b.data, '\n');
        line = line ? line + 1 : b.data;
    }
    snprintf(message, sizeof(message), "Writing the image failed%s%s", line && *line ? ": " : "", line ? line : "");
    free(b.data);
    answer_error("disk", message);
    fail("disk", "%s", message);
}

static void clear_stream(void)
{
    transfer.kind = 0;
    pthread_mutex_lock(&state_lock);
    streaming = 0;
    pthread_mutex_unlock(&state_lock);
}

static int reap_writer(pid_t pid)
{
    int status;
    pid_t r;
    do {
        r = waitpid(pid, &status, 0);
    } while (r < 0 && errno == EINTR);
    return r == pid && WIFEXITED(status) ? WEXITSTATUS(status) : 128;
}

static void stream_incomplete(void);

/* Notice the exit even while the link thread is blocked reading from an idle host.
 * Keep the PID reserved until we hold the lock: a concurrent cut may still signal it. */
static void *watch_writer(void *arg)
{
    pid_t pid = (intptr_t)arg;
    siginfo_t info;
    while (waitid(P_PID, pid, &info, WEXITED | WNOWAIT) < 0 && errno == EINTR)
        ;
    pthread_mutex_lock(&transfer_lock);
    transfer.writer_status = reap_writer(pid);
    transfer.writer = 0;
    if (transfer.fd >= 0) {
        close(transfer.fd);
        transfer.fd = -1;
        clear_stream();
        if (transfer.cutting) {
            stream_incomplete();
            transfer.cutting = 0;
        } else {
            writer_failed();
        }
    }
    pthread_cond_signal(&writer_done);
    pthread_mutex_unlock(&transfer_lock);
    return NULL;
}

/* The checks a Stream and a Prewritten share: the phase, the plan's image and every staged file.
 * Answers and returns nonzero when one fails. */
static int before_image(struct json *request, const char *what, const char *mismatch)
{
    long long bytes, planned_bytes;
    char message[300];
    const char *sha = jstr(request, "sha256");
    enum phase p = current_phase();
    if (p != PLANNED && p != STREAM_INCOMPLETE) {
        snprintf(message, sizeof(message), "%s is allowed when planned or stream-incomplete", what);
        answer_error("bad-state", message);
        return 1;
    }
    struct json *image = jobj(&plan, "image");
    if (jint(request, "bytes", &bytes) || !sha_text(sha)) {
        snprintf(message, sizeof(message), "%s needs bytes and a lowercase hex sha256", what);
        answer_error("protocol", message);
        return 1;
    }
    if (jint(image, "bytes", &planned_bytes) || bytes != planned_bytes || strcmp(sha, jstr(image, "sha256"))) {
        answer_error("plan-mismatch", mismatch);
        return 1;
    }
    struct json *files[3] = {jobj(&plan, "layer"), jobj(&plan, "firmware"), jobj(&plan, "kernel_package")};
    for (int i = 0; i < 3; i++)
        if (files[i] && !exists(cfg.run, staged_name(jstr(files[i], "path")))) {
            snprintf(message, sizeof(message), "%s is not staged", staged_name(jstr(files[i], "path")));
            answer_error("missing-file", message);
            return 1;
        }
    if (jobj(&plan, "account") && !exists(cfg.run, "secrets.json")) {
        answer_error("missing-file", "secrets.json is not staged; the plan has an account");
        return 1;
    }
    return 0;
}

/* Prewritten: an install into a disk file on the computer (the plan's disk_file), whose root image the
 * computer wrote into the file itself, at the plan's root partition, after the plan (which wrote and
 * synced the table and the boot filesystem and never touches the root). What this system may hold of
 * the disk in its caches is dropped, then the install finishes as after a verified stream. */
static void *finish_worker(void *unused);

static void prewritten(struct json *request)
{
    if (have_plan && !jobj(&plan, "disk_file")) {
        answer_error("bad-state", "Prewritten is only for an install into a disk file on the computer");
        return;
    }
    if (before_image(request, "Prewritten", "The prewritten image is not the plan's image"))
        return;
    if (!cfg.test) {
        /* The whole disk and each of its partitions keep a cache of their own. */
        const char *name = strrchr(cfg.disk, '/') ? strrchr(cfg.disk, '/') + 1 : cfg.disk;
        char node[300];
        snprintf(node, sizeof(node), "%s", cfg.disk);
        int fd = open(node, O_RDONLY | O_CLOEXEC);
        if (fd < 0 || ioctl(fd, BLKFLSBUF, 0)) {
            answer_error("disk", strerror(errno));
            if (fd >= 0)
                close(fd);
            return;
        }
        close(fd);
        DIR *dir = opendir("/dev");
        for (struct dirent *e; dir && (e = readdir(dir));) {
            size_t n = strlen(name);
            if (strncmp(e->d_name, name, n) || e->d_name[n] != 'p')
                continue;
            snprintf(node, sizeof(node), "/dev/%.200s", e->d_name);
            if ((fd = open(node, O_RDONLY | O_CLOEXEC)) >= 0) {
                (void)ioctl(fd, BLKFLSBUF, 0);
                close(fd);
            }
        }
        if (dir)
            closedir(dir);
    }
    long long bytes = 0;
    (void)jint(request, "bytes", &bytes);
    set_phase(FINISHING);
    mark("image prewritten");
    struct buf b = {0};
    addf(&b, "{\"bytes\": %lld, \"sha256\": \"%s\"}", bytes, jstr(request, "sha256"));
    send_message(OK, &b, 0);
    free(b.data);
    pthread_t thread;
    if (pthread_create(&thread, NULL, finish_worker, NULL))
        fail("finish", "The finishing step could not start");
    else
        pthread_detach(thread);
}

static void start_stream(struct json *request)
{
    long long bytes;
    char message[300];
    const char *sha = jstr(request, "sha256");
    if (before_image(request, "Stream", "The stream is not the plan's image"))
        return;
    struct json *image = jobj(&plan, "image");
    (void)jint(request, "bytes", &bytes);
    const char *code = write_map(jobj(image, "map"), message, sizeof(message));
    if (code) {
        answer_error(code, message);
        return;
    }
    char program[300], map[300], log[300], count[32];
    join(program, sizeof(program), cfg.tools, "orchard-write");
    join(map, sizeof(map), cfg.run, "root.map");
    join(log, sizeof(log), cfg.run, "write.log");
    snprintf(count, sizeof(count), "%lld", bytes);
    int pipefd[2];
    if (pipe(pipefd)) {
        answer_error("disk", strerror(errno));
        return;
    }
#ifdef F_SETPIPE_SZ
    fcntl(pipefd[1], F_SETPIPE_SZ, 1 << 20);
#endif
    int out = open(log, O_WRONLY | O_CREAT | O_TRUNC | O_CLOEXEC, 0600);
    if (out < 0) {
        answer_error("disk", strerror(errno));
        close(pipefd[0]);
        close(pipefd[1]);
        return;
    }
    /* A first stream writes every block. Comparing first (--resume) pays a read of the whole
     * partition and writes in short runs: only worth it when the same image is sent again after
     * a cut, onto what the cut attempt already wrote. */
    char *resume[] = {program, "--resume", root_node, map, count, (char *)sha, NULL};
    char *plain[] = {program, root_node, map, count, (char *)sha, NULL};
    char **args = current_phase() == STREAM_INCOMPLETE ? resume : plain;
    pid_t pid = fork();
    if (pid == 0) {
        dup2(pipefd[0], 0);
        dup2(out, 1);
        dup2(out, 2);
        close(pipefd[1]);
        execv(program, args);
        perror("orchard-write");
        _exit(127);
    }
    int fork_error = errno;
    close(out);
    close(pipefd[0]);
    if (pid < 0) {
        close(pipefd[1]);
        answer_error("disk", strerror(fork_error));
        return;
    }
    pthread_t watcher;
    int err = pthread_create(&watcher, NULL, watch_writer, (void *)(intptr_t)pid);
    if (err) {
        close(pipefd[1]);
        reap_writer(pid);
        answer_error("disk", strerror(err));
        return;
    }
    pthread_detach(watcher);
    fcntl(pipefd[1], F_SETFD, FD_CLOEXEC);
    memset(&transfer, 0, sizeof(transfer));
    transfer.kind = STREAM;
    transfer.last_data = monotonic_seconds();
    transfer.fd = pipefd[1];
    transfer.writer = pid;
    transfer.bytes = bytes;
    snprintf(transfer.sha, sizeof(transfer.sha), "%s", sha);
    sha_init(&transfer.ctx);
    pthread_mutex_lock(&state_lock);
    streaming = 1;
    stream_written = 0;
    stream_bytes = bytes;
    pthread_mutex_unlock(&state_lock);
    mark("stream started");
    answer_ok("{}");
}

static int wait_writer(void)
{
    close(transfer.fd);
    transfer.fd = -1;
    while (transfer.writer)
        pthread_cond_wait(&writer_done, &transfer_lock);
    clear_stream();
    return transfer.writer_status;
}

static void stream_incomplete(void)
{
    set_phase(STREAM_INCOMPLETE);
    mark("stream cut off");
}

static void *finish_worker(void *unused);

/* The writer's own result, its last line in write.log, as ", \"writer\": {…}": where its time went
 * (read, write, flush), for the computer's log. Nothing when that line isn't a JSON object. */
static void writer_result(struct buf *out)
{
    char log[300];
    struct buf b = {0};
    join(log, sizeof(log), cfg.run, "write.log");
    if (!read_file(log, &b, 1 << 20) && b.size) {
        while (b.size && (b.data[b.size - 1] == '\n' || b.data[b.size - 1] == '\r'))
            b.data[--b.size] = 0;
        char *line = strrchr(b.data, '\n');
        line = line ? line + 1 : b.data;
        struct json j;
        if (*line == '{' && !json_parse(line, strlen(line), &j)) {
            if (j.type == J_OBJ) {
                add_text(out, ", \"writer\": ");
                add_text(out, line);
            }
            json_free(&j);
        }
    }
    free(b.data);
}

static void finish_stream(void)
{
    char hex[65];
    sha_hex(&transfer.ctx, hex);
    int status = wait_writer();
    if (status == EX_IOERR) {
        writer_failed();
        return;
    }
    if (strcmp(hex, transfer.sha)) {
        stream_incomplete();
        answer_error("sha-mismatch", "The image's bytes don't match its sha256; send it again");
        return;
    }
    if (status) {
        writer_failed();
        return;
    }
    set_phase(FINISHING);
    mark("image verified");
    struct buf b = {0};
    addf(&b, "{\"bytes\": %" PRIu64 ", \"sha256\": \"%s\"", transfer.bytes, hex);
    writer_result(&b);
    add_text(&b, "}");
    send_message(OK, &b, 0);
    free(b.data);
    pthread_t thread;
    if (pthread_create(&thread, NULL, finish_worker, NULL))
        fail("finish", "The finishing step could not start");
    else
        pthread_detach(thread);
}

/* The watcher reaps the killed writer and closes its pipe. */
static void begin_stream_cut(void)
{
    transfer.cutting = 1;
    kill(transfer.writer, SIGKILL);
}

static void cut_silent_stream(void)
{
    /* A busy link must never hold up heartbeats. */
    if (pthread_mutex_trylock(&transfer_lock))
        return;
    if (transfer.kind == STREAM && transfer.fd >= 0 && !transfer.cutting &&
        monotonic_seconds() - transfer.last_data >= STREAM_SILENCE_SECONDS) {
        char message[64];
        snprintf(message, sizeof(message), "stream silent for %d s: cut off", STREAM_SILENCE_SECONDS);
        mark(message);
        begin_stream_cut();
    }
    pthread_mutex_unlock(&transfer_lock);
}

static void wait_for_cut(void)
{
    while (transfer.cutting)
        pthread_cond_wait(&writer_done, &transfer_lock);
}

/* The link ended, or the host broke the framing, inside a transfer: nothing of it counts. */
static void cut_transfer(void)
{
    if (transfer.kind == PUT) {
        char path[300], part[310];
        close(transfer.fd);
        join(path, sizeof(path), cfg.run, transfer.name);
        snprintf(part, sizeof(part), "%s.part", path);
        unlink(part);
        transfer.kind = 0;
    } else if (transfer.kind == STREAM) {
        if (!transfer.cutting)
            begin_stream_cut();
        wait_for_cut();
    }
}

static void data(const unsigned char *payload, size_t size)
{
    if (size > transfer.bytes - transfer.received) {
        cut_transfer();
        answer_error("protocol", "More data than the transfer announced");
        return;
    }
    if (transfer.kind == STREAM)
        transfer.last_data = monotonic_seconds();
    if (!transfer.code && write_all(transfer.fd, payload, size)) {
        if (transfer.kind == STREAM) {
            wait_writer();
            writer_failed();
            return;
        }
        transfer.code = "too-large";
        snprintf(transfer.message, sizeof(transfer.message), "The file does not fit in the device's memory");
    }
    sha_update(&transfer.ctx, payload, size);
    transfer.received += size;
    if (transfer.kind == STREAM) {
        pthread_mutex_lock(&state_lock);
        stream_written = transfer.received;
        pthread_mutex_unlock(&state_lock);
        if (transfer.received - transfer.reported >= REPORT_EVERY) {
            transfer.reported = transfer.received;
            struct buf b = {0};
            addf(&b, "{\"event\": \"stream\", \"written\": %" PRIu64 ", \"bytes\": %" PRIu64 "}", transfer.received, transfer.bytes);
            emit_event(&b, 0);
            free(b.data);
        }
    }
    if (transfer.received == transfer.bytes)
        transfer.kind == PUT ? finish_put() : finish_stream();
}

/* --- finishing ------------------------------------------------------------------------------ */

static void step(const char *name)
{
    struct buf b = {0};
    addf(&b, "{\"event\": \"step\", \"step\": \"%s\"}", name);
    emit_event(&b, 0);
    free(b.data);
    char text[64];
    snprintf(text, sizeof(text), "step %s", name);
    mark(text);
}

/* Run a program; its output goes to /run/orchard/finish.log. Returns its exit status. */
static int run(char *const argv[])
{
    char log[300];
    join(log, sizeof(log), cfg.run, "finish.log");
    pid_t pid = fork();
    if (pid == 0) {
        int out = open(log, O_WRONLY | O_CREAT | O_APPEND, 0600), none = open("/dev/null", O_RDONLY);
        dup2(none, 0);
        if (out >= 0) {
            dup2(out, 1);
            dup2(out, 2);
        }
        execvp(argv[0], argv);
        _exit(127);
    }
    int status = 0;
    if (pid < 0)
        return -1;
    while (waitpid(pid, &status, 0) < 0 && errno == EINTR)
        ;
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128;
}

/* The root and boot partitions mounted as the root will see them: install_direct.mount_new_root. */
static const char MOUNT[] =
    "set -e\n"
    "mkdir -p \"$3\"\n"
    "mount -t ext4 \"$1\" \"$3\"\n"
    "mount -t proc proc \"$3/proc\"\n"
    "mount -t sysfs sysfs \"$3/sys\"\n"
    "mount -t devtmpfs dev \"$3/dev\"\n"
    "mount -t tmpfs -o mode=0755 tmpfs \"$3/run\"\n"
    "mkdir -p \"$3/run/orchard\" \"$3/boot\"\n"
    "mount --bind \"$4\" \"$3/run/orchard\"\n"
    /* without a boot partition (an LwVM disk may have none) /boot is a directory of the root */
    "[ -z \"$2\" ] || mount -t vfat \"$2\" \"$3/boot\"\n"
    "cp \"$3/etc/os-release\" \"$4/os-release\"\n";
/* Everything on storage: install_direct.unmount_new_root. */
static const char UNMOUNT[] =
    "sync\n"
    "for point in boot run/orchard run dev sys proc ''; do\n"
    "  if [ \"$point\" = boot ] && ! grep -q \" $1/boot \" /proc/mounts; then continue; fi\n"
    "  umount \"$1/$point\" || exit 1\n"
    "done\n"
    "sync\n";

static void os_field(const char *text, const char *key, struct buf *out)
{
    size_t n = strlen(key);
    for (const char *line = text; line && *line; line = strchr(line, '\n') ? strchr(line, '\n') + 1 : NULL) {
        if (strncmp(line, key, n) || line[n] != '=')
            continue;
        const char *value = line + n + 1;
        size_t length = strcspn(value, "\n");
        if (length >= 2 && (value[0] == '"' || value[0] == '\'') && value[length - 1] == value[0]) {
            value++;
            length -= 2;
        }
        char *copy = strndup(value, length);
        add_string(out, copy);
        free(copy);
        return;
    }
    add_text(out, "null");
}

/* Where a root that finishes itself keeps its finishing program (a plan with "finish": "own"). */
#define OWN_FINISH "/usr/lib/orchard/finish"

/* Whether the plan leaves the finishing to the root's own program: a system that is no Linux with a
 * package manager and Python (Android), with its own kernel in its image. */
static int own_finish(void)
{
    const char *finish = jstr(&plan, "finish");
    return finish && !strcmp(finish, "own");
}

/* How long a root's own finishing program may take. It is not ours and nothing else ends an
 * install whose program hangs: the person would wait at "Finishing" for good, with the storage
 * already written. What such a program does is small next to the write before it: the boot entry,
 * the device's own files, a key, at most a file system made on an empty partition, each seconds on
 * this storage. Ten minutes is far above that and still an end. Orchard's own program has no limit:
 * it installs packages, on the slowest boards for minutes, and is ours to fix. */
#define OWN_FINISH_LIMIT 600

/* What the finishing program has said so far. */
struct finish_said {
    int has_account, finished;
    char failed[256];
    char *entry;
    size_t entry_size;
};

/* One line of the finishing program's output: a done-step turned into this protocol's step start. */
static void finish_line(const char *line, struct finish_said *said)
{
    struct json e;
    if (json_parse(line, strlen(line), &e))
        return;
    const char *kind = jstr(&e, "event"), *name = jstr(&e, "step"), *state = jstr(&e, "state");
    if (kind && !strcmp(kind, "step") && name && state && !strcmp(state, "done")) {
        if (!strcmp(name, "firmware"))
            step(said->has_account ? "account" : "kernel");
        else if (!strcmp(name, "account"))
            step("kernel");
        else if (!strcmp(name, "platform-layer"))
            step("entry");
        else if (!strcmp(name, "boot-entry") && jstr(&e, "entry")) {
            snprintf(said->entry, said->entry_size, "%s", jstr(&e, "entry"));
            size_t n = strlen(said->entry);
            if (n > 5 && !strcmp(said->entry + n - 5, ".conf"))
                said->entry[n - 5] = 0;
        }
    } else if (kind && !strcmp(kind, "error")) {
        snprintf(said->failed, sizeof(said->failed), "%s: %s", jstr(&e, "code") ? jstr(&e, "code") : "error",
                 jstr(&e, "detail") ? jstr(&e, "detail") : "");
    } else if (kind && !strcmp(kind, "finished")) {
        said->finished = 1;
    }
    json_free(&e);
}

/* The finishing program inside the new root (install_device.py finish, or the root's own), its
 * done-steps turned into this protocol's step starts. It ends when the program ends, whoever still
 * holds its output open, and a root's own program after OWN_FINISH_LIMIT at the latest. Returns 0,
 * or -1 with MESSAGE. */
static int run_finish(char *entry, size_t entry_size, char *message, size_t size)
{
    char log[300];
    join(log, sizeof(log), cfg.run, "finish.log");
    int pipefd[2];
    if (pipe(pipefd)) {
        snprintf(message, size, "finishing program: %s", strerror(errno));
        return -1;
    }
    char *python[] = {"chroot", cfg.newroot, "python3", "/run/orchard/install_device.py", "finish",
                      "/run/orchard/plan.json", NULL};
    char *own[] = {"chroot", cfg.newroot, OWN_FINISH, "/run/orchard/plan.json", NULL};
    int is_own = own_finish();
    char **argv = is_own ? own : python;
    pid_t pid = fork();
    if (pid == 0) {
        /* Its own process group: what it starts ends with it. */
        setpgid(0, 0);
        int out = open(log, O_WRONLY | O_CREAT | O_APPEND, 0600), none = open("/dev/null", O_RDONLY);
        dup2(none, 0);
        dup2(pipefd[1], 1);
        if (out >= 0)
            dup2(out, 2);
        close(pipefd[0]);
        execvp(argv[0], argv);
        _exit(127);
    }
    close(pipefd[1]);
    if (pid < 0) {
        close(pipefd[0]);
        snprintf(message, size, "finishing program: %s", strerror(errno));
        return -1;
    }
    setpgid(pid, pid);
    int has_firmware = jobj(&plan, "firmware") != NULL, has_account = jobj(&plan, "account") != NULL;
    step(has_firmware ? "firmware" : has_account ? "account" : "kernel");
    struct finish_said said = {.has_account = has_account, .entry = entry, .entry_size = entry_size};
    unsigned limit = is_own ? (cfg.own_finish_limit ? cfg.own_finish_limit : OWN_FINISH_LIMIT) : 0;
    double until = monotonic_seconds() + limit;
    char line[8192];
    size_t have = 0;
    int status = 0, exited = 0, late = 0, open_ = 1;
    while (open_ || !exited) {
        if (open_) {
            struct pollfd p = {pipefd[0], POLLIN, 0};
            /* Once it ended, only what it had already written is still read. */
            int n = poll(&p, 1, exited ? 0 : 200);
            if (n > 0) {
                ssize_t got = read(pipefd[0], line + have, sizeof(line) - 1 - have);
                if (got < 0 && errno == EINTR)
                    continue;
                if (got <= 0) {
                    open_ = 0;
                    continue;
                }
                have += (size_t)got;
                line[have] = 0;
                char *start = line, *end;
                while ((end = strchr(start, '\n'))) {
                    *end = 0;
                    finish_line(start, &said);
                    start = end + 1;
                }
                have = strlen(start);
                memmove(line, start, have);
                if (have == sizeof(line) - 1)
                    have = 0;      /* a line longer than any event: not one */
                continue;
            }
            if (exited)
                open_ = 0;         /* someone it started holds the output open: not waited for */
        } else {
            usleep(100000);
        }
        if (!exited) {
            pid_t got = waitpid(pid, &status, WNOHANG);
            if (got == pid || (got < 0 && errno != EINTR))
                exited = 1;
        }
        if (!exited && limit && monotonic_seconds() > until) {
            late = 1;
            break;
        }
    }
    close(pipefd[0]);
    /* Nothing a root's own program started stays behind in the root, which is unmounted next. */
    if (is_own)
        kill(-pid, SIGKILL);
    if (late) {
        while (waitpid(pid, &status, 0) < 0 && errno == EINTR)
            ;
        snprintf(message, size, "finishing program: it didn't end within %u minutes", (limit + 59) / 60);
        return -1;
    }
    if (!WIFEXITED(status) || WEXITSTATUS(status) || !said.finished) {
        snprintf(message, size, "finishing program: %s", said.failed[0] ? said.failed : "it stopped without finishing");
        return -1;
    }
    /* A system this boot can't start is started by its boot entry alone: without one, nothing
     * would ever start what was written. */
    if (is_own && !entry[0]) {
        snprintf(message, size, "finishing program: it named no boot entry");
        return -1;
    }
    return 0;
}

static void *finish_worker(void *unused)
{
    (void)unused;
    char message[400] = "", entry[200] = "", program[300], other[300];
    struct json *root = jobj(&plan, "root");
    const char *fs_uuid = jstr(root, "fs_uuid"), *label = jstr(root, "label");
    int mounted = 0, ok = 0;
    step("filesystem");
    join(program, sizeof(program), cfg.tools, "tune2fs");
    char *tune[] = {program, "-U", (char *)fs_uuid, "-L", (char *)label, root_node, NULL};
    join(other, sizeof(other), cfg.tools, "resize2fs");
    char *resize[] = {other, root_node, NULL};
    char *mount_argv[] = {"/bin/sh", "-c", (char *)MOUNT, "mount", root_node, boot_node, cfg.newroot, cfg.run, NULL};
    char from[300];
    if (run(tune) || run(resize)) {
        snprintf(message, sizeof(message), "filesystem: setting the root's identity and size failed");
    } else if (run(mount_argv)) {
        snprintf(message, sizeof(message), "filesystem: mounting the new root failed");
        mounted = 1;     /* partly: unmount what is there */
    } else {
        mounted = 1;
        /* The finishing program and the boot-entries script it runs, from the add-on. */
        struct stat own;
        int bad = 0;
        if (!own_finish()) {
            join(from, sizeof(from), cfg.tools, "install_device.py");
            bad = copy_private(from, "install_device.py");
        }
        join(from, sizeof(from), cfg.tools, "boot-entries");
        bad = bad || copy_private(from, "boot-entries");
        join(from, sizeof(from), cfg.newroot, &OWN_FINISH[1]);
        if (bad)
            snprintf(message, sizeof(message), "finishing program: the add-on lacks install_device.py or boot-entries");
        else if (own_finish() && (lstat(from, &own) || !S_ISREG(own.st_mode) || !(own.st_mode & 0100)))
            snprintf(message, sizeof(message), "finishing program: the system has no " OWN_FINISH);
        else
            ok = !run_finish(entry, sizeof(entry), message, sizeof(message));
    }
    /* secrets.json is the finishing program's to read and delete; it never outlives the step. */
    char secrets[300];
    join(secrets, sizeof(secrets), cfg.run, "secrets.json");
    unlink(secrets);
    if (ok)
        step("sync");
    char *unmount_argv[] = {"/bin/sh", "-c", (char *)UNMOUNT, "unmount", cfg.newroot, NULL};
    if (mounted && run(unmount_argv) && ok) {
        ok = 0;
        snprintf(message, sizeof(message), "sync: unmounting the new root failed");
    }
    if (!ok) {
        fail("finish", "%s", message);
        return NULL;
    }
    /* The completion record. */
    struct buf b = {0}, os = {0};
    char path[300];
    join(path, sizeof(path), cfg.run, "os-release");
    read_file(path, &os, 1 << 20);
    add_text(&b, "{\"root_partuuid\": ");
    add_string(&b, jstr(root, "partuuid"));
    add_text(&b, ", \"boot_partuuid\": ");
    add_string(&b, jstr(jobj(&plan, "boot"), "partuuid"));
    add_text(&b, ", \"entry\": ");
    add_string(&b, entry[0] ? entry : NULL);
    add_text(&b, ", \"os\": {\"id\": ");
    os_field(os.data ? os.data : "", "ID", &b);
    add_text(&b, ", \"name\": ");
    os_field(os.data ? os.data : "", "NAME", &b);
    add_text(&b, ", \"version\": ");
    os_field(os.data ? os.data : "", "VERSION_ID", &b);
    add_text(&b, "}, \"image_sha256\": ");
    add_string(&b, jstr(jobj(&plan, "image"), "sha256"));
    add_text(&b, ", \"layer_sha256\": ");
    add_string(&b, jstr(jobj(&plan, "layer"), "sha256"));
    add_text(&b, "}");
    free(os.data);
    pthread_mutex_lock(&state_lock);
    record = strdup(b.data);
    phase = DONE;
    pthread_mutex_unlock(&state_lock);
    struct buf event = {0};
    add_text(&event, "{\"event\": \"done\", \"record\": ");
    add(&event, b.data, b.size);
    add_text(&event, "}");
    emit_event(&event, 0);
    free(event.data);
    free(b.data);
    mark("installed");
    /* Let the host hear it, then hand over: the boot hook continues into the root named here. A
     * root that finished itself has its own kernel, which this boot can't hand over to: the hook
     * restarts the device, and the system is started as on any later day. */
    output_drain(2000);
    if (own_finish() && write_private("restart", "", 0))
        fprintf(stderr, "orchard-install-usb: writing restart failed: %s\n", strerror(errno));
    char done[64];
    snprintf(done, sizeof(done), "%s\n", jstr(root, "partuuid"));
    if (write_private("done", done, strlen(done)))
        fprintf(stderr, "orchard-install-usb: writing done failed: %s\n", strerror(errno));
    return NULL;
}

/* --- requests ------------------------------------------------------------------------------- */

static void info(void)
{
    struct buf b = {0};
    pthread_mutex_lock(&state_lock);
    addf(&b, "{\"protocol\": %d, \"ecid\": ", PROTOCOL);
    add_string(&b, device_ecid[0] ? device_ecid : NULL);
    add_text(&b, ", \"board\": ");
    add_string(&b, board);
    add_text(&b, ", \"boot_id\": ");
    add_string(&b, boot_id);
    addf(&b, ", \"phase\": \"%s\", \"staged\": [", phase_names[phase]);
    for (int i = 0, first = 1; i < staged_count; i++)
        if (exists(cfg.run, staged[i])) {
            if (!first)
                add_text(&b, ", ");
            add_string(&b, staged[i]);
            first = 0;
        }
    add_text(&b, "], \"stream\": ");
    if (streaming)
        addf(&b, "{\"written\": %" PRIu64 ", \"bytes\": %" PRIu64 "}", stream_written, stream_bytes);
    else
        add_text(&b, "null");
    add_text(&b, ", \"record\": ");
    add(&b, record ? record : "null", strlen(record ? record : "null"));
    add_text(&b, ", \"error\": ");
    if (phase == FAILED) {
        add_text(&b, "{\"code\": ");
        add_string(&b, error_code);
        add_text(&b, ", \"message\": ");
        add_string(&b, error_message);
        add_text(&b, "}");
    } else {
        add_text(&b, "null");
    }
    /* What this receiver does beyond the protocol's first version. */
    add_text(&b, ", \"features\": [\"erase\", \"read\", \"prewritten\", \"in-place\", \"u-boot\", \"own-finish\", \"lwvm-erase\"]}");
    pthread_mutex_unlock(&state_lock);
    send_message(OK, &b, 0);
    free(b.data);
}

static void request(int type, const unsigned char *payload, size_t size)
{
    if (type == DATA) {
        answer_error("protocol", "Data without a transfer");
        return;
    }
    if (type > PREWRITTEN) {
        answer_error("unknown-request", "This receiver speaks protocol 1, which has no such request");
        return;
    }
    if (type == PLAN) {
        if (!identity_ok)
            answer_error("wrong-device", identity_problem);
        else if (current_phase() != READY)
            answer_error("bad-state", "Plan is allowed when ready");
        else
            do_plan((const char *)payload, size);
        return;
    }
    struct json j;
    if (json_parse((const char *)payload, size, &j) || j.type != J_OBJ) {
        json_free(&j);
        answer_error("protocol", "The payload is not a JSON object");
        return;
    }
    enum phase p = current_phase();
    if (type == INFO)
        info();
    else if (!identity_ok)
        answer_error("wrong-device", identity_problem);
    else if (type == INSPECT)
        p == READY || p == FAILED ? inspect() : answer_error("bad-state", "Inspect is allowed when ready or failed");
    else if (type == PUT)
        start_put(&j);
    else if (type == STREAM)
        start_stream(&j);
    else if (type == PREWRITTEN)
        prewritten(&j);
    else if (type == READ)
        p == READY ? do_read(&j) : answer_error("bad-state", "Read is allowed when ready");
    json_free(&j);
}

/* --- the link ------------------------------------------------------------------------------- */

static pthread_mutex_t epoch_lock = PTHREAD_MUTEX_INITIALIZER;
static unsigned epoch;          /* FunctionFS ENABLE events: each one starts a fresh session */

static unsigned current_epoch(void)
{
    pthread_mutex_lock(&epoch_lock);
    unsigned e = epoch;
    pthread_mutex_unlock(&epoch_lock);
    return e;
}

/* What the link has delivered and the session has not read yet. Each read asks for a whole chunk,
 * a multiple of every bulk packet size and larger than any message: a FunctionFS read is one USB
 * request, and a request shorter than the host's transfer would end inside a packet and lose the
 * rest of it. So the host may put any number of messages, or parts of them, in one transfer. */
#define LINK_CHUNK (MAX_PAYLOAD + (64u << 10))
#define ARM32_LINK_READ (16u << 10)
static unsigned char link_buffer[LINK_CHUNK];
static size_t link_start, link_end;

static size_t link_read_size(void)
{
    /* The 32-bit boards' DWC2 loses framing with large FunctionFS requests (see ARM32). Their host
     * keeps each complete frame below this request; other boards keep the protocol-sized one. */
    return ARM32 ? ARM32_LINK_READ : sizeof(link_buffer);
}

static void link_drop(void)
{
    link_start = link_end = 0;
}

static int read_full(int fd, void *data, size_t size)
{
    for (unsigned char *p = data; size;) {
        if (link_start == link_end) {
            ssize_t n = read(fd, link_buffer, link_read_size());
            if (n < 0 && errno == EINTR)
                continue;
            if (n <= 0)
                return -1;
            link_start = 0;
            link_end = n;
        }
        size_t take = link_end - link_start < size ? link_end - link_start : size;
        memcpy(p, link_buffer + link_start, take);
        link_start += take;
        p += take;
        size -= take;
    }
    return 0;
}

static void cut_session_transfer(void)
{
    pthread_mutex_lock(&transfer_lock);
    cut_transfer();
    pthread_mutex_unlock(&transfer_lock);
}

/* Messages until the link ends. Messages are read out of whole transfers, so the host may split
 * or combine them in its transfers however it likes. A read completes only when full or on a short
 * packet, so the host ends a message whose length is a multiple of the packet size with a
 * zero-length packet (tools#261). */
static void session(int in)
{
    static unsigned char payload[MAX_PAYLOAD];
    unsigned char header[8];
    unsigned started = current_epoch();
    link_drop();
    while (!read_full(in, header, 8)) {
        if (current_epoch() != started) {
            /* SET_INTERFACE or a new configuration: a fresh session; the old one's transfer is cut,
             * and with it what was left of the old session's last transfer. */
            cut_session_transfer();
            output_reset(KEEP_FD, 0);
            started = current_epoch();
        }
        uint32_t length = le32(header + 4);
        int type = header[0];
        if (header[1] || header[2] || header[3] || length > MAX_PAYLOAD || type == 0 || (type & 0x80)) {
            cut_session_transfer();
            answer_error("protocol", "Malformed message header; send SET_INTERFACE to start a fresh session");
            /* The framing is lost: drop everything until the session starts afresh. */
            link_drop();
            while (current_epoch() == started && read(in, link_buffer, link_read_size()) > 0)
                ;
            return;
        }
        if (read_full(in, payload, length))
            break;
        pthread_mutex_lock(&transfer_lock);
        wait_for_cut();
        if (transfer.kind && type != DATA) {
            cut_transfer();
            answer_error("protocol", "A request arrived inside a transfer; the transfer is dropped");
        } else if (transfer.kind)
            data(payload, length);
        else
            request(type, payload, length);
        pthread_mutex_unlock(&transfer_lock);
    }
    cut_session_transfer();
}

static void serve_socket(void)
{
    char path[300];
    join(path, sizeof(path), cfg.dir, "socket");
    int listener = socket(AF_UNIX, SOCK_STREAM, 0);
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    if (strlen(path) >= sizeof(address.sun_path)) {
        errno = ENAMETOOLONG;
        die(path);
    }
    strcpy(address.sun_path, path);
    unlink(path);
    if (listener < 0 || bind(listener, (struct sockaddr *)&address, sizeof(address)) || listen(listener, 1))
        die("socket");
    mark("receiver ready");
    for (;;) {
        int fd = accept(listener, NULL, NULL);
        if (fd < 0) {
            if (errno == EINTR)
                continue;
            die("accept");
        }
        output_reset(fd, 1);
        session(fd);
        output_reset(-1, 1);
        close(fd);
    }
}

#ifdef __linux__
/* The interface: vendor class 0xff, subclass 0x4f, protocol 0x01, bulk OUT then bulk IN. */
struct speed {
    struct usb_interface_descriptor interface;
    struct usb_endpoint_descriptor_no_audio out, in;
} __attribute__((packed));

static struct speed speed(unsigned packet)
{
    struct speed s = {
        .interface = {.bLength = sizeof(s.interface), .bDescriptorType = USB_DT_INTERFACE, .bNumEndpoints = 2,
                      .bInterfaceClass = 0xff, .bInterfaceSubClass = 0x4f, .bInterfaceProtocol = 0x01, .iInterface = 1},
        .out = {.bLength = sizeof(s.out), .bDescriptorType = USB_DT_ENDPOINT, .bEndpointAddress = 1 | USB_DIR_OUT,
                .bmAttributes = USB_ENDPOINT_XFER_BULK, .wMaxPacketSize = htole16(packet)},
        .in = {.bLength = sizeof(s.in), .bDescriptorType = USB_DT_ENDPOINT, .bEndpointAddress = 2 | USB_DIR_IN,
               .bmAttributes = USB_ENDPOINT_XFER_BULK, .wMaxPacketSize = htole16(packet)},
    };
    return s;
}

static void *ep0_thread(void *arg)
{
    int ep0 = *(int *)arg;
    struct usb_functionfs_event events[4];
    for (;;) {
        ssize_t n = read(ep0, events, sizeof(events));
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0) {
            usleep(100000);
            continue;
        }
        for (size_t i = 0; i < n / sizeof(events[0]); i++) {
            if (events[i].type == FUNCTIONFS_ENABLE) {
                pthread_mutex_lock(&epoch_lock);
                epoch++;
                pthread_mutex_unlock(&epoch_lock);
                mark("host attached");
            } else if (events[i].type == FUNCTIONFS_SETUP) {
                /* No class or vendor requests: stall them (the wrong direction stalls ep0). */
                char none;
                if (events[i].u.setup.bRequestType & USB_DIR_IN)
                    (void)!read(ep0, &none, 0);
                else
                    (void)!write(ep0, &none, 0);
            }
        }
    }
    return NULL;
}

static void serve_usb(void)
{
    static struct {
        struct usb_functionfs_descs_head_v2 head;
        uint32_t fs_count, hs_count;
        struct speed fs, hs;
    } __attribute__((packed)) descriptors;
    static struct {
        struct usb_functionfs_strings_head head;
        uint16_t language;
        char name[sizeof("Orchard Install")];
    } __attribute__((packed)) strings;
    descriptors.head.magic = htole32(FUNCTIONFS_DESCRIPTORS_MAGIC_V2);
    descriptors.head.length = htole32(sizeof(descriptors));
    descriptors.head.flags = htole32(FUNCTIONFS_HAS_FS_DESC | FUNCTIONFS_HAS_HS_DESC);
    descriptors.fs_count = descriptors.hs_count = htole32(3);
    descriptors.fs = speed(64);
    descriptors.hs = speed(512);
    strings.head.magic = htole32(FUNCTIONFS_STRINGS_MAGIC);
    strings.head.length = htole32(sizeof(strings));
    strings.head.str_count = htole32(1);
    strings.head.lang_count = htole32(1);
    strings.language = htole16(0x0409);
    memcpy(strings.name, "Orchard Install", sizeof(strings.name));
    static int ep0;
    ep0 = open(FFS_DIR "/ep0", O_RDWR | O_CLOEXEC);
    if (ep0 < 0 || write(ep0, &descriptors, sizeof(descriptors)) != sizeof(descriptors) ||
        write(ep0, &strings, sizeof(strings)) != sizeof(strings))
        die("FunctionFS descriptors");
    int out = open(FFS_DIR "/ep1", O_RDONLY | O_CLOEXEC), in = open(FFS_DIR "/ep2", O_WRONLY | O_CLOEXEC);
    if (out < 0 || in < 0)
        die("FunctionFS endpoints");
    pthread_t thread;
    pthread_create(&thread, NULL, ep0_thread, &ep0);
    output_reset(in, 0);
    mark("receiver ready");
    for (;;) {
        session(out);
        usleep(50000);      /* not attached: reads fail until the host enables the interface */
    }
}
#endif

static void configure(int argc, char **argv)
{
    if (argc == 3 && !strcmp(argv[1], "--test")) {
        /* Tests only: everything under DIR, programs from DIR/bin, the host on DIR/socket. */
        const char *dir = argv[2];
        cfg.test = 1;
        snprintf(cfg.dir, sizeof(cfg.dir), "%s", dir);
        join(cfg.disk, sizeof(cfg.disk), dir, "disk");
        join(cfg.run, sizeof(cfg.run), dir, "run");
        join(cfg.tools, sizeof(cfg.tools), dir, "bin");
        join(cfg.newroot, sizeof(cfg.newroot), dir, "newroot");
        join(cfg.ecid, sizeof(cfg.ecid), dir, "ecid");
        join(cfg.adt, sizeof(cfg.adt), dir, "adt");
        join(cfg.compatible, sizeof(cfg.compatible), dir, "compatible");
        join(cfg.boot_id, sizeof(cfg.boot_id), dir, "boot_id");
        char sector[300], text[32], path[1200];
        join(sector, sizeof(sector), dir, "sector");
        first_line(sector, text, sizeof(text));
        cfg.sector = text[0] ? strtoul(text, NULL, 10) : 4096;
        join(sector, sizeof(sector), dir, "own-finish-limit");
        first_line(sector, text, sizeof(text));
        if (text[0])
            cfg.own_finish_limit = strtoul(text, NULL, 10);
        snprintf(path, sizeof(path), "%s:%s", cfg.tools, getenv("PATH") ? getenv("PATH") : "/usr/bin:/bin");
        setenv("PATH", path, 1);
        return;
    }
    if (argc != 1) {
        fputs("usage: orchard-install-usb (from the install boot only)\n", stderr);
        exit(2);
    }
    snprintf(cfg.run, sizeof(cfg.run), "/run/orchard");
    snprintf(cfg.tools, sizeof(cfg.tools), "/install");
    snprintf(cfg.newroot, sizeof(cfg.newroot), "/newroot");
    snprintf(cfg.ecid, sizeof(cfg.ecid), "/install/ecid");
    snprintf(cfg.compatible, sizeof(cfg.compatible), "/proc/device-tree/compatible");
    snprintf(cfg.boot_id, sizeof(cfg.boot_id), "/proc/sys/kernel/random/boot_id");
    setenv("PATH", "/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin", 1);
}

int main(int argc, char **argv)
{
    configure(argc, argv);
    signal(SIGPIPE, SIG_IGN);
    umask(077);
    mkdir(cfg.run, 0700);
    identify();
    if (!identity_ok)
        fail("wrong-device", "%s", identity_problem);
    pthread_t writer, heartbeat;
    if (pthread_create(&writer, NULL, writer_thread, NULL) || pthread_create(&heartbeat, NULL, heartbeat_thread, NULL))
        die("threads");
    if (cfg.test)
        serve_socket();
#ifdef __linux__
    serve_usb();
#else
    fputs("orchard-install-usb: FunctionFS needs Linux; use --test DIR\n", stderr);
#endif
    return 1;
}
