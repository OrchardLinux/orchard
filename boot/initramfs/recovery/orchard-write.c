/* Restore a zstd stream of disk blocks onto a device, as the map says; the installer's only tool.
 *
 *   orchard-write [--resume] TARGET MAP BYTES SHA256 < STREAM
 *
 * MAP holds "START COUNT" lines of 4 KiB blocks in stream order. BYTES and SHA256 describe the
 * compressed stream. One thread reads, hashes and decodes while the other writes, so a slow disk and
 * a slow stream don't wait for each other. Exit 0 only if the stream was complete and its hash matched
 * and everything reached the device. Static: it needs nothing from what it runs on.
 */
#define _GNU_SOURCE
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <inttypes.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <sysexits.h>
#include <time.h>
#include <unistd.h>
#include <zstd.h>
#ifdef __linux__
#include <linux/fs.h>
#include <sys/ioctl.h>
#endif

#define BLOCK 4096
#define PIECE (4u << 20)
#define DEPTH 8
#define FLUSH_EVERY (16u << 20)
#define WRITE_RUN (64u << 10)

struct piece { unsigned char *data; size_t size; };
struct mapping { uint64_t offset, bytes; };
static struct piece ring[DEPTH];
static unsigned head, tail, used;
static int finished, failed;
static pthread_mutex_t lock = PTHREAD_MUTEX_INITIALIZER;
static pthread_cond_t changed = PTHREAD_COND_INITIALIZER;
static uint64_t declared;
static unsigned long long received;
static unsigned long long read_ops, write_ops;
static char expected[65], actual[65];

/* SHA-256, FIPS 180-4. */
static const uint32_t K[64] = {
    0x428a2f98,0x71374491,0xb5c0fbcf,0xe9b5dba5,0x3956c25b,0x59f111f1,0x923f82a4,0xab1c5ed5,0xd807aa98,0x12835b01,
    0x243185be,0x550c7dc3,0x72be5d74,0x80deb1fe,0x9bdc06a7,0xc19bf174,0xe49b69c1,0xefbe4786,0x0fc19dc6,0x240ca1cc,
    0x2de92c6f,0x4a7484aa,0x5cb0a9dc,0x76f988da,0x983e5152,0xa831c66d,0xb00327c8,0xbf597fc7,0xc6e00bf3,0xd5a79147,
    0x06ca6351,0x14292967,0x27b70a85,0x2e1b2138,0x4d2c6dfc,0x53380d13,0x650a7354,0x766a0abb,0x81c2c92e,0x92722c85,
    0xa2bfe8a1,0xa81a664b,0xc24b8b70,0xc76c51a3,0xd192e819,0xd6990624,0xf40e3585,0x106aa070,0x19a4c116,0x1e376c08,
    0x2748774c,0x34b0bcb5,0x391c0cb3,0x4ed8aa4a,0x5b9cca4f,0x682e6ff3,0x748f82ee,0x78a5636f,0x84c87814,0x8cc70208,
    0x90befffa,0xa4506ceb,0xbef9a3f7,0xc67178f2};
static uint32_t state[8] = {0x6a09e667,0xbb67ae85,0x3c6ef372,0xa54ff53a,0x510e527f,0x9b05688c,0x1f83d9ab,0x5be0cd19};
static unsigned char partial[64];
static size_t partial_size;
static unsigned long long hashed;
#define ROR(x, n) (((x) >> (n)) | ((x) << (32 - (n))))

