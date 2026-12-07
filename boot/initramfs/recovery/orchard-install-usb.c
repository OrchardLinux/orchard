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
#include <pthread.h>
#include <signal.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/statvfs.h>
#include <sys/types.h>
#include <sys/un.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <endian.h>
#include <linux/fs.h>
#include <sys/mount.h>
#include <linux/fs.h>
#include <linux/usb/functionfs.h>
#endif

#define PROTOCOL 1
#define MAX_PAYLOAD (1u << 20)
#define MAX_NAME 100
#define MAX_STAGED 32
#define REPORT_EVERY (64ull << 20)
#define XBOOTLDR "bc13c2ff-59e6-4262-a352-b275fd6f7172"
#define ROOT_ARM64 "b921b045-1df0-41c3-af44-4c6f280d3fae"
#define LINUX_DATA "0fc63daf-8483-4772-8e79-3d69d8477de4"
#define FFS_DIR "/dev/usb-ffs/install"

/* include/uapi/linux/apple-sftl.h. The recovery tools build against a pinned, older static sysroot,
 * so keep this small frozen ABI here and assert every size the ioctl number encodes. */
#define APPLE_SFTL_IOC_GET_LWVM_UPDATE_CAPS 0x8040f700ul
#define APPLE_SFTL_IOC_UPDATE_LWVM          0x4010f701ul
#define APPLE_SFTL_LWVM_UPDATE_ABI 1u
#define APPLE_SFTL_LWVM_HEADER_BYTES 4096u
#define APPLE_SFTL_LWVM_REQUEST_BYTES 8192u
#define APPLE_SFTL_LWVM_LOGICAL_BLOCK_BYTES 4096u
#define APPLE_SFTL_LWVM_PRIMARY_LBA 0u
#define APPLE_SFTL_LWVM_BACKUP_LBA 16383u
#define APPLE_SFTL_TRANSITION_IOS_DATA_TO_LINUX_P3 (1u << 0)
#define APPLE_SFTL_TRANSITION_LINUX_P3_TO_XBOOTLDR_P4 (1u << 1)
#define APPLE_SFTL_LWVM_TRANSITIONS (APPLE_SFTL_TRANSITION_IOS_DATA_TO_LINUX_P3 | \
                                     APPLE_SFTL_TRANSITION_LINUX_P3_TO_XBOOTLDR_P4)
#define APPLE_SFTL_LWVM_PROGRAM_READY      (1u << 0)
#define APPLE_SFTL_LWVM_JOURNAL_READY      (1u << 1)
#define APPLE_SFTL_LWVM_HEADERS_READABLE   (1u << 2)
#define APPLE_SFTL_LWVM_HEADERS_IDENTICAL  (1u << 3)
#define APPLE_SFTL_LWVM_HEADERS_VALID      (1u << 4)
#define APPLE_SFTL_LWVM_UPDATE_AVAILABLE   (1u << 5)
#define APPLE_SFTL_LWVM_HEADERS_SAME_MEDIA (1u << 6)
#define APPLE_SFTL_LWVM_UPDATE_CONSUMED    (1u << 7)
#define APPLE_SFTL_LWVM_FLAGS_BEFORE (APPLE_SFTL_LWVM_PROGRAM_READY | APPLE_SFTL_LWVM_JOURNAL_READY | \
                                      APPLE_SFTL_LWVM_HEADERS_READABLE | APPLE_SFTL_LWVM_HEADERS_IDENTICAL | \
                                      APPLE_SFTL_LWVM_HEADERS_VALID | APPLE_SFTL_LWVM_UPDATE_AVAILABLE | \
                                      APPLE_SFTL_LWVM_HEADERS_SAME_MEDIA)
#define APPLE_SFTL_LWVM_FLAGS_AFTER  ((APPLE_SFTL_LWVM_FLAGS_BEFORE & ~APPLE_SFTL_LWVM_UPDATE_AVAILABLE) | \
                                      APPLE_SFTL_LWVM_UPDATE_CONSUMED)

struct apple_sftl_lwvm_update_caps {
    uint32_t abi_version, struct_bytes, header_bytes, request_bytes;
    uint32_t logical_block_bytes, primary_lba, backup_lba, supported_transitions;
    uint32_t flags, reserved[7];
};

struct apple_sftl_lwvm_headers {
    unsigned char before[APPLE_SFTL_LWVM_HEADER_BYTES];
    unsigned char after[APPLE_SFTL_LWVM_HEADER_BYTES];
};

struct apple_sftl_lwvm_update {
    uint64_t headers_ptr __attribute__((aligned(8)));
    uint32_t headers_bytes;
    uint32_t reserved;
};

_Static_assert(sizeof(struct apple_sftl_lwvm_update_caps) == 64, "Apple SFTL caps ABI size");
_Static_assert(sizeof(struct apple_sftl_lwvm_headers) == APPLE_SFTL_LWVM_REQUEST_BYTES,
               "Apple SFTL header-pair size");
_Static_assert(sizeof(struct apple_sftl_lwvm_update) == 16 &&
               _Alignof(struct apple_sftl_lwvm_update) == 8,
               "Apple SFTL compat-stable update envelope");

enum { INFO = 0x01, INSPECT = 0x02, PUT = 0x03, PLAN = 0x04, STREAM = 0x05, DATA = 0x06,
       OK = 0x81, ERROR = 0x82, EVENT = 0x83 };
enum phase { READY, PLANNED, STREAM_INCOMPLETE, FINISHING, DONE, FAILED };
static const char *phase_names[] = {"ready", "planned", "stream-incomplete", "finishing", "done", "failed"};