static void sha_blocks(const unsigned char *p, size_t blocks)
{
    while (blocks--) {
        uint32_t w[64], s[8];
        for (int i = 0; i < 16; i++)
            w[i] = (uint32_t)p[i * 4] << 24 | p[i * 4 + 1] << 16 | p[i * 4 + 2] << 8 | p[i * 4 + 3];
        for (int i = 16; i < 64; i++)
            w[i] = w[i - 16] + (ROR(w[i - 15], 7) ^ ROR(w[i - 15], 18) ^ w[i - 15] >> 3) + w[i - 7] +
                   (ROR(w[i - 2], 17) ^ ROR(w[i - 2], 19) ^ w[i - 2] >> 10);
        memcpy(s, state, sizeof(s));
        for (int i = 0; i < 64; i++) {
            uint32_t t1 = s[7] + (ROR(s[4], 6) ^ ROR(s[4], 11) ^ ROR(s[4], 25)) + ((s[4] & s[5]) ^ (~s[4] & s[6])) + K[i] + w[i];
            uint32_t t2 = (ROR(s[0], 2) ^ ROR(s[0], 13) ^ ROR(s[0], 22)) + ((s[0] & s[1]) ^ (s[0] & s[2]) ^ (s[1] & s[2]));
            s[7] = s[6]; s[6] = s[5]; s[5] = s[4]; s[4] = s[3] + t1;
            s[3] = s[2]; s[2] = s[1]; s[1] = s[0]; s[0] = t1 + t2;
        }
        for (int i = 0; i < 8; i++)
            state[i] += s[i];
        p += 64;
    }
}

static void sha_update(const unsigned char *p, size_t n)
{
    hashed += n;
    if (partial_size) {
        size_t take = n < 64 - partial_size ? n : 64 - partial_size;
        memcpy(partial + partial_size, p, take);
        partial_size += take; p += take; n -= take;
        if (partial_size < 64)
            return;
        sha_blocks(partial, 1);
        partial_size = 0;
    }
    sha_blocks(p, n / 64);
    p += n & ~(size_t)63; n &= 63;
    memcpy(partial, p, n);
    partial_size = n;
}

static void sha_final(char *hex)
{
    unsigned long long bits = hashed * 8;
    unsigned char pad[72] = {0x80};
    size_t pad_size = (partial_size < 56 ? 56 : 120) - partial_size;
    sha_update(pad, pad_size);
    for (int i = 0; i < 8; i++)
        pad[i] = bits >> (56 - i * 8);
    sha_update(pad, 8);
    for (int i = 0; i < 8; i++)
        sprintf(hex + i * 8, "%08x", state[i]);
}

static void fail(const char *message)
{
    fprintf(stderr, "orchard-write: %s\n", message);
    pthread_mutex_lock(&lock);
    failed = 1;
    pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&lock);
}

static int give(unsigned char *data, size_t size)
{
    pthread_mutex_lock(&lock);
    while (used == DEPTH && !failed)
        pthread_cond_wait(&changed, &lock);
    if (failed) {
        pthread_mutex_unlock(&lock);
        return -1;
    }
    ring[tail] = (struct piece){data, size};
    tail = (tail + 1) % DEPTH;
    used++;
    pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&lock);
    return 0;
}

static unsigned char *alloc_piece(void)
{
    void *piece;
    return posix_memalign(&piece, BLOCK, PIECE) ? NULL : piece;
}

static void *reader(void *unused)
{
    (void)unused;
    size_t in_size = ZSTD_DStreamInSize();
    unsigned char *input = malloc(in_size);
    ZSTD_DStream *stream = ZSTD_createDStream();
    size_t last = 1;
    unsigned char *out = alloc_piece();
    size_t out_used = 0;

    if (!input || !stream || !out)
        return fail("out of memory"), NULL;
    ZSTD_initDStream(stream);
    for (;;) {
        ssize_t got = read(STDIN_FILENO, input, in_size);
        if (got < 0 && errno == EINTR)
            continue;
        if (got < 0)
            return fail(strerror(errno)), NULL;
        if (got == 0)
            break;
        received += got;
        if (received > declared)
            return fail("the stream is longer than declared"), NULL;
        sha_update(input, got);
        ZSTD_inBuffer in = {input, (size_t)got, 0};
        while (in.pos < in.size) {
            ZSTD_outBuffer o = {out, PIECE, out_used};
            last = ZSTD_decompressStream(stream, &o, &in);
            if (ZSTD_isError(last))
                return fail(ZSTD_getErrorName(last)), NULL;
            out_used = o.pos;
            if (out_used == PIECE) {
                if (give(out, out_used))
                    return NULL;
                out = alloc_piece();
                if (!out)
                    return fail("out of memory"), NULL;
                out_used = 0;
            }
        }
    }
    if (last != 0)
        return fail("the stream ended inside a frame"), NULL;
    if (out_used % BLOCK)
        return fail("the stream ended inside a mapped block"), NULL;
    if (out_used && give(out, out_used))
        return NULL;
    sha_final(actual);
    pthread_mutex_lock(&lock);
    finished = 1;
    pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&lock);
    return NULL;
}