/* Where everything is: the install boot's paths, or a test directory's. */
static struct {
    int test;
    char dir[256], disk[256], run[256], tools[256], newroot[256], ecid[256], adt[256], compatible[256],
        boot_id[256];
    unsigned sector;     /* tests: the disk image's sector size */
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
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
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

static void answer_ok(const char *json);
static void answer_error(const char *code, const char *message);
static int p105_refence(char *message, size_t size);
static int p105_install_writable(void);
static int p105_cancel_finish(char *message, size_t size);
static int p105_finish_pending(void);
static int p105_completion_ready(void);
static int is_canonical_p105(void);
static void storage_trace(const char *operation, const char *path);
static int open_disk(int flags, char *message, size_t size);
static int kernel_has(int number, uint64_t start, uint64_t blocks, unsigned sector);
static enum phase current_phase(void);
static int set_phase(enum phase next, char *message, size_t size);
static int p105_phase_is_durable(char *message, size_t size);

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
static uint64_t device_ecid_value;
static int identity_ok;
static char identity_problem[200];
enum p105_access { P105_FENCED, P105_PLAN_WRITE, P105_INSTALL_WRITE, P105_INSPECTION_REQUIRED };
static enum p105_access p105_access = P105_FENCED;
static int p105_managed;
static pthread_mutex_t storage_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_mutex_t finish_lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t finish_changed = PTHREAD_COND_INITIALIZER;
static int finish_active, finish_cancel, finish_storage_safe, finish_committed;

/* The plan, as written to plan.json, and what Plan found out. */
static struct json plan;
static int have_plan;
static char plan_sha256[65];
static char root_node[300], boot_node[300];
static char *p105_intent_record;
static size_t p105_intent_size;
static char p105_proposed_sha[65];
static int p105_inspection_published;

static void emit_event(const struct buf *b, int droppable)
{
    send_message(EVENT, b, droppable);
}

/* Stop for good without another storage transition. Caller holds no lock. */
static void record_failure(const char *code, const char *message)
{
    pthread_mutex_lock(&state_lock);
    if (phase == FAILED) {
        pthread_mutex_unlock(&state_lock);
        return;
    }
    phase = FAILED;
    streaming = 0;
    snprintf(error_code, sizeof(error_code), "%s", code);
    snprintf(error_message, sizeof(error_message), "%s", message);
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

/* Every response is a boundary at which P105 must be demonstrably read-only. */
static int response_guard(int success)
{
    char message[300];
    if (success && p105_install_writable())
        return 1;
    if (p105_finish_pending()) {
        snprintf(message, sizeof(message), "P105 finishing has not reached its fenced cleanup boundary; media inspection required");
        record_failure("disk", message);
        struct buf pending = {0};
        add_text(&pending, "{\"code\": \"disk\", \"message\": ");
        add_string(&pending, message);
        add_text(&pending, "}");
        send_message(ERROR, &pending, 0);
        free(pending.data);
        return 0;
    }
    if (!p105_refence(message, sizeof(message)))
        return 1;
    record_failure("disk", message);
    struct buf b = {0};
    add_text(&b, "{\"code\": \"disk\", \"message\": ");
    add_string(&b, message);
    add_text(&b, "}");
    send_message(ERROR, &b, 0);
    free(b.data);
    return 0;
}

static void answer_ok(const char *json)
{
    if (!response_guard(1))
        return;
    struct buf b = {0};
    add(&b, json, strlen(json));
    send_message(OK, &b, 0);
    free(b.data);
}

static void send_error(const char *code, const char *message)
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

static void answer_error(const char *code, const char *message)
{
    char storage[300];
    if (is_canonical_p105() && current_phase() == FINISHING &&
        p105_cancel_finish(storage, sizeof(storage))) {
        record_failure("disk", storage);
        send_error("disk", storage);
        return;
    }
    if (!response_guard(0))
        return;
    send_error(code, message);
}

/* Stop for good: refence first, and make a failed refence the reported failure. */
static void fail(const char *code, const char *format, ...)
{
    va_list args;
    char message[300], storage[300];
    va_start(args, format);
    vsnprintf(message, sizeof(message), format, args);
    va_end(args);
    if (p105_refence(storage, sizeof(storage)))
        record_failure("disk", storage);
    else
        record_failure(code, message);
}

static enum phase current_phase(void)
{
    pthread_mutex_lock(&state_lock);
    enum phase p = phase;
    pthread_mutex_unlock(&state_lock);
    return p;
}

static void *heartbeat_thread(void *unused)
{
    (void)unused;
    for (;;) {
        sleep(1);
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

/* A file in /run/orchard, root's alone, replaced whole. The directory sync makes the rename
 * durable before a caller acts on the file's presence. */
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
    int directory = open(cfg.run, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
    if (directory < 0)
        return -1;
    bad = fsync(directory);
    close(directory);
    return bad ? -1 : 0;
}

/* Keep one exact, protected record across reconnects. A different existing record is refused. */
static int keep_private_exact(const char *name, const void *data, size_t size)
{
    char path[300], part[310];
    struct stat info;
    uid_t owner = cfg.test ? geteuid() : 0;
    join(path, sizeof(path), cfg.run, name);
    snprintf(part, sizeof(part), "%s.part", path);
    if (!lstat(path, &info)) {
        struct buf existing = {0};
        int valid = S_ISREG(info.st_mode) && info.st_uid == owner && info.st_nlink == 1 && !(info.st_mode & 0077) &&
                    !read_file(path, &existing, size + 1) && existing.size == size && !memcmp(existing.data, data, size);
        free(existing.data);
        if (valid)
            return 0;
        errno = EEXIST;
        return -1;
    }
    if (errno != ENOENT)
        return -1;
    int fd = open(part, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0)
        return -1;
    int published = 0;
    int bad = fchmod(fd, 0600) || write_all(fd, data, size) || fsync(fd);
    bad = close(fd) || bad;
    if (!bad) {
        bad = link(part, path);
        published = !bad;
    }
    if (!bad) {
        int directory = open(cfg.run, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
        bad = unlink(part) || directory < 0 || fsync(directory);
        if (directory >= 0)
            close(directory);
    }
    if (bad) {
        int saved = errno;
        unlink(part);
        if (published)
            unlink(path);
        errno = saved;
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
    static const char *reserved[] = {"completion.json", "done", "identity.json", "inspection-required.json",
                                     "plan-intent.json", "plan.json", "receiver-state.json", "timeline", "os-release", "root.map",
                                     "root.discard.intent", "root.discarded", "write.log", "finish.log", "install.log",
                                     "install-usb.log", "install_device.py", "boot-entries", NULL};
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

/* The ECID in an Apple device tree: /chosen's unique-chip-id. P105's valid tree may omit that
 * property, so absence and an invalid or ambiguous tree are separate results. */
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

/* 1 with an ECID, 0 for a valid tree whose sole chosen node omits it, -1 otherwise. */
static int adt_ecid(const unsigned char *data, size_t size, uint64_t *ecid)
{
    struct adt a = {data, size, 0, 100000, 0, 0, 0};
    int root = 0;
    if (size < 8 || size > 16u << 20 || adt_node(&a, 0, 0, &root) || a.position != size ||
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
    if (!f)
        return -1;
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

static int is_canonical_p105(void)
{
    return !strcmp(board, "p105ap");
}

static int phase_has_plan(enum phase value)
{
    return value == PLANNED || value == STREAM_INCOMPLETE || value == FINISHING || value == DONE;
}

static void receiver_state_record(struct buf *record, enum phase value)
{
    add_text(record, "{\"kind\": \"orchard.install-receiver-state.v1\", \"schema\": 1, \"phase\": ");
    add_string(record, phase_names[value]);
    add_text(record, ", \"plan_sha256\": ");
    add_string(record, plan_sha256);
    add_text(record, "}\n");
}

/* Compare one protected receiver record without creating or replacing it. */
static int private_is_exact(const char *name, const void *data, size_t size)
{
    char path[300];
    join(path, sizeof(path), cfg.run, name);
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0)
        return -1;
    struct stat info;
    uid_t owner = cfg.test ? geteuid() : 0;
    unsigned char *actual = grow(NULL, size + 1);
    size_t used = 0;
    int bad = fstat(fd, &info) || !S_ISREG(info.st_mode) || info.st_uid != owner || info.st_nlink != 1 ||
              (info.st_mode & 07777) != 0600;
    while (!bad && used < size + 1) {
        ssize_t got = read(fd, actual + used, size + 1 - used);
        if (got < 0 && errno == EINTR)
            continue;
        if (got < 0) {
            bad = 1;
            break;
        }
        if (!got)
            break;
        used += got;
    }
    bad = close(fd) || bad;
    if (!bad)
        bad = used != size || memcmp(actual, data, size);
    free(actual);
    if (bad) {
        errno = EEXIST;
        return -1;
    }
    return 0;
}

/* state_lock serializes the durable record with its in-memory phase. */
static int p105_phase_is_durable_locked(char *message, size_t size)
{
    if (!is_canonical_p105() || !phase_has_plan(phase))
        return 0;
    struct buf expected = {0};
    receiver_state_record(&expected, phase);
    int bad = !sha_text(plan_sha256) || private_is_exact("receiver-state.json", expected.data, expected.size);
    free(expected.data);
    if (bad)
        snprintf(message, size, "The protected P105 receiver phase or Plan digest is absent or changed");
    return bad ? -1 : 0;
}

static int p105_phase_is_durable(char *message, size_t size)
{
    pthread_mutex_lock(&state_lock);
    int result = p105_phase_is_durable_locked(message, size);
    pthread_mutex_unlock(&state_lock);
    return result;
}

static int p105_done_is_durable(char *message, size_t size)
{
    if (!is_canonical_p105())
        return 0;
    pthread_mutex_lock(&state_lock);
    int result = -1;
    if (phase == DONE)
        result = p105_phase_is_durable_locked(message, size);
    else
        snprintf(message, size, "The protected P105 receiver is no longer done");
    pthread_mutex_unlock(&state_lock);
    return result;
}

/* Persist the guarded phase before making it observable. A current record must stay exact so a
 * later transition cannot replace missing or changed evidence. */
static int set_phase_locked(enum phase next, char *message, size_t size)
{
    message[0] = 0;
    if (is_canonical_p105() && phase_has_plan(next)) {
        if (!sha_text(plan_sha256)) {
            snprintf(message, size, "The accepted Plan has no exact digest");
            return -1;
        }
        if ((next == PLANNED && phase != READY) ||
            (next != PLANNED && (!phase_has_plan(phase) || p105_phase_is_durable_locked(message, size)))) {
            if (!message[0])
                snprintf(message, size, "The protected P105 receiver phase no longer admits this transition");
            return -1;
        }
        struct buf state = {0};
        receiver_state_record(&state, next);
        int bad = write_private("receiver-state.json", state.data, state.size) ||
                  private_is_exact("receiver-state.json", state.data, state.size);
        free(state.data);
        if (bad) {
            snprintf(message, size, "Keeping the protected P105 receiver phase and Plan digest failed: %s",
                     strerror(errno));
            return -1;
        }
    }
    phase = next;
    return 0;
}

static int set_phase(enum phase next, char *message, size_t size)
{
    pthread_mutex_lock(&state_lock);
    int result = set_phase_locked(next, message, size);
    pthread_mutex_unlock(&state_lock);
    return result;
}

static int is_p105(void)
{
    return !strcmp(board, "p105") || is_canonical_p105();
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
    else if ((source == 0 || adt_identity == 0) && !is_canonical_p105())
        snprintf(identity_problem, sizeof(identity_problem), "This device's ECID could not be read from its ADT");
    else {
        if (source == 0 || adt_identity == 0)
            snprintf(device_ecid, sizeof(device_ecid), "%" PRIx64, wanted);
        device_ecid_value = adt_identity == 1 ? ecid : wanted;
        identity_ok = 1;
    }
}

static int boot_id_is_canonical(void)
{
    if (strlen(boot_id) != 36)
        return 0;
    for (int i = 0; i < 36; i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (boot_id[i] != '-')
                return 0;
        } else if (!isdigit((unsigned char)boot_id[i]) && !(boot_id[i] >= 'a' && boot_id[i] <= 'f')) {
            return 0;
        }
    }
    return 1;
}

/* The same decision that admits this receiver publishes its boot-bound identity. Link gives the
 * completed file its name without replacing any record another process or boot left behind. */
static int publish_identity(void)
{
    static const char final[] = "identity.json", part[] = "identity.json.part";
    struct stat info;
    uid_t owner = cfg.test ? geteuid() : 0;
    struct buf record = {0};
    int directory = -1, fd = -1, part_created = 0, published = 0, result = -1;

    if (!identity_ok || !device_ecid_value || !boot_id_is_canonical()) {
        errno = EINVAL;
        return -1;
    }
    directory = open(cfg.run, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (directory < 0 || fstat(directory, &info) || !S_ISDIR(info.st_mode) || info.st_uid != owner ||
        (info.st_mode & 0022)) {
        errno = EACCES;
        goto out;
    }
    add_text(&record, "{\"profile\": ");
    add_string(&record, board);
    addf(&record, ", \"ecid\": %" PRIu64 ", \"boot_id\": ", device_ecid_value);
    add_string(&record, boot_id);
    add_text(&record, "}");
    fd = openat(directory, part, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
    if (fd < 0)
        goto out;
    part_created = 1;
    if (fchmod(fd, 0600) || write_all(fd, record.data, record.size) || fsync(fd))
        goto out;
    if (close(fd)) {
        fd = -1;
        goto out;
    }
    fd = -1;
    if (linkat(directory, part, directory, final, 0))
        goto out;
    published = 1;
    if (unlinkat(directory, part, 0)) {
        int saved = errno;
        unlinkat(directory, final, 0);
        errno = saved;
        goto out;
    }
    part_created = 0;
    if (fsync(directory))
        goto out;
    result = 0;
out:
    {
        int saved = errno;
        if (fd >= 0)
            close(fd);
        if (result && published)
            unlinkat(directory, final, 0);
        if (result && part_created)
            unlinkat(directory, part, 0);
        if (directory >= 0)
            close(directory);
        free(record.data);
        errno = saved;
    }
    return result;
}

/* --- the disk ------------------------------------------------------------------------------- */

/* nvme<N>n1 (A9 and later) or asp<N>n1 (A7-A8X): the first namespace, where iOS and Linux live.
 * applesftl<N> on the 32-bit boards: the flash behind its translation layer. */
static int internal_disk(const char *name)
{
    int flash = !strncmp(name, "applesftl", 9);
    const char *p = flash ? name + 9 : !strncmp(name, "nvme", 4) ? name + 4 : !strncmp(name, "asp", 3) ? name + 3 : NULL;
    if (!p || !isdigit((unsigned char)*p))
        return 0;
    while (isdigit((unsigned char)*p))
        p++;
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

static void node_path(char *out, size_t size, int number)
{
    size_t n = strlen(cfg.disk);
    snprintf(out, size, isdigit((unsigned char)cfg.disk[n - 1]) ? "%sp%d" : "%s%d", cfg.disk, number);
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

static int pwrite_exact_at(int fd, const void *data, size_t size, uint64_t offset)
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

static int write_exact_at(int fd, const void *data, size_t size, uint64_t offset)
{
    if (cfg.test && exists(cfg.run, "inject-write-failure")) {
        storage_trace("write-failed", cfg.disk);
        errno = EIO;
        return -1;
    }
    if (is_canonical_p105())
        storage_trace("write", cfg.disk);
    return pwrite_exact_at(fd, data, size, offset);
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
 * and writes a new header only where it leaves every existing entry and every taken chunk as it is. */

#define LWVM_HEADER 4096
#define LWVM_FREE 0xf111
#define LWVM_DESCRIPTORS 0x200
#define LWVM_DESCRIPTOR 128
#define LWVM_MAP 0x800
#define LWVM_MAP_WORDS 1024
#define LWVM_MOST_PARTITIONS 8
#define LWVM_BOOT_BYTES (512ull << 20)
#define LWVM_MIN_ROOT_BYTES (8ull << 30)
static const unsigned char LWVM_MAGIC[16] = {0x6a, 0x90, 0x88, 0xcf, 0x8a, 0xfd, 0x63, 0x0a,
                                             0xe3, 0x51, 0xe2, 0x48, 0x87, 0xe0, 0xb9, 0x8b};

struct lwvm { unsigned char header[LWVM_HEADER]; uint64_t media, chunk; unsigned sector; char sha[65]; };
struct lwvm_planned {
    struct lwvm live;
    long long root_number, root_start, root_blocks, boot_number, boot_start, boot_blocks;
    int root_create, root_split, boot_create, had, have;
    uint32_t volume_id;
    unsigned char next[LWVM_HEADER];
    char proposed_sha[65];
};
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

/* The partitions the kernel added on the disk: number, start and size in 512-byte sectors.
 * Tests list them in DIR/partitions, one "NUMBER START SECTORS" per line. */
static int kernel_partitions(struct seen *out, int most)
{
    int count = 0;
    if (cfg.test) {
        char path[400];
        struct buf b = {0};
        join(path, sizeof(path), cfg.dir, "partitions");
        if (!read_file(path, &b, 65536)) {
            add(&b, "", 1);
            for (char *line = b.data; line && *line && count < most; line = strchr(line, '\n') ? strchr(line, '\n') + 1 : NULL)
                if (sscanf(line, "%d %" SCNu64 " %" SCNu64, &out[count].number, &out[count].start, &out[count].sectors) == 3)
                    count++;
        }
        free(b.data);
        return count;
    }
    const char *name = strrchr(cfg.disk, '/') + 1;
    char directory[300];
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

/* --- P105 write fence ---------------------------------------------------------------------- */

static void storage_trace(const char *operation, const char *path)
{
    if (!cfg.test)
        return;
    char record[300];
    join(record, sizeof(record), cfg.run, "storage-operations");
    FILE *f = fopen(record, "a");
    if (f) {
        fprintf(f, "%s %s\n", operation, path ? strrchr(path, '/') + 1 : "-");
        fclose(f);
    }
}

static int block_readonly(const char *path, int *value)
{
    if (cfg.test) {
        char sidecar[400], parent_sidecar[400], text[32], parent[32];
        snprintf(sidecar, sizeof(sidecar), "%s.ro", path);
        first_line(sidecar, text, sizeof(text));
        if (strcmp(text, "0") && strcmp(text, "1")) {
            errno = EIO;
            return -1;
        }
        *value = text[0] - '0';
        if (strcmp(path, cfg.disk)) {
            snprintf(parent_sidecar, sizeof(parent_sidecar), "%s.ro", cfg.disk);
            first_line(parent_sidecar, parent, sizeof(parent));
            if (!strcmp(parent, "1"))
                *value = 1;
        }
        return 0;
    }
#ifdef __linux__
    int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    int result = fd < 0 ? -1 : ioctl(fd, BLKROGET, value);
    if (fd >= 0)
        close(fd);
    return result;
#else
    (void)path; (void)value;
    errno = ENOTSUP;
    return -1;
#endif
}

static int set_block_readonly(const char *path, int value)
{
    storage_trace(value ? "setro" : "setrw", path);
    if (cfg.test) {
        const char *failure = value ? (p105_access == P105_FENCED ? "inject-child-fence-failure"
                                                                   : "inject-refence-failure")
                                    : "inject-setrw-failure";
        const char *unchanged = value ? (p105_access == P105_FENCED ? "inject-child-fence-no-effect"
                                                                     : "inject-refence-no-effect")
                                      : "inject-setrw-no-effect";
        if (exists(cfg.run, failure)) {
            errno = EIO;
            return -1;
        }
        if (exists(cfg.run, unchanged))
            return 0;
        char sidecar[400];
        snprintf(sidecar, sizeof(sidecar), "%s.ro", path);
        FILE *f = fopen(sidecar, "w");
        if (!f)
            return -1;
        int bad = fprintf(f, "%d\n", value) < 0 || fflush(f) || fsync(fileno(f));
        bad = fclose(f) || bad;
        return bad ? -1 : 0;
    }
#ifdef __linux__
    int fd = open(path, O_RDONLY | O_NONBLOCK | O_CLOEXEC);
    int result = fd < 0 ? -1 : ioctl(fd, BLKROSET, &value);
    if (fd >= 0)
        close(fd);
    return result;
#else
    (void)path; (void)value;
    errno = ENOTSUP;
    return -1;
#endif
}

static int p105_exact_disk(void)
{
    return cfg.test || !strcmp(cfg.disk, "/dev/applesftl0");
}

static int p105_partitions_fenced(int repair, char *message, size_t size)
{
    struct seen parts[16];
    int count = kernel_partitions(parts, 16), bad = count < 1;
    for (int i = 0; i < count; i++) {
        char path[300];
        int readonly = 0;
        node_path(path, sizeof(path), parts[i].number);
        int transition_failed = repair && set_block_readonly(path, 1);
        int observation_failed = block_readonly(path, &readonly);
        if (transition_failed || observation_failed || !readonly)
            bad = 1;
    }
    if (bad)
        snprintf(message, size, "P105 partitions could not all be verified read-only");
    return bad ? -1 : 0;
}

static int p105_inspection_locked(const char *reason)
{
    p105_access = P105_INSPECTION_REQUIRED;
    char message[300];
    snprintf(message, sizeof(message), "%s; media inspection required", reason);
    struct buf record = {0};
    add_text(&record, "{\"kind\": \"orchard.install-inspection-required.v1\", \"boot_id\": ");
    add_string(&record, boot_id);
    add_text(&record, ", \"reason\": ");
    add_string(&record, message);
    add_text(&record, "}\n");
    int bad = !p105_inspection_published &&
              keep_private_exact("inspection-required.json", record.data, record.size);
    if (!bad)
        p105_inspection_published = 1;
    free(record.data);
    if (bad)
        snprintf(error_message, sizeof(error_message),
                 "Publishing P105 inspection-required evidence failed: %s; media inspection required",
                 strerror(errno));
    else
        snprintf(error_message, sizeof(error_message), "%s", message);
    return bad ? -1 : 0;
}

/* Caller holds storage_lock. Child local flags have to be set and checked before the parent flag:
 * a read-only parent makes BLKROGET hide a writable child flag until the parent becomes writable. */
static int p105_refence_locked(char *message, size_t size)
{
    int bad = 0, readonly = 0, already_inspection = p105_access == P105_INSPECTION_REQUIRED;
    if (!p105_exact_disk()) {
        snprintf(message, size, "P105 recovery selected an unexpected internal disk");
        p105_inspection_locked(message);
        snprintf(message, size, "%s", error_message);
        return -1;
    }
    if (p105_partitions_fenced(1, message, size))
        bad = 1;
    if (set_block_readonly(cfg.disk, 1))
        bad = 1;
    if (block_readonly(cfg.disk, &readonly) || !readonly)
        bad = 1;
    if (bad) {
        snprintf(message, size, "P105 storage could not be refenced");
        p105_inspection_locked(message);
        snprintf(message, size, "%s", error_message);
        return -1;
    }
    if (already_inspection) {
        snprintf(message, size, "%s", error_message[0] ? error_message : "P105 media inspection is required");
        return -1;
    }
    p105_access = P105_FENCED;
    return 0;
}

static int p105_refence(char *message, size_t size)
{
    if (!is_canonical_p105() || !cfg.disk[0] || !p105_managed)
        return 0;
    pthread_mutex_lock(&storage_lock);
    int result = p105_refence_locked(message, size);
    pthread_mutex_unlock(&storage_lock);
    return result;
}

static int p105_install_writable(void)
{
    if (!is_canonical_p105())
        return 0;
    pthread_mutex_lock(&storage_lock);
    int result = p105_access == P105_INSTALL_WRITE;
    pthread_mutex_unlock(&storage_lock);
    return result;
}

static int p105_parent_writable(char *message, size_t size)
{
    pthread_mutex_lock(&storage_lock);
    p105_managed = 1;
    int readonly = 0, bad = 0;
    if (p105_access == P105_INSPECTION_REQUIRED) {
        snprintf(message, size, "%s", error_message);
        bad = 1;
    } else if (!p105_exact_disk() || block_readonly(cfg.disk, &readonly) || !readonly ||
               p105_partitions_fenced(1, message, size)) {
        snprintf(message, size, "P105 storage was not fenced before Plan");
        bad = 1;
    } else if (set_block_readonly(cfg.disk, 0) || block_readonly(cfg.disk, &readonly) || readonly ||
               p105_partitions_fenced(0, message, size)) {
        snprintf(message, size, "P105 storage did not enter the bounded Plan write state");
        if (p105_refence_locked(message, size))
            bad = 1;
        else
            bad = 1;
    } else {
        p105_access = P105_PLAN_WRITE;
    }
    pthread_mutex_unlock(&storage_lock);
    return bad ? -1 : 0;
}

/* The table updater runs with the whole hierarchy read-only. After its checked reread, preserve
 * every child's local flag while inherited parent protection is removed, then open only p4 for the
 * bounded FAT initialization. The parent is never an ordinary table-write descriptor on P105. */
static int p105_boot_writable(const char *root, const char *boot, char *message, size_t size)
{
    pthread_mutex_lock(&storage_lock);
    p105_managed = 1;
    int readonly = 0, bad = 0;
    struct seen parts[16];
    int count = kernel_partitions(parts, 16), exact = count == 4;
    unsigned found = 0;
    for (int i = 0; i < count; i++) {
        if (parts[i].number >= 1 && parts[i].number <= 4)
            found |= 1u << parts[i].number;
        else
            exact = 0;
    }
    exact = exact && found == 0x1e && !strcmp(root, "/dev/applesftl0p3") &&
            !strcmp(boot, "/dev/applesftl0p4");
    if (cfg.test) {
        char expected_root[300], expected_boot[300];
        snprintf(expected_root, sizeof(expected_root), "%s/disk3", cfg.dir);
        snprintf(expected_boot, sizeof(expected_boot), "%s/disk4", cfg.dir);
        exact = count == 4 && found == 0x1e && !strcmp(root, expected_root) &&
                !strcmp(boot, expected_boot);
    }
    if (p105_access == P105_INSPECTION_REQUIRED) {
        snprintf(message, size, "%s", error_message);
        bad = 1;
    } else if (!p105_exact_disk() || !exact || block_readonly(cfg.disk, &readonly) || !readonly ||
               p105_partitions_fenced(1, message, size)) {
        snprintf(message, size, "P105 p3/p4 were not locally fenced after the table update");
        bad = 1;
    } else if (set_block_readonly(cfg.disk, 0) || block_readonly(cfg.disk, &readonly) || readonly ||
               p105_partitions_fenced(0, message, size)) {
        snprintf(message, size, "P105 children did not remain read-only when the parent write window opened");
        bad = 1;
    } else if (set_block_readonly(boot, 0) || block_readonly(boot, &readonly) || readonly) {
        snprintf(message, size, "P105 XBOOTLDR did not enter its bounded FAT write state");
        bad = 1;
    } else {
        count = kernel_partitions(parts, 16);
        for (int i = 0; i < count; i++) {
            char path[300];
            node_path(path, sizeof(path), parts[i].number);
            int expected = parts[i].number == 4 ? 0 : 1;
            if (block_readonly(path, &readonly) || readonly != expected)
                bad = 1;
        }
        if (count != 4)
            bad = 1;
        if (bad)
            snprintf(message, size, "P105 exposed a partition outside the bounded XBOOTLDR write state");
        else
            p105_access = P105_PLAN_WRITE;
    }
    if (bad && p105_access != P105_INSPECTION_REQUIRED) {
        char reason[300], refence[300];
        snprintf(reason, sizeof(reason), "%s", message);
        if (p105_refence_locked(refence, sizeof(refence)))
            snprintf(message, size, "%s", refence);
        else
            snprintf(message, size, "%s", reason);
    }
    pthread_mutex_unlock(&storage_lock);
    return bad ? -1 : 0;
}

static int open_p105_boot(const char *path, char *message, size_t size)
{
    storage_trace("open-rw", path);
    if (cfg.test && exists(cfg.run, "inject-open-rw-failure")) {
        errno = EIO;
        snprintf(message, size, "Opening %s failed: %s", path, strerror(errno));
        return -1;
    }
    int fd = open(cfg.test ? cfg.disk : path, O_RDWR | O_CLOEXEC);
    if (fd < 0)
        snprintf(message, size, "Opening %s failed: %s", path, strerror(errno));
    return fd;
}

static int p105_install_partitions_writable(char *message, size_t size)
{
    if (p105_parent_writable(message, size))
        return -1;
    pthread_mutex_lock(&storage_lock);
    int bad = 0, readonly = 1;
    const char *paths[2] = {root_node, boot_node};
    for (int i = 0; i < 2; i++) {
        if (!paths[i][0])
            continue;
        if (set_block_readonly(paths[i], 0) || block_readonly(paths[i], &readonly) || readonly)
            bad = 1;
    }
    struct seen parts[16];
    int count = kernel_partitions(parts, 16);
    for (int i = 0; i < count; i++) {
        char path[300];
        node_path(path, sizeof(path), parts[i].number);
        int allowed = !strcmp(path, root_node) || (boot_node[0] && !strcmp(path, boot_node));
        if (block_readonly(path, &readonly) || readonly == allowed)
            bad = 1;
    }
    if (bad) {
        snprintf(message, size, "P105 planned partitions did not enter the bounded install write state");
        p105_refence_locked(message, size);
    } else {
        p105_access = P105_INSTALL_WRITE;
    }
    pthread_mutex_unlock(&storage_lock);
    return bad ? -1 : 0;
}

static void p105_require_inspection(const char *reason)
{
    if (!is_canonical_p105())
        return;
    pthread_mutex_lock(&storage_lock);
    p105_managed = 1;
    p105_inspection_locked(reason);
    char ignored[300];
    p105_refence_locked(ignored, sizeof(ignored));
    pthread_mutex_unlock(&storage_lock);
}

/* A finisher that misses its cleanup deadline may still be running. Record terminal uncertainty
 * without changing block state underneath that worker; the worker fences when it reaches cleanup. */
static void p105_mark_inspection(const char *reason, char *message, size_t size)
{
    pthread_mutex_lock(&storage_lock);
    p105_managed = 1;
    p105_inspection_locked(reason);
    snprintf(message, size, "%s", error_message);
    pthread_mutex_unlock(&storage_lock);
}

static void p105_finish_begin(void)
{
    if (!is_canonical_p105())
        return;
    pthread_mutex_lock(&finish_lock);
    finish_active = 1;
    finish_cancel = 0;
    finish_storage_safe = 0;
    finish_committed = 0;
    pthread_mutex_unlock(&finish_lock);
}

static int p105_finish_cancelled(void)
{
    if (!is_canonical_p105())
        return 0;
    pthread_mutex_lock(&finish_lock);
    int result = finish_cancel;
    pthread_mutex_unlock(&finish_lock);
    return result;
}

static void p105_finish_safe(void)
{
    if (!is_canonical_p105())
        return;
    pthread_mutex_lock(&finish_lock);
    finish_storage_safe = 1;
    pthread_cond_broadcast(&finish_changed);
    pthread_mutex_unlock(&finish_lock);
}

static void p105_finish_commit(void)
{
    if (!is_canonical_p105())
        return;
    pthread_mutex_lock(&finish_lock);
    finish_committed = 1;
    pthread_cond_broadcast(&finish_changed);
    pthread_mutex_unlock(&finish_lock);
}

static void p105_finish_end(void)
{
    if (!is_canonical_p105())
        return;
    pthread_mutex_lock(&finish_lock);
    finish_active = 0;
    pthread_cond_broadcast(&finish_changed);
    pthread_mutex_unlock(&finish_lock);
}

static int p105_finish_pending(void)
{
    if (!is_canonical_p105())
        return 0;
    pthread_mutex_lock(&finish_lock);
    int result = finish_active && !finish_storage_safe;
    pthread_mutex_unlock(&finish_lock);
    return result;
}

static int p105_completion_ready(void)
{
    if (!is_canonical_p105())
        return 0;
    pthread_mutex_lock(&finish_lock);
    int result = finish_committed && finish_storage_safe && !finish_active;
    pthread_mutex_unlock(&finish_lock);
    return result;
}

/* Ask the detached finisher to stop at a defined boundary. A session waits for the worker to
 * unmount, fence, publish its final phase and stop before a reconnect can observe that phase. */
static int p105_cancel_finish(char *message, size_t size)
{
    if (!is_canonical_p105())
        return 0;
    pthread_mutex_lock(&finish_lock);
    if (!finish_active) {
        pthread_mutex_unlock(&finish_lock);
        return 0;
    }
    finish_cancel = 1;
    pthread_cond_broadcast(&finish_changed);
    struct timespec deadline;
    clock_gettime(CLOCK_REALTIME, &deadline);
    deadline.tv_sec += cfg.test ? 12 : 30;
    int waited = 0;
    while (finish_active && waited != ETIMEDOUT)
        waited = pthread_cond_timedwait(&finish_changed, &finish_lock, &deadline);
    int safe = finish_storage_safe, active = finish_active;
    pthread_mutex_unlock(&finish_lock);
    if (safe && !active)
        return 0;
    p105_mark_inspection(safe ? "P105 finishing did not stop after its fenced cleanup boundary"
                              : "P105 finishing did not reach a fenced cleanup boundary before the deadline",
                         message, size);
    return -1;
}

static int keep_p105_plan_intent(const char *text, size_t text_size, const struct lwvm_planned *planned,
                                 char *message, size_t size)
{
    struct sha hash;
    char plan_sha[65];
    sha_init(&hash);
    sha_update(&hash, text, text_size);
    sha_hex(&hash, plan_sha);
    struct buf record = {0};
    add_text(&record, "{\"kind\": \"orchard.install-plan-intent.v1\", \"schema\": 1, \"profile\": \"p105ap\", "
                      "\"ecid\": ");
    addf(&record, "%" PRIu64, device_ecid_value);
    add_text(&record, ", \"boot_id\": ");
    add_string(&record, boot_id);
    add_text(&record, ", \"disk\": ");
    add_string(&record, cfg.disk);
    add_text(&record, ", \"preimage_sha256\": ");
    add_string(&record, planned->live.sha);
    add_text(&record, ", \"proposed_sha256\": ");
    add_string(&record, planned->proposed_sha);
    add_text(&record, ", \"plan_bytes\": ");
    addf(&record, "%zu", text_size);
    add_text(&record, ", \"plan_sha256\": ");
    add_string(&record, plan_sha);
    add_text(&record, "}\n");
    if (keep_private_exact("plan-intent.json", record.data, record.size)) {
        snprintf(message, size, "Keeping the exact P105 Plan intent failed: %s", strerror(errno));
        free(record.data);
        return -1;
    }
    free(p105_intent_record);
    p105_intent_record = record.data;
    p105_intent_size = record.size;
    snprintf(p105_proposed_sha, sizeof(p105_proposed_sha), "%s", planned->proposed_sha);
    storage_trace("intent", cfg.disk);
    return 0;
}

static int p105_intent_is_durable(char *message, size_t size)
{
    if (!p105_intent_record || !p105_intent_size || !p105_proposed_sha[0] ||
        keep_private_exact("plan-intent.json", p105_intent_record, p105_intent_size)) {
        snprintf(message, size, "The exact P105 Plan intent is absent or changed");
        return -1;
    }
    return 0;
}

static int p105_admit_stream(char *message, size_t size)
{
    if (!is_canonical_p105())
        return 0;
    if (p105_phase_is_durable(message, size))
        return -2;
    if (p105_intent_is_durable(message, size))
        return -1;
    int fd = open_disk(O_RDONLY, message, size);
    struct lwvm live;
    if (fd < 0)
        return -1;
    int bad = read_lwvm(fd, &live, message, size) || strcmp(live.sha, p105_proposed_sha);
    close(fd);
    if (bad) {
        snprintf(message, size, "The live P105 LwVM header is not the admitted Plan proposal");
        return -1;
    }
    long long root_number, root_start, root_blocks, boot_number = 0, boot_start = 0, boot_blocks = 0;
    struct json *root = jobj(&plan, "root"), *boot = jobj(&plan, "boot");
    if (!root || jint(root, "number", &root_number) || jint(root, "start", &root_start) ||
        jint(root, "blocks", &root_blocks) ||
        !kernel_has(root_number, root_start, root_blocks, live.sector)) {
        snprintf(message, size, "The planned P105 root partition is not registered exactly");
        return -1;
    }
    if (boot && (jint(boot, "number", &boot_number) || jint(boot, "start", &boot_start) ||
                 jint(boot, "blocks", &boot_blocks) ||
                 !kernel_has(boot_number, boot_start, boot_blocks, live.sector))) {
        snprintf(message, size, "The planned P105 boot partition is not registered exactly");
        return -1;
    }
    node_path(root_node, sizeof(root_node), root_number);
    boot_node[0] = 0;
    if (boot)
        node_path(boot_node, sizeof(boot_node), boot_number);
    if (p105_install_partitions_writable(message, size))
        return -1;
    storage_trace("install-write", cfg.disk);
    return 0;
}

/* Inspect on an LwVM disk: the header as it is, for the host to read, and what the kernel made
 * of it (the kernel's reader skips a partition whose chunks are scattered). */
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
    add_text(&b, "\"}, \"kernel\": [");
    struct seen found[16];
    int count = kernel_partitions(found, 16);
    for (int i = 0; i < count; i++) {
        addf(&b, "%s{\"number\": %d, \"start\": %" PRIu64 ", \"sectors\": %" PRIu64, i ? ", " : "", found[i].number,
             found[i].start, found[i].sectors);
        probe(fd, found[i].start * 512, &b);
        add_text(&b, "}");
    }
    add_text(&b, "]}");
    send_message(OK, &b, 0);
    free(b.data);
}

static int open_disk(int flags, char *message, size_t size)
{
    if (find_disk(message, size))
        return -1;
    if ((flags & O_ACCMODE) == O_RDWR && is_canonical_p105()) {
        storage_trace("open-rw", cfg.disk);
        if (cfg.test && exists(cfg.run, "inject-open-rw-failure")) {
            errno = EIO;
            snprintf(message, size, "Opening %s failed: %s", cfg.disk, strerror(errno));
            return -1;
        }
    }
    int fd = open(cfg.disk, flags | O_CLOEXEC);
    if (fd < 0)
        snprintf(message, size, "Opening %s failed: %s", cfg.disk, strerror(errno));
    return fd;
}

/* Make one checked byte range unmapped. Tests keep the call in their command transcript because a
 * regular file cannot model the flash translation layer's discard journal. */
static int discard_range(int fd, uint64_t offset, uint64_t length, char *message, size_t size)
{
    uint64_t bytes = disk_bytes(fd);
    if (!length || ((offset | length) & 4095) || offset > bytes || length > bytes - offset) {
        snprintf(message, size, "The planned root discard range is invalid");
        return -1;
    }
    if (cfg.test) {
        char path[300];
        join(path, sizeof(path), cfg.dir, "calls");
        int out = open(path, O_WRONLY | O_CREAT | O_APPEND | O_CLOEXEC, 0600);
        if (out < 0)
            goto record_failed;
        char line[700];
        int count = snprintf(line, sizeof(line), "blkdiscard %s %" PRIu64 " %" PRIu64 "\n", cfg.disk, offset, length);
        int bad = count < 0 || (size_t)count >= sizeof(line) || write_all(out, line, count) || fsync(out);
        int saved = errno;
        close(out);
        errno = saved;
        if (!bad)
            return 0;
record_failed:
        snprintf(message, size, "Recording the root discard failed: %s", strerror(errno));
        return -1;
    }
#ifdef BLKDISCARD
    uint64_t range[2] = {offset, length};
    if (!ioctl(fd, BLKDISCARD, range) && !fsync(fd))
        return 0;
    snprintf(message, size, "Discarding the planned root range failed: %s", strerror(errno));
#else
    errno = EOPNOTSUPP;
    snprintf(message, size, "The recovery kernel has no block discard support");
#endif
    return -1;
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
    long long root_start, root_blocks, boot_start, boot_blocks, remove_number;
    const char *root_partuuid, *root_label, *boot_partuuid, *remove_partuuid;
    int boot_create;
    uint32_t volume_id;
};

static int text_ok(const char *s, size_t max)
{
    return s && *s && strlen(s) <= max && !strpbrk(s, "\n\r");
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
    if (!disk || !boot || (jstr(disk, "table") && strcmp(jstr(disk, "table"), "gpt"))) {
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
    /* Ranges the new partitions may take: free space, and the one replaced Linux partition. */
    struct range allowed[131];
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
            found |= same_guid(g->parts[i].partuuid, out->boot_partuuid) && same_guid(g->parts[i].type, XBOOTLDR);
        if (!found)
            MISMATCH("The boot partition to reuse is missing");
    }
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
    int numbers[2], wanted = 1 + pl->boot_create, found = 0;
    for (int number = 1; number <= 128 && found < 2; number++) {
        int used = 0;
        for (int i = 0; i < g->nparts; i++)
            used |= g->parts[i].number == number && !(pl->remove_partuuid && number == pl->remove_number);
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

/* An identifier as LwVM stores it: sixteen bytes in network order. */
static void lwvm_uuid_text(const unsigned char *b, char out[37])
{
    snprintf(out, 37, "%02x%02x%02x%02x-%02x%02x-%02x%02x-%02x%02x-%02x%02x%02x%02x%02x%02x", b[0], b[1], b[2], b[3],
             b[4], b[5], b[6], b[7], b[8], b[9], b[10], b[11], b[12], b[13], b[14], b[15]);
}

/* LwVM stores UUIDs in network order, unlike GPT's mixed-endian fields. */
static int lwvm_uuid_bytes(const char *text, unsigned char out[16])
{
    if (!text || strlen(text) != 36)
        return -1;
    int byte = 0, high = -1;
    for (int i = 0; i < 36; i++) {
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (text[i] != '-')
                return -1;
            continue;
        }
        int c = tolower((unsigned char)text[i]);
        int value = isdigit(c) ? c - '0' : c >= 'a' && c <= 'f' ? c - 'a' + 10 : -1;
        if (value < 0)
            return -1;
        if (high < 0)
            high = value;
        else {
            if (byte >= 16)
                return -1;
            out[byte++] = high << 4 | value;
            high = -1;
        }
    }
    return byte == 16 && high < 0 ? 0 : -1;
}

static int multiply_u64(uint64_t left, uint64_t right, uint64_t *product)
{
    if (right && left > UINT64_MAX / right)
        return -1;
    *product = left * right;
    return 0;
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

/* Whether entry NUMBER is PARTUUID over BYTES, mapped from physical chunk FIRST in order. The
 * final chunk may be partial; it remains owned by the entry. */
static int lwvm_entry_is(const unsigned char *header, int number, const char *partuuid, uint64_t first, uint64_t bytes,
                         uint64_t chunk)
{
    const unsigned char *raw = header + 0x200 + (number - 1) * 128;
    char text[37];
    if (!bytes || !chunk || bytes > UINT64_MAX - (chunk - 1))
        return 0;
    uint64_t chunks = (bytes + chunk - 1) / chunk;
    lwvm_uuid_text(raw + 16, text);
    if (!partuuid || le64(raw + 40) < le64(raw + 32) || strcasecmp(text, partuuid) ||
        le64(raw + 40) - le64(raw + 32) != bytes || first > UINT64_MAX - chunks)
        return 0;
    uint64_t owned = 0;
    for (int physical = 0; physical < LWVM_MAP_WORDS; physical++) {
        unsigned word = header[0x800 + physical * 2] | header[0x801 + physical * 2] << 8;
        if ((int)(word >> 12) != number - 1)
            continue;
        if ((uint64_t)physical < first || (uint64_t)physical >= first + chunks || (word & 0xfff) != physical - first)
            return 0;
        owned++;
    }
    return owned == chunks;
}

static int zero_bytes(const unsigned char *bytes, size_t count)
{
    for (size_t i = 0; i < count; i++)
        if (bytes[i])
            return 0;
    return 1;
}

/* NEXT may differ from OLD only by shortening the final Linux descriptor and assigning its whole
 * physical tail chunks to one appended XBOOTLDR descriptor. The plan's starts are physical byte
 * offsets; descriptor ranges are LwVM's independent virtual byte ranges. */
static int lwvm_only_splits_linux_tail(const unsigned char *old, const unsigned char *next,
                                       int root_number, int boot_number, const char *root_uuid,
                                       const char *boot_uuid, uint64_t root_physical, uint64_t root_bytes,
                                       uint64_t boot_physical, uint64_t boot_bytes, uint64_t media,
                                       uint64_t chunk, char *message, size_t size, int *old_count, int *new_count)
{
#define SPLIT_BAD(...) do { snprintf(message, size, __VA_ARGS__); return 0; } while (0)
    if (!chunk || !media || root_physical % chunk || boot_physical % chunk || !root_bytes || !boot_bytes ||
        boot_bytes % chunk || root_bytes < LWVM_MIN_ROOT_BYTES || root_bytes > UINT64_MAX - (chunk - 1) ||
        boot_bytes > UINT64_MAX - (chunk - 1))
        SPLIT_BAD("The LwVM split ranges are unaligned or leave too little root space");
    uint64_t root_chunks = (root_bytes + chunk - 1) / chunk, boot_chunks = boot_bytes / chunk;
    uint64_t expected_boot_chunks = LWVM_BOOT_BYTES / chunk + !!(LWVM_BOOT_BYTES % chunk), expected_boot_bytes;
    if (!expected_boot_chunks || multiply_u64(expected_boot_chunks, chunk, &expected_boot_bytes) ||
        boot_bytes != expected_boot_bytes || root_bytes > UINT64_MAX - boot_bytes)
        SPLIT_BAD("The XBOOTLDR split is not the planned 512 MiB rounded to whole chunks");
    uint64_t source_bytes = root_bytes + boot_bytes;
    if (source_bytes > UINT64_MAX - (chunk - 1))
        SPLIT_BAD("The LwVM source range overflows");
    uint64_t source_chunks = (source_bytes + chunk - 1) / chunk;
    if (root_chunks > UINT64_MAX - boot_chunks || root_chunks + boot_chunks != source_chunks)
        SPLIT_BAD("The LwVM split does not preserve the root's partial final chunk");
    uint64_t root_first = root_physical / chunk, boot_first = boot_physical / chunk;
    if (root_first > UINT64_MAX - root_chunks || root_first + root_chunks != boot_first ||
        boot_first > UINT64_MAX - boot_chunks)
        SPLIT_BAD("The LwVM root and XBOOTLDR physical ranges are not adjacent whole chunks");
    uint64_t media_chunks = media / chunk;
    if (boot_first + boot_chunks > media_chunks || boot_first + boot_chunks > LWVM_MAP_WORDS || media_chunks <= 8)
        SPLIT_BAD("The LwVM split exceeds the medium or allocation map");

    *old_count = le32(old + 0x28);
    *new_count = le32(next + 0x28);
    if (*old_count < 1 || *old_count >= LWVM_MOST_PARTITIONS || *new_count != *old_count + 1 ||
        root_number != *old_count || boot_number != *new_count || !root_uuid || !boot_uuid || !lwvm_sound(next))
        SPLIT_BAD("The LwVM split does not append one descriptor after the final root");
    if (zero_bytes(old + 0x10, 16))
        SPLIT_BAD("The LwVM medium identity is zero");
    size_t destination = LWVM_DESCRIPTORS + (size_t)*old_count * LWVM_DESCRIPTOR;
    if (!zero_bytes(old + destination, LWVM_DESCRIPTOR))
        SPLIT_BAD("The LwVM split destination descriptor is not zero");

    uint64_t begins[LWVM_MOST_PARTITIONS], ends[LWVM_MOST_PARTITIONS], partition_bytes[LWVM_MOST_PARTITIONS];
    unsigned needed[LWVM_MOST_PARTITIONS] = {0}, owned[LWVM_MOST_PARTITIONS] = {0};
    unsigned char logical_seen[LWVM_MOST_PARTITIONS][LWVM_MAP_WORDS] = {{0}};
    uint64_t virtual_end = (media_chunks - 8) * chunk;
    if (virtual_end > UINT64_MAX - 2 * LWVM_HEADER - 0x4000)
        SPLIT_BAD("The LwVM virtual range overflows");
    virtual_end += 2 * LWVM_HEADER + 0x4000;
    uint64_t highest_end = 0;
    for (int i = 0; i < *old_count; i++) {
        const unsigned char *raw = old + LWVM_DESCRIPTORS + i * LWVM_DESCRIPTOR;
        char existing_type[37];
        lwvm_uuid_text(raw, existing_type);
        if (!strcasecmp(existing_type, XBOOTLDR))
            SPLIT_BAD("The LwVM table already has an XBOOTLDR entry");
        begins[i] = le64(raw + 32);
        ends[i] = le64(raw + 40);
        if (zero_bytes(raw, 16) || zero_bytes(raw + 16, 16) || begins[i] < LWVM_HEADER || begins[i] >= ends[i] ||
            ends[i] > media || begins[i] % LWVM_HEADER || ends[i] % LWVM_HEADER || ends[i] > virtual_end)
            SPLIT_BAD("An existing LwVM descriptor has an invalid identity or range");
        for (int j = 0; j < i; j++) {
            const unsigned char *other = old + LWVM_DESCRIPTORS + j * LWVM_DESCRIPTOR;
            if (!memcmp(raw + 16, other + 16, 16) || (begins[i] < ends[j] && ends[i] > begins[j]))
                SPLIT_BAD("Existing LwVM descriptors repeat an identity or overlap");
        }
        partition_bytes[i] = ends[i] - begins[i];
        if (partition_bytes[i] > UINT64_MAX - (chunk - 1))
            SPLIT_BAD("An existing LwVM partition size overflows");
        uint64_t chunks = (partition_bytes[i] + chunk - 1) / chunk;
        if (!chunks || chunks > LWVM_MAP_WORDS)
            SPLIT_BAD("An existing LwVM partition has unsupported chunk coverage");
        needed[i] = chunks;
        if (ends[i] > highest_end)
            highest_end = ends[i];
    }
    for (int physical = 0; physical < LWVM_MAP_WORDS; physical++) {
        unsigned word = old[LWVM_MAP + physical * 2] | old[LWVM_MAP + physical * 2 + 1] << 8;
        unsigned owner = word >> 12, logical = word & 0xfff;
        if (owner == 15) {
            int known = (physical == 0 && word == 0xf000) ||
                        (physical > 0 && (uint64_t)physical < media_chunks && word == LWVM_FREE) ||
                        ((uint64_t)physical >= media_chunks && word == 0xf3ff);
            if (!known)
                SPLIT_BAD("The LwVM allocation map has an unknown sentinel");
            continue;
        }
        if (owner >= (unsigned)*old_count || !physical || (uint64_t)physical >= media_chunks ||
            logical >= LWVM_MAP_WORDS || logical_seen[owner][logical])
            SPLIT_BAD("The LwVM allocation map has an invalid or repeated owner");
        logical_seen[owner][logical] = 1;
        owned[owner]++;
    }
    for (int i = 0; i < *old_count; i++) {
        if (owned[i] != needed[i])
            SPLIT_BAD("An existing LwVM partition has incomplete chunk coverage");
        for (unsigned logical = 0; logical < needed[i]; logical++)
            if (!logical_seen[i][logical])
                SPLIT_BAD("An existing LwVM partition has incomplete chunk coverage");
    }

    int root_index = root_number - 1;
    const unsigned char *was_root = old + LWVM_DESCRIPTORS + root_index * LWVM_DESCRIPTOR;
    const unsigned char *now_root = next + LWVM_DESCRIPTORS + root_index * LWVM_DESCRIPTOR;
    const unsigned char *now_boot = next + destination;
    char text[37];
    lwvm_uuid_text(was_root, text);
    if (strcasecmp(text, LINUX_DATA) || le64(was_root + 48) || ends[root_index] != highest_end ||
        partition_bytes[root_index] != source_bytes)
        SPLIT_BAD("Only the final contiguous unencrypted Linux entry can be split");
    lwvm_uuid_text(was_root + 16, text);
    if (strcasecmp(text, root_uuid))
        SPLIT_BAD("The LwVM root identity differs from the selected partition");
    for (unsigned logical = 0; logical < needed[root_index]; logical++) {
        uint64_t physical = root_first + logical;
        if (physical >= LWVM_MAP_WORDS ||
            (unsigned)(old[LWVM_MAP + physical * 2] |
                       old[LWVM_MAP + physical * 2 + 1] << 8) !=
                ((unsigned)root_index << 12 | logical))
            SPLIT_BAD("The LwVM Linux entry is fragmented or out of logical order");
    }

    uint64_t split = ends[root_index] - boot_bytes;
    if (split <= begins[root_index] || le64(now_root + 40) != split ||
        memcmp(was_root, now_root, 40) || memcmp(was_root + 48, now_root + 48, 80))
        SPLIT_BAD("The emitted header does not shorten only the selected Linux entry");
    unsigned char boot_descriptor[LWVM_DESCRIPTOR] = {0}, kind[16], identity[16];
    if (lwvm_uuid_bytes(XBOOTLDR, kind) || lwvm_uuid_bytes(boot_uuid, identity) || zero_bytes(identity, sizeof(identity)))
        SPLIT_BAD("The XBOOTLDR identity is invalid");
    for (int i = 0; i < *old_count; i++)
        if (!memcmp(identity, old + LWVM_DESCRIPTORS + i * LWVM_DESCRIPTOR + 16, 16))
            SPLIT_BAD("The XBOOTLDR identity repeats an existing partition");
    memcpy(boot_descriptor, kind, 16);
    memcpy(boot_descriptor + 16, identity, 16);
    put64(boot_descriptor + 32, split);
    put64(boot_descriptor + 40, ends[root_index]);
    const unsigned char boot_name[] = {'B', 0, 'o', 0, 'o', 0, 't', 0};
    memcpy(boot_descriptor + 56, boot_name, sizeof(boot_name));
    if (memcmp(now_boot, boot_descriptor, sizeof(boot_descriptor)))
        SPLIT_BAD("The appended LwVM descriptor is not the exact planned XBOOTLDR entry");

    size_t root_end = LWVM_DESCRIPTORS + root_index * LWVM_DESCRIPTOR + 40;
    size_t map_start = LWVM_MAP + (size_t)boot_first * 2;
    size_t map_end = map_start + (size_t)boot_chunks * 2;
    for (size_t at = 0; at < LWVM_HEADER; at++) {
        int allowed = (at >= 0x28 && at < 0x30) || (at >= root_end && at < root_end + 8) ||
                      (at >= destination && at < destination + LWVM_DESCRIPTOR) ||
                      (at >= map_start && at < map_end);
        if (old[at] != next[at] && !allowed)
            SPLIT_BAD("The emitted LwVM split changes unrelated header bytes");
    }
    for (uint64_t logical = 0; logical < boot_chunks; logical++) {
        uint64_t physical = boot_first + logical;
        unsigned was = old[LWVM_MAP + physical * 2] | old[LWVM_MAP + physical * 2 + 1] << 8;
        unsigned now = next[LWVM_MAP + physical * 2] | next[LWVM_MAP + physical * 2 + 1] << 8;
        if (was != ((unsigned)root_index << 12 | (unsigned)(root_chunks + logical)) ||
            now != ((unsigned)(*old_count) << 12 | (unsigned)logical))
            SPLIT_BAD("The emitted LwVM split moves anything but whole root tail chunks");
    }
    if (!lwvm_entry_is(next, root_number, root_uuid, root_first, root_bytes, chunk) ||
        !lwvm_entry_is(next, boot_number, boot_uuid, boot_first, boot_bytes, chunk))
        SPLIT_BAD("The split LwVM entries differ from their planned physical geometry");
#undef SPLIT_BAD
    return 1;
}

/* The kernel's partition NUMBER, where the plan has it. */
static int kernel_has(int number, uint64_t start, uint64_t blocks, unsigned sector)
{
    struct seen found[16];
    int count = kernel_partitions(found, 16);
    for (int i = 0; i < count; i++)
        if (found[i].number == number)
            return found[i].start == start * sector / 512 && found[i].sectors == blocks * sector / 512;
    return 0;
}

/* Plan on an LwVM disk. The root goes into a Linux partition that is there, into a new entry, or
 * into the retained prefix of a final Linux entry split by the host. A boot partition is reused,
 * appended over free chunks, or appended from whole root tail chunks. The host supplies the whole
 * new header. This receiver checks the applicable byte-level transformation before writing the
 * backup and primary copies, with a read-back after each. */
/* Full P105 Plan admission through a read-only descriptor. Nothing below this function may make
 * the parent writable until this result and its exact intent have been kept. */
static const char *admit_plan_lwvm(int fd, struct json *p, struct lwvm_planned *out,
                                   char *message, size_t size)
{
    long long value;
    struct json *disk = jobj(p, "disk"), *root = jobj(p, "root"), *boot = jobj(p, "boot");
    unsigned char guid[16];
    memset(out, 0, sizeof(*out));
#define REFUSE(c, ...) do { snprintf(message, size, __VA_ARGS__); return c; } while (0)
    if (read_lwvm(fd, &out->live, message, size))
        return "disk";
    if (jint(p, "version", &value) || value != 2 || !disk || !jstr(disk, "table") ||
        strcmp(jstr(disk, "table"), "lwvm"))
        REFUSE("plan-version", "The disk is an LwVM disk; the plan is not for one");
    if (!jstr(disk, "table_sha256") || strcmp(jstr(disk, "table_sha256"), out->live.sha) ||
        jint(disk, "sector", &value) || value != out->live.sector)
        REFUSE("layout-changed", "The partition table changed since it was inspected; inspect again");
    if (!jstr(disk, "path") || strcmp(jstr(disk, "path"), cfg.disk))
        REFUSE("plan-mismatch", "The plan is for another disk");
    if (jget(p, "remove") && jget(p, "remove")->type != J_NULL)
        REFUSE("plan-mismatch", "On an LwVM disk no partition is removed");
    if (!root || jint(root, "number", &out->root_number) || jint(root, "start", &out->root_start) ||
        jint(root, "blocks", &out->root_blocks) || out->root_number < 1 || out->root_number > 8 ||
        out->root_start <= 0 || out->root_blocks <= 0 || guid_bytes(jstr(root, "partuuid"), guid) ||
        guid_bytes(jstr(root, "fs_uuid"), guid) || !text_ok(jstr(root, "label"), 16))
        REFUSE("plan-mismatch", "The plan's root is incomplete");
    struct json *root_create_value = jget(root, "create"), *split = jget(root, "split");
    out->root_create = root_create_value && root_create_value->type == J_BOOL && root_create_value->boolean;
    if (split && (split->type != J_BOOL || !split->boolean))
        REFUSE("plan-mismatch", "The LwVM root split flag must be true when present");
    out->root_split = split != NULL;
    if (boot) {
        out->boot_create = jget(boot, "create") && jget(boot, "create")->type == J_BOOL &&
                           jget(boot, "create")->boolean;
        const char *volume = jstr(boot, "fs_uuid");
        char *end = NULL;
        if (jint(boot, "number", &out->boot_number) || jint(boot, "start", &out->boot_start) ||
            jint(boot, "blocks", &out->boot_blocks) || out->boot_number < 1 || out->boot_number > 8 ||
            out->boot_number == out->root_number || out->boot_start <= 0 || out->boot_blocks <= 0 ||
            guid_bytes(jstr(boot, "partuuid"), guid))
            REFUSE("plan-mismatch", "The plan's boot partition is incomplete");
        if (out->boot_create) {
            if (!volume || strlen(volume) != 8)
                REFUSE("plan-mismatch", "The plan's boot partition is incomplete");
            out->volume_id = strtoul(volume, &end, 16);
            struct region regions[6];
            if (*end || fat32_regions(out->boot_blocks, out->live.sector, 0, regions))
                REFUSE("plan-mismatch", "The boot partition is too small for FAT32");
            free(regions[0].data); free(regions[1].data); free(regions[4].data);
        }
    }
    if (out->root_split) {
        if (!root_create_value || root_create_value->type != J_BOOL || out->root_create || !boot ||
            !out->boot_create || !jstr(root, "fs") || strcmp(jstr(root, "fs"), "ext4"))
            REFUSE("plan-mismatch", "The LwVM split must reuse the root and create one boot partition");
        const char *volume = jstr(boot, "fs_uuid");
        for (int i = 0; volume && i < 8; i++)
            if (!isdigit((unsigned char)volume[i]) && !(volume[i] >= 'A' && volume[i] <= 'F'))
                REFUSE("plan-mismatch", "The split boot filesystem identity is not eight uppercase hex characters");
    }
    if (is_canonical_p105() && (!out->root_split || out->root_number != 3 || out->boot_number != 4 ||
                                out->root_create || !out->boot_create))
        REFUSE("plan-mismatch", "P105 recovery accepts only the exact Linux p3 to XBOOTLDR p4 split");
    struct json *image = jobj(p, "image"), *map = jobj(image, "map"), *layer = jobj(p, "layer");
    struct json *files[3] = {layer, jobj(p, "firmware"), jobj(p, "kernel_package")};
    if (!image || jint(image, "bytes", &value) || value <= 0 || !sha_text(jstr(image, "sha256")) || !map ||
        jint(map, "block_size", &value) || value != 4096 || !jget(map, "ranges") ||
        jget(map, "ranges")->type != J_ARR || !layer || !jobj(p, "entry"))
        REFUSE("plan-mismatch", "The plan's image, layer or boot entry is incomplete");
    for (int i = 0; i < 3; i++)
        if (files[i] && (!staged_name(jstr(files[i], "path")) || jint(files[i], "bytes", &value) || value < 0 ||
                         !sha_text(jstr(files[i], "sha256"))))
            REFUSE("plan-mismatch", "Every file the plan names must be a staged file, /run/orchard/NAME, with its bytes and sha256");

    memcpy(out->next, out->live.header, LWVM_HEADER);
    out->had = out->have = le32(out->live.header + 0x28);
    if (out->root_create || out->root_split || out->boot_create) {
        if (hex_bytes(jstr(disk, "header"), out->next, LWVM_HEADER) ||
            le64(out->next + 0x20) != out->live.media)
            REFUSE("plan-mismatch", "The new LwVM header is incomplete or for another medium");
        if (out->root_split) {
            uint64_t root_physical, root_bytes, boot_physical, boot_bytes;
            if (!out->live.sector || out->live.chunk % out->live.sector ||
                multiply_u64((uint64_t)out->root_start, out->live.sector, &root_physical) ||
                multiply_u64((uint64_t)out->root_blocks, out->live.sector, &root_bytes) ||
                multiply_u64((uint64_t)out->boot_start, out->live.sector, &boot_physical) ||
                multiply_u64((uint64_t)out->boot_blocks, out->live.sector, &boot_bytes))
                REFUSE("plan-mismatch", "The LwVM split range or sector geometry overflows");
            if (!lwvm_only_splits_linux_tail(out->live.header, out->next, out->root_number,
                                             out->boot_number, jstr(root, "partuuid"),
                                             jstr(boot, "partuuid"), root_physical, root_bytes,
                                             boot_physical, boot_bytes, out->live.media, out->live.chunk,
                                             message, size, &out->had, &out->have))
                return "plan-mismatch";
            if ((uint64_t)out->root_blocks > UINT64_MAX - (uint64_t)out->boot_blocks ||
                !kernel_has(out->root_number, out->root_start,
                            (uint64_t)out->root_blocks + out->boot_blocks, out->live.sector))
                REFUSE("plan-mismatch", "The Linux partition to split is not the inspected kernel partition");
        } else {
            if (!lwvm_only_adds(out->live.header, out->next, &out->had, &out->have) ||
                out->have != out->had + out->root_create + out->boot_create)
                REFUSE("plan-mismatch", "The new LwVM header does more than add the planned entries over free space");
            for (int k = 0; k < 2; k++) {
                long long number = k ? out->boot_number : out->root_number;
                long long start = k ? out->boot_start : out->root_start;
                long long blocks = k ? out->boot_blocks : out->root_blocks;
                uint64_t start_bytes, entry_bytes;
                if (!(k ? out->boot_create : out->root_create))
                    continue;
                if (multiply_u64((uint64_t)start, out->live.sector, &start_bytes) ||
                    multiply_u64((uint64_t)blocks, out->live.sector, &entry_bytes) ||
                    number <= out->had || number > out->have || start_bytes % out->live.chunk ||
                    entry_bytes % out->live.chunk ||
                    !lwvm_entry_is(out->next, number, jstr(k ? boot : root, "partuuid"),
                                   start_bytes / out->live.chunk, entry_bytes, out->live.chunk))
                    REFUSE("plan-mismatch", "A new LwVM entry is not as planned");
            }
        }
    }
    for (int k = 0; k < 2; k++) {
        long long number = k ? out->boot_number : out->root_number;
        if ((k && !boot) || (k ? out->boot_create : out->root_create) || (!k && out->root_split))
            continue;
        char type[37], identity[37];
        lwvm_uuid_text(out->live.header + 0x200 + (number - 1) * 128, type);
        lwvm_uuid_text(out->live.header + 0x200 + (number - 1) * 128 + 16, identity);
        if (number > out->had || strcasecmp(identity, jstr(k ? boot : root, "partuuid")) ||
            strcasecmp(type, k ? XBOOTLDR : LINUX_DATA) ||
            le64(out->live.header + 0x200 + (number - 1) * 128 + 48) ||
            !kernel_has(number, k ? out->boot_start : out->root_start,
                        k ? out->boot_blocks : out->root_blocks, out->live.sector))
            REFUSE("plan-mismatch", k ? "The boot partition to reuse is not the inspected one"
                                      : "The partition to replace is not the inspected Linux partition");
    }
    struct sha proposed;
    sha_init(&proposed);
    sha_update(&proposed, out->next, LWVM_HEADER);
    sha_hex(&proposed, out->proposed_sha);
#undef REFUSE
    return NULL;
}

static int test_sftl_ioctl(int fd, unsigned long request, void *argument)
{
    if (!cfg.test)
        return ioctl(fd, request, argument);
    if (request == APPLE_SFTL_IOC_GET_LWVM_UPDATE_CAPS) {
        struct apple_sftl_lwvm_update_caps *caps = argument;
        *caps = (struct apple_sftl_lwvm_update_caps) {
            .abi_version = APPLE_SFTL_LWVM_UPDATE_ABI,
            .struct_bytes = sizeof(*caps),
            .header_bytes = APPLE_SFTL_LWVM_HEADER_BYTES,
            .request_bytes = APPLE_SFTL_LWVM_REQUEST_BYTES,
            .logical_block_bytes = APPLE_SFTL_LWVM_LOGICAL_BLOCK_BYTES,
            .primary_lba = APPLE_SFTL_LWVM_PRIMARY_LBA,
            .backup_lba = APPLE_SFTL_LWVM_BACKUP_LBA,
            .supported_transitions = APPLE_SFTL_LWVM_TRANSITIONS,
            .flags = exists(cfg.run, "lwvm-update-request") &&
                     !exists(cfg.run, "inject-lwvm-not-consumed") ? APPLE_SFTL_LWVM_FLAGS_AFTER
                                                                   : APPLE_SFTL_LWVM_FLAGS_BEFORE,
        };
        char path[300], field[80];
        join(path, sizeof(path), cfg.run, "inject-lwvm-caps-field");
        first_line(path, field, sizeof(field));
        if (!strcmp(field, "abi_version")) caps->abi_version++;
        else if (!strcmp(field, "struct_bytes")) caps->struct_bytes--;
        else if (!strcmp(field, "header_bytes")) caps->header_bytes--;
        else if (!strcmp(field, "request_bytes")) caps->request_bytes--;
        else if (!strcmp(field, "logical_block_bytes")) caps->logical_block_bytes = 512;
        else if (!strcmp(field, "primary_lba")) caps->primary_lba = 1;
        else if (!strcmp(field, "backup_lba")) caps->backup_lba--;
        else if (!strcmp(field, "supported_transitions")) caps->supported_transitions = 0;
        else if (!strcmp(field, "flags")) caps->flags = 1;
        else if (!strcmp(field, "reserved")) caps->reserved[3] = 1;
        if (exists(cfg.run, "inject-lwvm-caps-failure")) {
            errno = ENOTTY;
            return -1;
        }
        return 0;
    }
    if (request == APPLE_SFTL_IOC_UPDATE_LWVM) {
        struct apple_sftl_lwvm_update *update = argument;
        if (!update->headers_ptr || update->headers_bytes != APPLE_SFTL_LWVM_REQUEST_BYTES ||
            update->reserved) {
            errno = EINVAL;
            return -1;
        }
        struct apple_sftl_lwvm_headers *headers = (void *)(uintptr_t)update->headers_ptr;
        storage_trace("lwvm-update", cfg.disk);
        char capture[300];
        join(capture, sizeof(capture), cfg.run, "lwvm-update-request");
        int record = open(capture, O_WRONLY | O_CREAT | O_EXCL | O_CLOEXEC, 0600);
        int record_bad = record < 0;
        if (!record_bad)
            record_bad = pwrite_exact_at(record, headers, sizeof(*headers), 0) || fsync(record);
        if (record >= 0)
            record_bad = close(record) || record_bad;
        if (record_bad) {
            errno = EIO;
            return -1;
        }
        int readonly = 0;
        if (block_readonly(cfg.disk, &readonly) || !readonly ||
            p105_partitions_fenced(0, capture, sizeof(capture))) {
            errno = EROFS;
            return -1;
        }
        int disk = open(cfg.disk, O_RDWR | O_CLOEXEC);
        if (disk < 0)
            return -1;
        unsigned char current[LWVM_HEADER];
        int bad = read_exact_at(disk, current, sizeof(current), 0) ||
                  memcmp(current, headers->before, sizeof(current)) ||
                  read_exact_at(disk, current, sizeof(current),
                                (uint64_t)APPLE_SFTL_LWVM_BACKUP_LBA * APPLE_SFTL_LWVM_LOGICAL_BLOCK_BYTES) ||
                  memcmp(current, headers->before, sizeof(current));
        if (!bad && !exists(cfg.run, "inject-lwvm-update-no-effect"))
            bad = pwrite_exact_at(disk, headers->after, sizeof(headers->after),
                                  (uint64_t)APPLE_SFTL_LWVM_BACKUP_LBA * APPLE_SFTL_LWVM_LOGICAL_BLOCK_BYTES) ||
                  fsync(disk);
        if (!bad && exists(cfg.run, "inject-lwvm-update-failure")) {
            close(disk);
            errno = EIO;
            return -1;
        }
        if (!bad && !exists(cfg.run, "inject-lwvm-update-no-effect"))
            bad = pwrite_exact_at(disk, headers->after, sizeof(headers->after), 0) || fsync(disk);
        int saved = errno;
        bad = close(disk) || bad;
        errno = saved;
        return bad ? -1 : 0;
    }
    errno = ENOTTY;
    return -1;
}

static int p105_updater_fenced(char *message, size_t size)
{
    pthread_mutex_lock(&storage_lock);
    p105_managed = 1;
    int readonly = 0;
    int bad = p105_access != P105_FENCED || !p105_exact_disk() ||
              block_readonly(cfg.disk, &readonly) || !readonly ||
              p105_partitions_fenced(0, message, size);
    pthread_mutex_unlock(&storage_lock);
    if (bad)
        snprintf(message, size, "P105 storage was not fenced for the protected LwVM update");
    return bad ? -1 : 0;
}

/* Return zero after a verified update, one for a clean pre-mutation refusal, and minus one when the
 * updater or physical readback leaves state that requires inspection. Non-P105 LwVM boards keep the
 * established backup-first header transport. */
static int update_lwvm_table(int fd, const struct lwvm *live, const unsigned char next[LWVM_HEADER],
                             uint32_t transition, char *message, size_t size)
{
    unsigned char back[LWVM_HEADER];
    const uint64_t places[2] = {live->chunk - LWVM_HEADER, 0};
    if (is_canonical_p105()) {
        struct apple_sftl_lwvm_update_caps caps = {0};
        if (p105_updater_fenced(message, size))
            return 1;
        int flags = fcntl(fd, F_GETFL);
        if (flags < 0 || (flags & O_ACCMODE) != O_RDONLY) {
            snprintf(message, size, "The P105 table updater did not receive a read-only descriptor");
            return 1;
        }
        if (test_sftl_ioctl(fd, APPLE_SFTL_IOC_GET_LWVM_UPDATE_CAPS, &caps)) {
            snprintf(message, size, "The P105 kernel has no qualified LwVM updater: %s", strerror(errno));
            return 1;
        }
        unsigned reserved = 0;
        for (size_t i = 0; i < sizeof(caps.reserved) / sizeof(caps.reserved[0]); i++)
            reserved |= caps.reserved[i];
        if (caps.abi_version != APPLE_SFTL_LWVM_UPDATE_ABI || caps.struct_bytes != sizeof(caps) ||
            caps.header_bytes != LWVM_HEADER || caps.request_bytes != sizeof(struct apple_sftl_lwvm_headers) ||
            caps.logical_block_bytes != APPLE_SFTL_LWVM_LOGICAL_BLOCK_BYTES ||
            caps.primary_lba != APPLE_SFTL_LWVM_PRIMARY_LBA ||
            caps.backup_lba != APPLE_SFTL_LWVM_BACKUP_LBA ||
            live->chunk != (uint64_t)(caps.backup_lba + 1) * caps.logical_block_bytes ||
            caps.supported_transitions != APPLE_SFTL_LWVM_TRANSITIONS ||
            !(caps.supported_transitions & transition) || caps.flags != APPLE_SFTL_LWVM_FLAGS_BEFORE || reserved) {
            snprintf(message, size, "The P105 kernel LwVM updater capability does not match this recovery");
            return 1;
        }
        struct apple_sftl_lwvm_headers headers;
        memcpy(headers.before, live->header, sizeof(headers.before));
        memcpy(headers.after, next, sizeof(headers.after));
        struct apple_sftl_lwvm_update update = {
            .headers_ptr = (uint64_t)(uintptr_t)&headers,
            .headers_bytes = sizeof(headers),
            .reserved = 0,
        };
        if (test_sftl_ioctl(fd, APPLE_SFTL_IOC_UPDATE_LWVM, &update)) {
            snprintf(message, size, "The protected P105 LwVM update failed: %s", strerror(errno));
            return -1;
        }
        for (int k = 0; k < 2; k++) {
            if (read_exact_at(fd, back, sizeof(back), places[k]) || memcmp(back, next, sizeof(back))) {
                snprintf(message, size, "The protected P105 LwVM update did not leave both physical headers exact");
                return -1;
            }
        }
        struct apple_sftl_lwvm_update_caps after = {0};
        if (test_sftl_ioctl(fd, APPLE_SFTL_IOC_GET_LWVM_UPDATE_CAPS, &after)) {
            snprintf(message, size, "Reading the consumed P105 LwVM updater state failed: %s", strerror(errno));
            return -1;
        }
        uint32_t after_flags = after.flags;
        after.flags = caps.flags;
        if (after_flags != APPLE_SFTL_LWVM_FLAGS_AFTER || memcmp(&after, &caps, sizeof(caps))) {
            snprintf(message, size, "The P105 LwVM updater did not enter its consumed one-boot state");
            return -1;
        }
        return 0;
    }
    for (int k = 0; k < 2; k++) {
        if (write_exact_at(fd, next, LWVM_HEADER, places[k]) || fsync(fd) ||
            read_exact_at(fd, back, LWVM_HEADER, places[k]) || memcmp(back, next, LWVM_HEADER)) {
            snprintf(message, size, "The LwVM header %s reads back differently or was not written; "
                     "the table is in an uncertain state", k ? "primary" : "copy");
            return -1;
        }
    }
    return 0;
}

static int p105_exact_installed_layout(long long root_start, long long root_blocks,
                                       long long boot_start, long long boot_blocks, unsigned sector)
{
    struct seen parts[16];
    int count = kernel_partitions(parts, 16);
    unsigned found = 0;
    for (int i = 0; i < count; i++) {
        if (parts[i].number < 1 || parts[i].number > 4)
            return 0;
        found |= 1u << parts[i].number;
    }
    int numbers[2] = {3, 4};
    return count == 4 && found == 0x1e && (cfg.test || all_nodes(numbers, 2)) &&
           kernel_has(3, root_start, root_blocks, sector) &&
           kernel_has(4, boot_start, boot_blocks, sector);
}

static int test_publish_p105_layout(long long root_start, long long root_blocks,
                                    long long boot_start, long long boot_blocks, unsigned sector)
{
    struct seen parts[16];
    int count = kernel_partitions(parts, 16);
    char path[300];
    join(path, sizeof(path), cfg.dir, "partitions");
    FILE *f = fopen(path, "w");
    if (!f)
        return -1;
    int bad = 0;
    for (int number = 1; number <= 4; number++) {
        uint64_t start = 0, sectors = 0;
        if (number == 3) {
            start = (uint64_t)root_start * sector / 512;
            sectors = (uint64_t)root_blocks * sector / 512;
        } else if (number == 4) {
            start = (uint64_t)boot_start * sector / 512;
            sectors = (uint64_t)boot_blocks * sector / 512;
        } else {
            for (int i = 0; i < count; i++)
                if (parts[i].number == number) {
                    start = parts[i].start; sectors = parts[i].sectors;
                }
        }
        if (!sectors || fprintf(f, "%d %" PRIu64 " %" PRIu64 "\n", number, start, sectors) < 0)
            bad = 1;
    }
    bad = fflush(f) || fsync(fileno(f)) || bad;
    bad = fclose(f) || bad;
    return bad ? -1 : 0;
}

static int p105_reread_lwvm(int fd, long long root_start, long long root_blocks,
                            long long boot_start, long long boot_blocks, unsigned sector,
                            char *message, size_t size)
{
    (void)fd;
    storage_trace("reread", cfg.disk);
    if (cfg.test) {
        if (exists(cfg.run, "inject-reread-failure")) {
            errno = EIO;
            snprintf(message, size, "The P105 kernel refused the LwVM partition reread: %s", strerror(errno));
            return -1;
        }
        if (!exists(cfg.run, "inject-reread-no-effect") &&
            test_publish_p105_layout(root_start, root_blocks, boot_start, boot_blocks, sector)) {
            snprintf(message, size, "Publishing the test P105 partition layout failed: %s", strerror(errno));
            return -1;
        }
    } else {
#ifdef BLKRRPART
        if (ioctl(fd, BLKRRPART)) {
            snprintf(message, size, "The P105 kernel refused the LwVM partition reread: %s", strerror(errno));
            return -1;
        }
#else
        errno = ENOTSUP;
        snprintf(message, size, "The P105 recovery has no partition reread operation");
        return -1;
#endif
    }
    int attempts = cfg.test ? 1 : 150;
    for (int tries = 0; tries < attempts; tries++) {
        if (p105_exact_installed_layout(root_start, root_blocks, boot_start, boot_blocks, sector))
            return 0;
        usleep(100000);
    }
    snprintf(message, size, "The P105 kernel does not show exact p3 and p4 geometry after the table update");
    return -1;
}

static int write_p105_boot_at(int fd, const char *path, const void *data, size_t bytes, uint64_t offset)
{
    if (cfg.test && exists(cfg.run, "inject-write-failure")) {
        storage_trace("write-failed", path);
        errno = EIO;
        return -1;
    }
    storage_trace("write", path);
    return pwrite_exact_at(fd, data, bytes, offset);
}

static void do_plan_lwvm(int fd, struct json *p, const char *text, size_t size)
{
    char message[300];
    const char *code = NULL;
    struct lwvm l;
    long long value, root_number = 0, root_start = 0, root_blocks = 0, boot_number = 0, boot_start = 0, boot_blocks = 0;
    struct json *disk = jobj(p, "disk"), *root = jobj(p, "root"), *boot = jobj(p, "boot");
    int root_create, root_split = 0, boot_create = 0;
    uint32_t volume_id = 0;
    unsigned char next[LWVM_HEADER], guid[16];
    int had = 0, have = 0, changed = 0;
#define STOP(c, ...) do { snprintf(message, sizeof(message), __VA_ARGS__); code = c; goto out; } while (0)
    if (read_lwvm(fd, &l, message, sizeof(message))) {
        code = "disk";
        goto out;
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
    if (!root || jint(root, "number", &root_number) || jint(root, "start", &root_start) || jint(root, "blocks", &root_blocks) ||
        root_number < 1 || root_number > 8 || root_start <= 0 || root_blocks <= 0 || guid_bytes(jstr(root, "partuuid"), guid) ||
        guid_bytes(jstr(root, "fs_uuid"), guid) || !text_ok(jstr(root, "label"), 16))
        STOP("plan-mismatch", "The plan's root is incomplete");
    struct json *root_create_value = jget(root, "create"), *split = jget(root, "split");
    root_create = root_create_value && root_create_value->type == J_BOOL && root_create_value->boolean;
    if (split && (split->type != J_BOOL || !split->boolean))
        STOP("plan-mismatch", "The LwVM root split flag must be true when present");
    root_split = split != NULL;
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
    if (root_split) {
        if (!root_create_value || root_create_value->type != J_BOOL || root_create || !boot || !boot_create ||
            !jstr(root, "fs") || strcmp(jstr(root, "fs"), "ext4"))
            STOP("plan-mismatch", "The LwVM split must reuse the root and create one boot partition");
        const char *volume = jstr(boot, "fs_uuid");
        for (int i = 0; volume && i < 8; i++)
            if (!isdigit((unsigned char)volume[i]) && !(volume[i] >= 'A' && volume[i] <= 'F'))
                STOP("plan-mismatch", "The split boot filesystem identity is not eight uppercase hex characters");
    }
    struct json *image = jobj(p, "image"), *map = jobj(image, "map"), *layer = jobj(p, "layer");
    struct json *files[3] = {layer, jobj(p, "firmware"), jobj(p, "kernel_package")};
    if (!image || jint(image, "bytes", &value) || value <= 0 || !sha_text(jstr(image, "sha256")) || !map ||
        jint(map, "block_size", &value) || value != 4096 || !jget(map, "ranges") || jget(map, "ranges")->type != J_ARR ||
        !layer || !jobj(p, "entry"))
        STOP("plan-mismatch", "The plan's image, layer or boot entry is incomplete");
    for (int i = 0; i < 3; i++)
        if (files[i] && (!staged_name(jstr(files[i], "path")) || jint(files[i], "bytes", &value) || value < 0 ||
                         !sha_text(jstr(files[i], "sha256"))))
            STOP("plan-mismatch", "Every file the plan names must be a staged file, /run/orchard/NAME, with its bytes and sha256");

    memcpy(next, l.header, LWVM_HEADER);
    had = have = le32(l.header + 0x28);
    if (root_create || root_split || boot_create) {
        if (hex_bytes(jstr(disk, "header"), next, LWVM_HEADER) || le64(next + 0x20) != l.media)
            STOP("plan-mismatch", "The new LwVM header is incomplete or for another medium");
        if (root_split) {
            uint64_t root_physical, root_bytes, boot_physical, boot_bytes;
            if (!l.sector || l.chunk % l.sector ||
                multiply_u64((uint64_t)root_start, l.sector, &root_physical) ||
                multiply_u64((uint64_t)root_blocks, l.sector, &root_bytes) ||
                multiply_u64((uint64_t)boot_start, l.sector, &boot_physical) ||
                multiply_u64((uint64_t)boot_blocks, l.sector, &boot_bytes))
                STOP("plan-mismatch", "The LwVM split range or sector geometry overflows");
            if (!lwvm_only_splits_linux_tail(l.header, next, root_number, boot_number,
                                             jstr(root, "partuuid"), jstr(boot, "partuuid"),
                                             root_physical, root_bytes, boot_physical, boot_bytes,
                                             l.media, l.chunk, message, sizeof(message), &had, &have)) {
                code = "plan-mismatch";
                goto out;
            }
            if ((uint64_t)root_blocks > UINT64_MAX - (uint64_t)boot_blocks ||
                !kernel_has(root_number, root_start, (uint64_t)root_blocks + boot_blocks, l.sector))
                STOP("plan-mismatch", "The Linux partition to split is not the inspected kernel partition");
        } else {
            /* The new header may only append the planned entries over free chunks. */
            if (!lwvm_only_adds(l.header, next, &had, &have) || have != had + root_create + boot_create)
                STOP("plan-mismatch", "The new LwVM header does more than add the planned entries over free space");
            for (int k = 0; k < 2; k++) {
                long long number = k ? boot_number : root_number, start = k ? boot_start : root_start,
                          blocks = k ? boot_blocks : root_blocks;
                uint64_t start_bytes, entry_bytes;
                if (!(k ? boot_create : root_create))
                    continue;
                if (multiply_u64((uint64_t)start, l.sector, &start_bytes) ||
                    multiply_u64((uint64_t)blocks, l.sector, &entry_bytes) || number <= had || number > have ||
                    start_bytes % l.chunk || entry_bytes % l.chunk ||
                    !lwvm_entry_is(next, number, jstr(k ? boot : root, "partuuid"),
                                   start_bytes / l.chunk, entry_bytes, l.chunk))
                    STOP("plan-mismatch", "A new LwVM entry is not as planned");
            }
        }
    }
    /* What is reused has to be the kernel's partition where the plan has it, an entry of its kind. */
    for (int k = 0; k < 2; k++) {
        long long number = k ? boot_number : root_number;
        if ((k && !boot) || (k ? boot_create : root_create) || (!k && root_split))
            continue;
        char type[37], identity[37];
        lwvm_uuid_text(l.header + 0x200 + (number - 1) * 128, type);
        lwvm_uuid_text(l.header + 0x200 + (number - 1) * 128 + 16, identity);
        if (number > had || strcasecmp(identity, jstr(k ? boot : root, "partuuid")) ||
            strcasecmp(type, k ? XBOOTLDR : LINUX_DATA) || le64(l.header + 0x200 + (number - 1) * 128 + 48) ||
            !kernel_has(number, k ? boot_start : root_start, k ? boot_blocks : root_blocks, l.sector))
            STOP("plan-mismatch", k ? "The boot partition to reuse is not the inspected one"
                                    : "The partition to replace is not the inspected Linux partition");
    }
    if (root_create || root_split || boot_create) {
        changed = 1;
        int update = update_lwvm_table(fd, &l, next,
                                       root_split ? APPLE_SFTL_TRANSITION_LINUX_P3_TO_XBOOTLDR_P4
                                                  : APPLE_SFTL_TRANSITION_IOS_DATA_TO_LINUX_P3,
                                       message, sizeof(message));
        if (update) {
            code = "disk";
            if (update < 0) {
                p105_require_inspection(message);
                fail("disk", "%s", message);
            }
            goto out;
        }
        mark("partition table written");
        if (is_canonical_p105()) {
            if (p105_reread_lwvm(fd, root_start, root_blocks, boot_start, boot_blocks,
                                 l.sector, message, sizeof(message))) {
                code = "disk";
                p105_require_inspection(message);
                fail("disk", "%s", message);
                goto out;
            }
            if (close(fd)) {
                fd = -1;
                snprintf(message, sizeof(message), "Closing the exclusive P105 updater failed: %s", strerror(errno));
                code = "disk";
                p105_require_inspection(message);
                fail("disk", "%s", message);
                goto out;
            }
            fd = -1;
        } else if (!cfg.test) {
            int created[2], wanted = 0;
            if (root_create || root_split)
                created[wanted++] = root_number;
            if (boot_create)
                created[wanted++] = boot_number;
            /* A re-read right after the write can be refused while the disk settles, so keep asking. */
            for (int tries = 0; tries < 150 && !all_nodes(created, wanted); tries++) {
#ifdef BLKRRPART
                ioctl(fd, BLKRRPART);
#endif
                usleep(100000);
            }
            if (!all_nodes(created, wanted) || ((root_create || root_split) && !kernel_has(root_number, root_start, root_blocks, l.sector)) ||
                (boot_create && !kernel_has(boot_number, boot_start, boot_blocks, l.sector))) {
                snprintf(message, sizeof(message), "The kernel does not show the new partitions where they were planned");
                code = "disk";
                p105_require_inspection(message);
                fail("disk", "%s", message);
                goto out;
            }
        }
    }
    if (boot_create) {
        char root_path[300], boot_path[300];
        node_path(root_path, sizeof(root_path), root_number);
        node_path(boot_path, sizeof(boot_path), boot_number);
        int boot_fd = fd;
        uint64_t base = (uint64_t)boot_start * l.sector;
        if (is_canonical_p105()) {
            if (p105_boot_writable(root_path, boot_path, message, sizeof(message))) {
                code = "disk";
                p105_require_inspection(message);
                fail("disk", "%s", message);
                goto out;
            }
            boot_fd = open_p105_boot(boot_path, message, sizeof(message));
            if (boot_fd < 0) {
                code = "disk";
                p105_require_inspection(message);
                fail("disk", "%s", message);
                goto out;
            }
            if (!cfg.test)
                base = 0;
        }
        struct region regions[6];
        fat32_regions(boot_blocks, l.sector, volume_id, regions);
        int bad = 0;
        for (int i = 0; i < 6; i++) {
            if (is_canonical_p105())
                bad = bad || write_p105_boot_at(boot_fd, boot_path, regions[i].data, regions[i].size,
                                                base + regions[i].offset);
            else
                bad = bad || write_exact_at(boot_fd, regions[i].data, regions[i].size,
                                            base + regions[i].offset);
        }
        if (!bad) {
            /* the root cluster, one sector after the FATs, is empty */
            unsigned char *zero = calloc(1, l.sector);
            if (is_canonical_p105())
                bad = write_p105_boot_at(boot_fd, boot_path, zero, l.sector,
                                         base + regions[5].offset + regions[5].size);
            else
                bad = write_exact_at(boot_fd, zero, l.sector,
                                     base + regions[5].offset + regions[5].size);
            free(zero);
        }
        bad = bad || fsync(boot_fd);
        if (is_canonical_p105())
            bad = close(boot_fd) || bad;
        free(regions[0].data); free(regions[1].data); free(regions[4].data);
        if (bad) {
            snprintf(message, sizeof(message), "Writing the boot filesystem failed: %s", strerror(errno));
            code = "disk";
            p105_require_inspection(message);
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
            if (changed)
                p105_require_inspection(message);
            fail("disk", "%s", message);
        } else {
            json_free(&plan);
            if (json_parse(saved.data, saved.size, &plan))
                die("plan.json");
            struct sha digest;
            sha_init(&digest);
            sha_update(&digest, text, size);
            sha_hex(&digest, plan_sha256);
            have_plan = 1;
        }
        free(saved.data);
    }
#undef STOP
out:
    if (is_canonical_p105() && fd >= 0)
        close(fd);
    if (code) {
        answer_error(code, message);
        return;
    }
    node_path(root_node, sizeof(root_node), root_number);
    boot_node[0] = 0;
    if (boot)
        node_path(boot_node, sizeof(boot_node), boot_number);
    if (set_phase(PLANNED, message, sizeof(message))) {
        fail("disk", "%s", message);
        answer_error("disk", error_message);
        return;
    }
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
    if (is_canonical_p105()) {
        struct lwvm_planned admitted;
        int read_only = open_disk(O_RDONLY, message, sizeof(message));
        const char *code = read_only < 0 ? "disk" : NULL;
        if (!code && !is_lwvm(read_only)) {
            code = "plan-version";
            snprintf(message, sizeof(message), "P105 Plan requires its LwVM disk");
        }
        if (!code)
            code = admit_plan_lwvm(read_only, &p, &admitted, message, sizeof(message));
        if (read_only >= 0)
            close(read_only);
        if (!code && keep_p105_plan_intent(text, size, &admitted, message, sizeof(message)))
            code = "disk";
        if (code) {
            json_free(&p);
            answer_error(code, message);
            return;
        }
        int control = open_disk(O_RDONLY | O_EXCL, message, sizeof(message));
        if (control < 0) {
            json_free(&p);
            answer_error("disk", message);
            return;
        }
        struct lwvm_planned current;
        if (!is_lwvm(control)) {
            code = "disk";
            snprintf(message, sizeof(message), "P105 LwVM disappeared after Plan admission");
        } else {
            code = admit_plan_lwvm(control, &p, &current, message, sizeof(message));
        }
        if (code || strcmp(current.live.sha, admitted.live.sha) || strcmp(current.proposed_sha, admitted.proposed_sha)) {
            if (!code) {
                code = "layout-changed";
                snprintf(message, sizeof(message), "The P105 LwVM layout changed after Plan admission");
            }
            close(control);
            json_free(&p);
            answer_error(code, message);
            return;
        }
        do_plan_lwvm(control, &p, text, size);
        json_free(&p);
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
    if (!code) {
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
            struct sha digest;
            sha_init(&digest);
            sha_update(&digest, text, size);
            sha_hex(&digest, plan_sha256);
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
    if (set_phase(PLANNED, message, sizeof(message))) {
        fail("disk", "%s", message);
        answer_error("disk", error_message);
        return;
    }
    mark("planned");
    char ok[700];
    snprintf(ok, sizeof(ok), "{\"root\": \"%s\", \"boot\": \"%s\"}", root_node, boot_node);
    answer_ok(ok);
}

/* --- transfers: Put and Stream -------------------------------------------------------------- */

static struct {
    int kind;                 /* 0, PUT or STREAM */
    uint64_t bytes, received, reported;
    char sha[65], name[MAX_NAME + 1];
    struct sha ctx;
    int fd;                   /* the .part file, or the writer's stdin */
    pid_t writer;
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

/* The one-time LwVM root discard is tied to every value that identifies its accepted plan and
 * range. Exact bytes are deliberate: an older, partial or hand-edited marker fails closed. */
static int make_discard_marker(struct buf *marker, const char *state, uint64_t *offset, uint64_t *length,
                               char *message, size_t size)
{
    struct json *disk = jobj(&plan, "disk"), *root = jobj(&plan, "root");
    const char *table_sha256 = jstr(disk, "table_sha256"), *partuuid = jstr(root, "partuuid");
    long long start, blocks, sector;
    if (!sha_text(plan_sha256) || !sha_text(table_sha256) || !partuuid ||
        jint(root, "start", &start) || jint(root, "blocks", &blocks) || jint(disk, "sector", &sector) ||
        start <= 0 || blocks <= 0 || sector <= 0 ||
        (uint64_t)start > UINT64_MAX / (uint64_t)sector ||
        (uint64_t)blocks > UINT64_MAX / (uint64_t)sector) {
        snprintf(message, size, "The accepted plan has no complete root discard identity");
        return -1;
    }
    *offset = (uint64_t)start * (uint64_t)sector;
    *length = (uint64_t)blocks * (uint64_t)sector;
    addf(marker, "{\"version\":1,\"state\":\"%s\",\"plan_sha256\":\"%s\",\"table_sha256\":\"%s\","
                 "\"partuuid\":\"%s\",\"start\":%lld,\"blocks\":%lld,\"sector\":%lld,"
                 "\"offset\":%" PRIu64 ",\"bytes\":%" PRIu64 "}\n",
         state, plan_sha256, table_sha256, partuuid, start, blocks, sector, *offset, *length);
    return 0;
}

/* 0 means absent, 1 means an exact match, -1 means present but unusable. */
static int compare_discard_marker(const char *name, const char *description, const struct buf *expected,
                                  char *message, size_t size)
{
    char path[300];
    join(path, sizeof(path), cfg.run, name);
    int fd = open(path, O_RDONLY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) {
        if (errno == ENOENT)
            return 0;
        snprintf(message, size, "Reading the root discard %s failed: %s", description, strerror(errno));
        return -1;
    }
    struct stat st;
    struct buf actual = {0};
    char chunk[512];
    ssize_t got;
    int bad = fstat(fd, &st) || !S_ISREG(st.st_mode);
    while (!bad && (got = read(fd, chunk, sizeof(chunk))) > 0) {
        if (actual.size + (size_t)got > 2048) {
            bad = 1;
            break;
        }
        add(&actual, chunk, got);
    }
    if (!bad && got < 0)
        bad = 1;
    close(fd);
    if (!bad)
        bad = actual.size != expected->size || memcmp(actual.data, expected->data, expected->size);
    free(actual.data);
    if (bad) {
        snprintf(message, size, "The root discard %s does not match the accepted plan", description);
        return -1;
    }
    return 1;
}

static int discard_lwvm_root_once(char *message, size_t size)
{
    struct json *disk = jobj(&plan, "disk");
    const char *table = jstr(disk, "table");
    if (!table || strcmp(table, "lwvm"))
        return 0;
    struct buf intent = {0}, completed = {0};
    uint64_t offset, length;
    if (make_discard_marker(&intent, "intent", &offset, &length, message, size) ||
        make_discard_marker(&completed, "completed", &offset, &length, message, size)) {
        free(intent.data);
        free(completed.data);
        return -1;
    }
    int state = compare_discard_marker("root.discarded", "completion", &completed, message, size);
    if (state) {
        free(intent.data);
        free(completed.data);
        return state < 0 ? -1 : 0;
    }
    state = compare_discard_marker("root.discard.intent", "intent", &intent, message, size);
    if (state) {
        free(intent.data);
        free(completed.data);
        if (state > 0)
            snprintf(message, size, "The root discard has an intent without completion; inspect storage before continuing");
        return -1;
    }
    if (write_private("root.discard.intent", intent.data, intent.size)) {
        snprintf(message, size, "Keeping the root discard intent failed: %s", strerror(errno));
        free(intent.data);
        free(completed.data);
        return -1;
    }
    int fd = open_disk(O_RDWR, message, size);
    if (fd < 0) {
        free(intent.data);
        free(completed.data);
        return -1;
    }
    int bad = discard_range(fd, offset, length, message, size);
    close(fd);
    if (!bad && write_private("root.discarded", completed.data, completed.size)) {
        snprintf(message, size, "Keeping the root discard completion failed: %s", strerror(errno));
        bad = -1;
    }
    free(intent.data);
    free(completed.data);
    if (!bad)
        mark("root partition discarded");
    return bad;
}

static void start_stream(struct json *request)
{
    long long bytes, planned_bytes;
    char message[300];
    const char *sha = jstr(request, "sha256");
    enum phase p = current_phase();
    if (p != PLANNED && p != STREAM_INCOMPLETE) {
        answer_error("bad-state", "Stream is allowed when planned or stream-incomplete");
        return;
    }
    struct json *image = jobj(&plan, "image");
    if (jint(request, "bytes", &bytes) || !sha_text(sha)) {
        answer_error("protocol", "Stream needs bytes and a lowercase hex sha256");
        return;
    }
    if (jint(image, "bytes", &planned_bytes) || bytes != planned_bytes || strcmp(sha, jstr(image, "sha256"))) {
        answer_error("plan-mismatch", "The stream is not the plan's image");
        return;
    }
    /* Every file the plan names, and the account's secrets, must be here before anything is written. */
    struct json *files[3] = {jobj(&plan, "layer"), jobj(&plan, "firmware"), jobj(&plan, "kernel_package")};
    for (int i = 0; i < 3; i++)
        if (files[i] && !exists(cfg.run, staged_name(jstr(files[i], "path")))) {
            snprintf(message, sizeof(message), "%s is not staged", staged_name(jstr(files[i], "path")));
            answer_error("missing-file", message);
            return;
        }
    if (jobj(&plan, "account") && !exists(cfg.run, "secrets.json")) {
        answer_error("missing-file", "secrets.json is not staged; the plan has an account");
        return;
    }
    const char *code = write_map(jobj(image, "map"), message, sizeof(message));
    if (code) {
        answer_error(code, message);
        return;
    }
    int admission = p105_admit_stream(message, sizeof(message));
    if (admission) {
        if (admission == -2)
            fail("disk", "%s", message);
        answer_error("disk", message);
        return;
    }
    if (discard_lwvm_root_once(message, sizeof(message))) {
        char reason[300];
        snprintf(reason, sizeof(reason), "%s", message);
        p105_require_inspection(reason);
        if (is_canonical_p105())
            snprintf(message, sizeof(message), "%s", error_message);
        fail("disk", "%s", message);
        answer_error("disk", message);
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
    char *argv[] = {program, "--resume", root_node, map, count, (char *)sha, NULL};
    pid_t pid = fork();
    if (pid == 0) {
        int out = open(log, O_WRONLY | O_CREAT | O_TRUNC, 0600);
        dup2(pipefd[0], 0);
        if (out >= 0) {
            dup2(out, 1);
            dup2(out, 2);
        }
        close(pipefd[1]);
        execv(program, argv);
        _exit(127);
    }
    close(pipefd[0]);
    if (pid < 0) {
        close(pipefd[1]);
        answer_error("disk", strerror(errno));
        return;
    }
    fcntl(pipefd[1], F_SETFD, FD_CLOEXEC);
    memset(&transfer, 0, sizeof(transfer));
    transfer.kind = STREAM;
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
    int status = 0;
    close(transfer.fd);
    while (waitpid(transfer.writer, &status, 0) < 0 && errno == EINTR)
        ;
    transfer.kind = 0;
    pthread_mutex_lock(&state_lock);
    streaming = 0;
    pthread_mutex_unlock(&state_lock);
    return WIFEXITED(status) ? WEXITSTATUS(status) : 128;
}

static int stream_incomplete(void)
{
    char message[300];
    if (set_phase(STREAM_INCOMPLETE, message, sizeof(message))) {
        record_failure("disk", message);
        return -1;
    }
    mark("stream cut off");
    return 0;
}

static void *finish_worker(void *unused);

/* Test-only scheduling points exercise disconnects on both sides of the storage-safe boundary. */
static int p105_finish_test_pause(const char *control)
{
    if (!cfg.test || !is_canonical_p105() || !exists(cfg.run, control))
        return p105_finish_cancelled();
    char waiting[120], path[300];
    snprintf(waiting, sizeof(waiting), "%s.waiting", control + strlen("pause-"));
    if (write_private(waiting, "waiting\n", 8))
        return 1;
    struct timespec start;
    clock_gettime(CLOCK_MONOTONIC, &start);
    for (;;) {
        struct timespec now;
        clock_gettime(CLOCK_MONOTONIC, &now);
        if (p105_finish_cancelled() || !exists(cfg.run, control) || now.tv_sec - start.tv_sec >= 10)
            break;
        usleep(10000);
    }
    join(path, sizeof(path), cfg.run, waiting);
    unlink(path);
    return p105_finish_cancelled();
}

static void finish_stream(void)
{
    char hex[65];
    sha_hex(&transfer.ctx, hex);
    const char *code = transfer.code;
    char message[200];
    snprintf(message, sizeof(message), "%s", transfer.message);
    int status = wait_writer();
    if (strcmp(hex, transfer.sha)) {
        if (stream_incomplete())
            answer_error("disk", error_message);
        else
            answer_error("sha-mismatch", "The image's bytes don't match its sha256; send it again");
        return;
    }
    if (code || status) {
        char log[300], text[160] = "";
        join(log, sizeof(log), cfg.run, "write.log");
        struct buf b = {0};
        if (!read_file(log, &b, 1 << 20) && b.size) {
            size_t start = b.size > 150 ? b.size - 150 : 0;
            snprintf(text, sizeof(text), "%s", b.data + start);
            text[strcspn(text, "\n")] = 0;
        }
        free(b.data);
        fail("disk", "Writing the image failed%s%s", text[0] ? ": " : "", text[0] ? text : message);
        answer_error("disk", error_message);
        return;
    }
    if (p105_refence(message, sizeof(message))) {
        record_failure("disk", message);
        send_error("disk", message);
        return;
    }
    if (set_phase(FINISHING, message, sizeof(message))) {
        record_failure("disk", message);
        send_error("disk", message);
        return;
    }
    mark("image verified");
    struct buf b = {0};
    addf(&b, "{\"bytes\": %" PRIu64 ", \"sha256\": \"%s\"}", transfer.bytes, hex);
    send_message(OK, &b, 0);
    free(b.data);
    pthread_t thread;
    p105_finish_begin();
    if (pthread_create(&thread, NULL, finish_worker, NULL)) {
        p105_finish_end();
        fail("finish", "The finishing step could not start");
    } else {
        pthread_detach(thread);
    }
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
        kill(transfer.writer, SIGKILL);
        wait_writer();
        char message[300];
        if (p105_refence(message, sizeof(message)))
            record_failure("disk", message);
        else
            stream_incomplete();
    }
}

static void data(const unsigned char *payload, size_t size)
{
    if (size > transfer.bytes - transfer.received) {
        cut_transfer();
        answer_error("protocol", "More data than the transfer announced");
        return;
    }
    sha_update(&transfer.ctx, payload, size);
    transfer.received += size;
    if (!transfer.code && write_all(transfer.fd, payload, size)) {
        transfer.code = transfer.kind == PUT ? "too-large" : "disk";
        snprintf(transfer.message, sizeof(transfer.message), "%s",
                 transfer.kind == PUT ? "The file does not fit in the device's memory" : "The writer stopped");
    }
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

/* The finishing program inside the new root (install_device.py finish), its done-steps turned into
 * this protocol's step starts. Returns 0, or -1 with MESSAGE. */
static int run_finish(char *entry, size_t entry_size, char *message, size_t size)
{
    char log[300];
    join(log, sizeof(log), cfg.run, "finish.log");
    int pipefd[2];
    if (pipe(pipefd)) {
        snprintf(message, size, "finishing program: %s", strerror(errno));
        return -1;
    }
    char *argv[] = {"chroot", cfg.newroot, "python3", "/run/orchard/install_device.py", "finish",
                    "/run/orchard/plan.json", NULL};
    pid_t pid = fork();
    if (pid == 0) {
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
    int has_firmware = jobj(&plan, "firmware") != NULL, has_account = jobj(&plan, "account") != NULL;
    step(has_firmware ? "firmware" : has_account ? "account" : "kernel");
    FILE *events = fdopen(pipefd[0], "r");
    char line[8192], failed[256] = "", finished = 0;
    while (events && fgets(line, sizeof(line), events)) {
        struct json e;
        if (json_parse(line, strlen(line), &e))
            continue;
        const char *kind = jstr(&e, "event"), *name = jstr(&e, "step"), *state = jstr(&e, "state");
        if (kind && !strcmp(kind, "step") && name && state && !strcmp(state, "done")) {
            if (!strcmp(name, "firmware"))
                step(has_account ? "account" : "kernel");
            else if (!strcmp(name, "account"))
                step("kernel");
            else if (!strcmp(name, "platform-layer"))
                step("entry");
            else if (!strcmp(name, "boot-entry") && jstr(&e, "entry")) {
                snprintf(entry, entry_size, "%s", jstr(&e, "entry"));
                size_t n = strlen(entry);
                if (n > 5 && !strcmp(entry + n - 5, ".conf"))
                    entry[n - 5] = 0;
            }
        } else if (kind && !strcmp(kind, "error")) {
            snprintf(failed, sizeof(failed), "%s: %s", jstr(&e, "code") ? jstr(&e, "code") : "error",
                     jstr(&e, "detail") ? jstr(&e, "detail") : "");
        } else if (kind && !strcmp(kind, "finished")) {
            finished = 1;
        }
        json_free(&e);
    }
    if (events)
        fclose(events);
    int status = 0;
    while (pid > 0 && waitpid(pid, &status, 0) < 0 && errno == EINTR)
        ;
    if (pid < 0 || !WIFEXITED(status) || WEXITSTATUS(status) || !finished) {
        snprintf(message, size, "finishing program: %s", failed[0] ? failed : "it stopped without finishing");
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
    int mounted = 0, ok = 0, cancelled = p105_finish_test_pause("pause-finish-before-start");
    if (!cancelled && p105_admit_stream(message, sizeof(message))) {
        fail("disk", "%s", message);
        p105_finish_end();
        return NULL;
    }
    cancelled = cancelled || p105_finish_cancelled();
    if (!cancelled)
        step("filesystem");
    join(program, sizeof(program), cfg.tools, "tune2fs");
    char *tune[] = {program, "-U", (char *)fs_uuid, "-L", (char *)label, root_node, NULL};
    join(other, sizeof(other), cfg.tools, "resize2fs");
    char *resize[] = {other, root_node, NULL};
    char *mount_argv[] = {"/bin/sh", "-c", (char *)MOUNT, "mount", root_node, boot_node, cfg.newroot, cfg.run, NULL};
    char from[300];
    if (cancelled) {
        snprintf(message, sizeof(message), "finishing was cancelled when the USB session ended");
    } else if (run(tune)) {
        snprintf(message, sizeof(message), "filesystem: setting the root's identity and size failed");
    } else if (p105_finish_cancelled()) {
        cancelled = 1;
        snprintf(message, sizeof(message), "finishing was cancelled when the USB session ended");
    } else if (run(resize)) {
        snprintf(message, sizeof(message), "filesystem: setting the root's identity and size failed");
    } else if (p105_finish_cancelled()) {
        cancelled = 1;
        snprintf(message, sizeof(message), "finishing was cancelled when the USB session ended");
    } else if (run(mount_argv)) {
        snprintf(message, sizeof(message), "filesystem: mounting the new root failed");
        mounted = 1;     /* partly: unmount what is there */
    } else {
        mounted = 1;
        cancelled = p105_finish_test_pause("pause-finish-mounted") || p105_finish_cancelled();
        /* The finishing program and the boot-entries script it runs, from the add-on. */
        if (cancelled) {
            snprintf(message, sizeof(message), "finishing was cancelled when the USB session ended");
        } else {
            join(from, sizeof(from), cfg.tools, "install_device.py");
            int bad = copy_private(from, "install_device.py");
            join(from, sizeof(from), cfg.tools, "boot-entries");
            bad = bad || copy_private(from, "boot-entries");
            if (bad)
                snprintf(message, sizeof(message), "finishing program: the add-on lacks install_device.py or boot-entries");
            else
                ok = !run_finish(entry, sizeof(entry), message, sizeof(message));
            if (p105_finish_cancelled()) {
                cancelled = 1;
                ok = 0;
                snprintf(message, sizeof(message), "finishing was cancelled when the USB session ended");
            }
        }
    }
    /* secrets.json is the finishing program's to read and delete; it never outlives the step. */
    char secrets[300];
    join(secrets, sizeof(secrets), cfg.run, "secrets.json");
    unlink(secrets);
    if (ok && !cancelled)
        step("sync");
    char *unmount_argv[] = {"/bin/sh", "-c", (char *)UNMOUNT, "unmount", cfg.newroot, NULL};
    if (mounted && run(unmount_argv)) {
        if (is_canonical_p105()) {
            p105_mark_inspection("P105 finishing could not unmount every installed filesystem", message,
                                 sizeof(message));
            record_failure("disk", message);
            p105_finish_end();
            return NULL;
        }
        if (ok)
            snprintf(message, sizeof(message), "sync: unmounting the new root failed");
        fail("finish", "%s", message);
        return NULL;
    }
    if (p105_refence(message, sizeof(message))) {
        record_failure("disk", message);
        p105_finish_end();
        return NULL;
    }
    p105_finish_safe();
    if (cancelled || p105_finish_cancelled()) {
        if (set_phase(STREAM_INCOMPLETE, message, sizeof(message))) {
            record_failure("disk", message);
            p105_finish_end();
            return NULL;
        }
        mark("finish cancelled and storage refenced");
        p105_finish_end();
        return NULL;
    }
    if (!ok) {
        record_failure("finish", message);
        p105_finish_end();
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
    if (is_canonical_p105() && keep_private_exact("completion.json", b.data, b.size)) {
        snprintf(message, sizeof(message), "Keeping the P105 completion record failed: %s", strerror(errno));
        free(b.data);
        record_failure("disk", message);
        p105_finish_end();
        return NULL;
    }
    char *completed = strdup(b.data);
    if (!completed)
        die("completion record");
    pthread_mutex_lock(&state_lock);
    int state_bad = set_phase_locked(DONE, message, sizeof(message));
    if (!state_bad) {
        free(record);
        record = completed;
        completed = NULL;
    }
    pthread_mutex_unlock(&state_lock);
    free(completed);
    if (state_bad) {
        free(b.data);
        record_failure("disk", message);
        p105_finish_end();
        return NULL;
    }
    p105_finish_commit();
    if (p105_finish_test_pause("pause-finish-after-commit") || p105_finish_cancelled()) {
        free(b.data);
        p105_finish_end();
        return NULL;
    }
    if (p105_done_is_durable(message, sizeof(message))) {
        free(b.data);
        record_failure("disk", message);
        p105_finish_end();
        return NULL;
    }
    struct buf event = {0};
    add_text(&event, "{\"event\": \"done\", \"plan_sha256\": ");
    add_string(&event, plan_sha256);
    add_text(&event, ", \"record\": ");
    add(&event, b.data, b.size);
    add_text(&event, "}");
    emit_event(&event, 0);
    free(event.data);
    free(b.data);
    mark("installed");
    /* Let the host hear it, then hand over: the boot hook continues into the root named here. */
    output_drain(2000);
    if (p105_finish_cancelled()) {
        p105_finish_end();
        return NULL;
    }
    if (p105_done_is_durable(message, sizeof(message))) {
        record_failure("disk", message);
        p105_finish_end();
        return NULL;
    }
    char done[64];
    snprintf(done, sizeof(done), "%s\n", jstr(root, "partuuid"));
    if (write_private("done", done, strlen(done)))
        fprintf(stderr, "orchard-install-usb: writing done failed: %s\n", strerror(errno));
    p105_finish_end();
    return NULL;
}

/* --- requests ------------------------------------------------------------------------------- */

static void info(void)
{
    struct buf b = {0};
    char state_error[300] = "";
    pthread_mutex_lock(&state_lock);
    if (p105_phase_is_durable_locked(state_error, sizeof(state_error))) {
        pthread_mutex_unlock(&state_lock);
        char cleanup[300];
        if (p105_cancel_finish(cleanup, sizeof(cleanup)))
            snprintf(state_error, sizeof(state_error), "%s", cleanup);
        record_failure("disk", state_error);
        pthread_mutex_lock(&state_lock);
    }
    addf(&b, "{\"protocol\": %d, \"ecid\": ", PROTOCOL);
    add_string(&b, device_ecid[0] ? device_ecid : NULL);
    add_text(&b, ", \"board\": ");
    add_string(&b, board);
    add_text(&b, ", \"boot_id\": ");
    add_string(&b, boot_id);
    addf(&b, ", \"phase\": \"%s\"", phase_names[phase]);
    if (phase_has_plan(phase) && sha_text(plan_sha256)) {
        add_text(&b, ", \"plan_sha256\": ");
        add_string(&b, plan_sha256);
    }
    add_text(&b, ", \"staged\": [");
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
    add_text(&b, "}");
    pthread_mutex_unlock(&state_lock);
    send_message(OK, &b, 0);
    free(b.data);
    if (current_phase() == DONE && p105_completion_ready() && !exists(cfg.run, "done")) {
        output_drain(2000);
        char message[300];
        if (p105_done_is_durable(message, sizeof(message))) {
            record_failure("disk", message);
            return;
        }
        char done[64];
        snprintf(done, sizeof(done), "%s\n", jstr(jobj(&plan, "root"), "partuuid"));
        if (write_private("done", done, strlen(done)))
            fprintf(stderr, "orchard-install-usb: writing done after reconnect failed: %s\n", strerror(errno));
    }
}

static void request(int type, const unsigned char *payload, size_t size)
{
    if (type != INFO && current_phase() != FINISHING && p105_finish_pending()) {
        send_error("disk", "P105 finishing has not reached its fenced cleanup boundary; media inspection required");
        return;
    }
    if (type == DATA) {
        answer_error("protocol", "Data without a transfer");
        return;
    }
    if (type > STREAM) {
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
#define P105_LINK_READ (16u << 10)
static unsigned char link_buffer[LINK_CHUNK];
static size_t link_start, link_end;

static size_t link_read_size(void)
{
    /* P105's DWC2 loses framing with large FunctionFS requests. Its host keeps each complete
     * frame below this request; other boards retain the protocol-sized request. */
    return is_p105() ? P105_LINK_READ : sizeof(link_buffer);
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

/* Messages until the link ends. Messages are read out of whole transfers, so the host may split
 * or combine them in its transfers however it likes and needs no zero-length packets. */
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
            cut_transfer();
            output_reset(KEEP_FD, 0);
            started = current_epoch();
        }
        uint32_t length = le32(header + 4);
        int type = header[0];
        if (header[1] || header[2] || header[3] || length > MAX_PAYLOAD || type == 0 || (type & 0x80)) {
            cut_transfer();
            answer_error("protocol", "Malformed message header; send SET_INTERFACE to start a fresh session");
            /* The framing is lost: drop everything until the session starts afresh. */
            link_drop();
            while (current_epoch() == started && read(in, link_buffer, link_read_size()) > 0)
                ;
            return;
        }
        if (read_full(in, payload, length))
            break;
        if (transfer.kind && type != DATA) {
            cut_transfer();
            answer_error("protocol", "A request arrived inside a transfer; the transfer is dropped");
            continue;
        }
        if (transfer.kind)
            data(payload, length);
        else
            request(type, payload, length);
    }
    cut_transfer();
    char message[300];
    if (p105_cancel_finish(message, sizeof(message)) || p105_refence(message, sizeof(message)))
        record_failure("disk", message);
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

static void orderly_refence(void)
{
    char message[300];
    if (p105_cancel_finish(message, sizeof(message)) || p105_refence(message, sizeof(message)))
        fprintf(stderr, "orchard-install-usb: %s\n", message);
}

int main(int argc, char **argv)
{
    configure(argc, argv);
    atexit(orderly_refence);
    signal(SIGPIPE, SIG_IGN);
    umask(077);
    mkdir(cfg.run, 0700);
    identify();
    if (!identity_ok)
        fail("wrong-device", "%s", identity_problem);
    else if (publish_identity())
        die("publishing identity");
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