/* The next piece, or NULL at the end of a good stream. */
static struct piece *next_piece(struct piece *slot)
{
    pthread_mutex_lock(&lock);
    while (!used && !finished && !failed)
        pthread_cond_wait(&changed, &lock);
    if (failed || !used) {
        pthread_mutex_unlock(&lock);
        return NULL;
    }
    *slot = ring[head];
    head = (head + 1) % DEPTH;
    used--;
    pthread_cond_broadcast(&changed);
    pthread_mutex_unlock(&lock);
    return slot;
}

static double now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec + t.tv_nsec / 1e9;
}

static void io_error(const char *operation, uint64_t offset, int error)
{
    fprintf(stderr, "orchard-write: %s at byte offset %" PRIu64 " (block %" PRIu64 "): %s\n",
            operation, offset, offset / BLOCK, strerror(error));
    _exit(EX_IOERR);
}

static void read_at(int fd, unsigned char *data, size_t size, uint64_t offset)
{
    while (size) {
        ssize_t got = pread(fd, data, size, offset);
        read_ops++;
        if (got < 0 && errno == EINTR)
            continue;
        if (got <= 0)
            io_error("comparison read failed", offset, got ? errno : EIO);
        data += got;
        size -= got;
        offset += got;
    }
}

static void write_at(int fd, const unsigned char *data, size_t size, uint64_t offset)
{
    while (size) {
        ssize_t put = pwrite(fd, data, size, offset);
        write_ops++;
        if (put < 0 && errno == EINTR)
            continue;
        if (put < 0)
            io_error("write failed", offset, errno);
        if (!put || put % BLOCK)
            io_error("short write failed", offset + put, EIO);
        data += put;
        size -= put;
        offset += put;
    }
}

static int decimal(const char *line, size_t length, size_t *position, uint64_t *value)
{
    size_t at = *position;
    if (at == length || !isdigit((unsigned char)line[at]))
        return -1;
    uint64_t parsed = 0;
    while (at < length && isdigit((unsigned char)line[at])) {
        unsigned digit = line[at++] - '0';
        if (parsed > (UINT64_MAX - digit) / 10)
            return -1;
        parsed = parsed * 10 + digit;
    }
    *position = at;
    *value = parsed;
    return 0;
}

static int target_length(int fd, uint64_t *bytes)
{
    struct stat status;
    if (fstat(fd, &status))
        return -1;
    if (S_ISREG(status.st_mode)) {
        if (status.st_size < 0) {
            errno = EOVERFLOW;
            return -1;
        }
        *bytes = status.st_size;
        return 0;
    }
#ifdef __linux__
    if (S_ISBLK(status.st_mode) && !ioctl(fd, BLKGETSIZE64, bytes))
        return 0;
#endif
    off_t end = lseek(fd, 0, SEEK_END);
    if (end < 0)
        return -1;
    *bytes = end;
    return 0;
}

static int load_map(FILE *map, uint64_t target_bytes, struct mapping **result, size_t *count)
{
    char *line = NULL;
    size_t capacity = 0, allocated = 0;
    uint64_t previous_end = 0, total = 0;
    *result = NULL;
    *count = 0;
    for (;;) {
        ssize_t length = getline(&line, &capacity, map);
        if (length < 0)
            break;
        size_t at = 0;
        while (at < (size_t)length && isspace((unsigned char)line[at]))
            at++;
        uint64_t start, blocks;
        if (decimal(line, length, &at, &start))
            goto malformed;
        size_t separator = at;
        while (at < (size_t)length && isspace((unsigned char)line[at]))
            at++;
        if (at == separator || decimal(line, length, &at, &blocks))
            goto malformed;
        while (at < (size_t)length && isspace((unsigned char)line[at]))
            at++;
        if (at != (size_t)length)
            goto malformed;
        if (!blocks || start < previous_end) {
            fprintf(stderr, "orchard-write: the map's ranges are out of order\n");
            goto bad;
        }
        if (blocks > UINT64_MAX - start || start > UINT64_MAX / BLOCK || blocks > UINT64_MAX / BLOCK) {
            fprintf(stderr, "orchard-write: a map range overflows\n");
            goto bad;
        }
        uint64_t offset = start * BLOCK, bytes = blocks * BLOCK;
        if (offset > target_bytes || bytes > target_bytes - offset) {
            fprintf(stderr, "orchard-write: a map range is outside the target\n");
            goto bad;
        }
        if (bytes > UINT64_MAX - total) {
            fprintf(stderr, "orchard-write: the mapped byte count overflows\n");
            goto bad;
        }
        if (*count == allocated) {
            if (allocated > SIZE_MAX / 2 / sizeof(**result)) {
                fprintf(stderr, "orchard-write: the map is too large\n");
                goto bad;
            }
            allocated = allocated ? allocated * 2 : 16;
            struct mapping *grown = realloc(*result, allocated * sizeof(**result));
            if (!grown) {
                fprintf(stderr, "orchard-write: out of memory\n");
                goto bad;
            }
            *result = grown;
        }
        (*result)[(*count)++] = (struct mapping){offset, bytes};
        previous_end = start + blocks;
        total += bytes;
    }
    free(line);
    if (ferror(map)) {
        fprintf(stderr, "orchard-write: reading the map failed: %s\n", strerror(errno));
        free(*result);
        return -1;
    }
    return 0;

malformed:
    fprintf(stderr, "orchard-write: the map contains malformed numbers\n");
bad:
    free(line);
    free(*result);
    *result = NULL;
    *count = 0;
    return -1;
}

static int decimal_argument(const char *text, uint64_t *value)
{
    size_t position = 0, length = strlen(text);
    return decimal(text, length, &position, value) || position != length;
}

int main(int argc, char **argv)
{
    int arg = 1;
    bool resume = false;
    if (argc > 1 && !strcmp(argv[1], "--resume")) {
        resume = true;
        arg++;
    }
    if (argc - arg != 4 || strlen(argv[arg + 3]) != 64) {
        fputs("usage: orchard-write [--resume] TARGET MAP BYTES SHA256 < STREAM\n", stderr);
        return 2;
    }
    if (decimal_argument(argv[arg + 2], &declared)) {
        fputs("orchard-write: BYTES is not an unsigned decimal integer\n", stderr);
        return 2;
    }
    strcpy(expected, argv[arg + 3]);
    int mode = resume ? O_RDWR : O_WRONLY;
    int fd;
#ifdef O_DIRECT
    fd = open(argv[arg], mode | O_DIRECT);
    bool buffered = fd < 0 && (errno == EINVAL || errno == EOPNOTSUPP);
    if (buffered)
        fd = open(argv[arg], mode);
#else
    fd = open(argv[arg], mode);
#endif
    FILE *map = fopen(argv[arg + 1], "r");
    if (fd < 0 || !map) {
        perror("orchard-write");
        return 1;
    }
    uint64_t target_bytes;
    if (target_length(fd, &target_bytes)) {
        perror("orchard-write: target size");
        return 1;
    }
    struct mapping *mappings;
    size_t mapping_count;
    if (load_map(map, target_bytes, &mappings, &mapping_count))
        return 1;
    fclose(map);
    unsigned char *existing = resume ? alloc_piece() : NULL;
    if (resume && !existing) {
        fputs("orchard-write: out of memory\n", stderr);
        return 1;
    }
    pthread_t thread;
    int thread_error = pthread_create(&thread, NULL, reader, NULL);
    if (thread_error) {
        fprintf(stderr, "orchard-write: starting decoder thread failed: %s\n", strerror(thread_error));
        free(mappings);
        return 1;
    }
    double started = now(), writing = 0, reading = 0, flushing = 0;
    unsigned long long compared = 0, skipped = 0, written_bytes = 0, dirty = 0, flushes = 0;
    struct piece slot = {0}, *current = NULL;
    size_t position = 0;
    uint64_t last_block = 0;
    for (size_t range = 0; range < mapping_count; range++) {
        uint64_t offset = mappings[range].offset, left = mappings[range].bytes;
        while (left) {
            if (!current || position == current->size) {
                if (current)
                    free(current->data);
                current = next_piece(&slot);
                position = 0;
                if (!current) {
                    fail(failed ? "stopped" : "the stream ended before the map did");
                    return 1;
                }
            }
            size_t size = current->size - position;
            if (size > left)
                size = left;
            if (resume) {
                double before = now();
                read_at(fd, existing, size, offset);
                reading += now() - before;
                compared += size;
                size_t at = 0;
                while (at < size) {
                    size_t unit = size - at < BLOCK ? size - at : BLOCK;
                    if (!memcmp(existing + at, current->data + position + at, unit)) {
                        skipped += unit;
                        at += unit;
                        continue;
                    }
                    size_t run = at;
                    size_t limit = WRITE_RUN;
                    if (FLUSH_EVERY - dirty < limit)
                        limit = FLUSH_EVERY - dirty;
                    at += unit;
                    while (at < size && at - run < limit) {
                        unit = size - at < BLOCK ? size - at : BLOCK;
                        if (!memcmp(existing + at, current->data + position + at, unit))
                            break;
                        at += unit;
                    }
                    before = now();
                    write_at(fd, current->data + position + run, at - run, offset + run);
                    last_block = offset + at - BLOCK;
                    writing += now() - before;
                    written_bytes += at - run;
                    dirty += at - run;
                    if (dirty >= FLUSH_EVERY) {
                        before = now();
                        if (fsync(fd))
                            io_error("checkpoint flush failed", last_block, errno);
                        flushing += now() - before;
                        flushes++;
                        dirty = 0;
                    }
                }
            } else {
                double before = now();
                write_at(fd, current->data + position, size, offset);
                last_block = offset + size - BLOCK;
                writing += now() - before;
                written_bytes += size;
                dirty += size;
                if (dirty >= FLUSH_EVERY) {
                    before = now();
                    if (fsync(fd))
                        io_error("checkpoint flush failed", last_block, errno);
                    flushing += now() - before;
                    flushes++;
                    dirty = 0;
                }
            }
            position += size; offset += size; left -= size;
        }
    }
    if ((current && position != current->size) || next_piece(&slot)) {
        fail("the stream is longer than the map");
        return 1;
    }
    pthread_join(thread, NULL);
    if (failed)
        return 1;
    if (received != declared || strcmp(actual, expected)) {
        fprintf(stderr, "orchard-write: stream differs: %llu bytes, %s\n", received, actual);
        return 1;
    }
    double before = now();
    if (fsync(fd))
        io_error("final flush failed", last_block, errno);
    flushing += now() - before;
    flushes++;
    printf("{\"bytes\": %llu, \"compared_bytes\": %llu, \"skipped_bytes\": %llu, "
           "\"written_bytes\": %llu, \"read_ops\": %llu, \"write_ops\": %llu, \"flushes\": %llu, "
           "\"total_s\": %.2f, \"read_s\": %.2f, \"write_s\": %.2f, \"flush_s\": %.2f}\n",
           received, compared, skipped, written_bytes, read_ops, write_ops, flushes,
           now() - started, reading, writing, flushing);
    free(mappings);
    free(existing);
    return 0;
}
