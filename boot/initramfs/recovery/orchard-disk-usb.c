/* A disk on the computer as a block device here: the device side of docs/disk-protocol.md.
 *
 *   orchard-disk-usb               on the FunctionFS instance mounted at /dev/usb-ffs/disk; the
 *                                  kernel's network block device gets the disk
 *   orchard-disk-usb --test DIR    tests only: the host on the Unix socket DIR/socket (one
 *                                  connection per USB session), the kernel's side on DIR/nbd (one
 *                                  connection, made after the first session's Hello)
 *   orchard-disk-usb --test DIR --kernel
 *                                  the host on DIR/socket, the disk on the real network block device
 *
 * The kernel's network block device takes any connected socket: this program keeps one end of a
 * socket pair, gives the kernel the other, and carries the requests to the computer and its answers
 * back. Every request stays here until it is answered. When the link drops, the kernel doesn't
 * notice: its requests wait, and once the computer is back (the same disk, by its id) they are sent
 * again in their order. When requests wait and nothing comes back from the computer for a while,
 * the session is stuck (an answer lost on the way, or this side ended it): the program halts its IN
 * endpoint, the computer's read fails, and the computer starts a new session. The program never
 * exits while the gadget is up: a FunctionFS function whose ep0 closes unbinds the whole gadget,
 * serial console and all.
 * Static, no libraries but libc.
 */
#define _GNU_SOURCE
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
#include <sys/types.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>
#ifdef __linux__
#include <endian.h>
#include <sys/mman.h>
#include <sys/prctl.h>
#include <linux/genetlink.h>
#include <linux/nbd-netlink.h>
#include <linux/netlink.h>
#include <linux/usb/functionfs.h>
#endif

#define VERSION 1
#define HELLO 32
#define FFS_DIR "/dev/usb-ffs/disk"
#define REQUEST_MAGIC 0x25609513u
#define REPLY_MAGIC 0x67446698u
#define NBD_READ 0
#define NBD_WRITE 1
#define NBD_DISC 2
#define NBD_TRIM 4
#define MAX_REQUEST (32u << 20)      /* the most one request may carry; the kernel is held lower */
#define KERNEL_REQUEST (512u << 10)  /* the most the kernel is held to (max_sectors_kb) */
#define BLOCK 4096
#define ARM32_OUT_CHUNKS 1u         /* Hello answer flag */
#define ARM32_HOST_CHUNK ((8u << 10) - 16u) /* tools/crates/usb/src/disk.rs */
/* The smallest link piece (two 4 KiB pages) still takes one of the computer's ARM32 OUT chunks. */
_Static_assert(2 * 4096 > ARM32_HOST_CHUNK, "ARM32 OUT chunks must fit in one link piece");
#ifndef ARM32
#if defined(__arm__) && !defined(__aarch64__)
#define ARM32 1
#else
#define ARM32 0
#endif
#endif
/* Requests waiting this long with nothing from the computer: the session is stuck. The computer
 * answers in order and at once; its slowest answer, a flush, takes well under this. */
#define STUCK_SECONDS 15
#ifndef FUNCTIONFS_CLEAR_HALT
#define FUNCTIONFS_CLEAR_HALT _IO('g', 3)
#endif
#ifndef PR_SET_IO_FLUSHER
#define PR_SET_IO_FLUSHER 57
#endif

/* Hello's status. */
enum { ATTACHED = 0, OTHER_DISK = 1, OTHER_SIZE = 2, NOT_ATTACHED = 3 };

static struct {
    int test, kernel;
    char dir[256], run[256];
} cfg;

static void die(const char *what)
{
    fprintf(stderr, "orchard-disk-usb: %s: %s\n", what, strerror(errno));
    exit(1);
}

static void say(const char *format, ...) __attribute__((format(printf, 1, 2)));
static void say(const char *format, ...)
{
    char line[400];
    va_list args;
    va_start(args, format);
    vsnprintf(line, sizeof(line), format, args);
    va_end(args);
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    fprintf(stderr, "%ld.%02ld orchard-disk-usb: %s\n", (long)t.tv_sec, t.tv_nsec / 10000000, line);
}

static long seconds(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec;
}

static void join(char *out, size_t size, const char *dir, const char *name)
{
    if ((size_t)snprintf(out, size, "%s/%s", dir, name) >= size) {
        errno = ENAMETOOLONG;
        die(name);
    }
}

static int write_all(int fd, const void *data, size_t size)
{
    const char *p = data;
    while (size) {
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

static int read_all(int fd, void *data, size_t size)
{
    char *p = data;
    while (size) {
        ssize_t n = read(fd, p, size);
        if (n < 0 && errno == EINTR)
            continue;
        if (n <= 0)
            return -1;
        p += n;
        size -= n;
    }
    return 0;
}

/* --- the link to the computer ----------------------------------------------------------------- */

/* The most one USB transfer carries. FunctionFS copies every transfer through one buffer it
 * kmallocs whole (drivers/usb/gadget/function/f_fs.c, ffs_alloc_buffer): a 512 KiB write needs 128
 * contiguous pages, which a 512 MB device with fragmented memory often doesn't have, and the write
 * fails with ENOMEM. Two pages, an order-1 allocation, it has. A whole number of packets: the
 * computer's read goes on over the pieces and ends with the message's short last packet. */
static size_t link_piece = 2 * 4096;

/* Tests (ORCHARD_DISK_USB_SHORT_OF_MEMORY): the link fails as FunctionFS does on fragmented memory,
 * for every transfer larger than a piece and for every other one besides. */
static int short_of_memory;

static int no_buffer(size_t size)
{
    static unsigned calls;
    if (!short_of_memory)
        return 0;
    if (size > link_piece || __atomic_fetch_add(&calls, 1, __ATOMIC_RELAXED) % 2 == 0)
        return errno = ENOMEM, 1;
    return 0;
}

/* FunctionFS found no buffer for the transfer (ENOMEM), or the endpoint wasn't ready (EAGAIN):
 * nothing went out or came in. 1 after a short wait, to try the same transfer again in the same
 * session; 0 for any other error. */
static int try_again(unsigned *tries)
{
    if (errno != ENOMEM && errno != EAGAIN)
        return 0;
    static long said;
    long now = seconds();
    if (!*tries && now - __atomic_load_n(&said, __ATOMIC_RELAXED) >= 10) {
        __atomic_store_n(&said, now, __ATOMIC_RELAXED);
        say("no memory for a USB transfer right now (%s); trying it again", strerror(errno));
    }
    /* 1 ms, doubling up to 32 ms: well inside the computer's patience between pieces. */
    usleep(1000u << (*tries < 5 ? *tries : 5));
    ++*tries;
    return 1;
}

/* Writes a message to the computer in pieces; 0, or -1 with errno set once the link is gone. */
static int link_write(int fd, const void *data, size_t size)
{
    const char *p = data;
    unsigned tries = 0;
    while (size) {
        size_t piece = size < link_piece ? size : link_piece;
        ssize_t n = no_buffer(piece) ? -1 : write(fd, p, piece);
        if (n < 0 && (errno == EINTR || try_again(&tries)))
            continue;
        if (n <= 0)
            return -1;
        tries = 0;
        p += n;
        size -= n;
    }
    return 0;
}

static uint32_t get_be32(const unsigned char *p) { return (uint32_t)p[0] << 24 | p[1] << 16 | p[2] << 8 | p[3]; }
static uint64_t get_be64(const unsigned char *p) { return (uint64_t)get_be32(p) << 32 | get_be32(p + 4); }
static void put_be32(unsigned char *p, uint32_t v) { for (int i = 0; i < 4; i++) p[i] = v >> (24 - 8 * i); }
static uint32_t get_le32(const unsigned char *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }
static uint64_t get_le64(const unsigned char *p) { return get_le32(p) | (uint64_t)get_le32(p + 4) << 32; }
static void put_le32(unsigned char *p, uint32_t v) { for (int i = 0; i < 4; i++) p[i] = v >> (8 * i); }

/* When something last came from the computer. */
static long heard;

/* --- the requests still owed an answer ------------------------------------------------------- */

struct request {
    struct request *next;
    /* As the kernel sent it: the 28-byte header, then a write's bytes. It goes out in link pieces
     * of whole packets: 28 + whole blocks never fills its last packet, so the computer's read ends
     * with it. */
    unsigned char *wire;
    size_t wire_size;
    uint64_t handle;
    uint32_t type, length;
    unsigned session;              /* the session it was last sent in */
    long since;                    /* when it was last sent, or kept */
    /* Under list_lock. While sending, the kernel thread owns it and frees it if it was answered
     * meanwhile. */
    int sending, answered;
};

static pthread_mutex_t list_lock = PTHREAD_MUTEX_INITIALIZER;
static struct request *head, *tail;
static int owed;

/* Held while writing to the computer, so requests go out whole and in order. */
static pthread_mutex_t send_lock = PTHREAD_MUTEX_INITIALIZER;
static int link_fd = -1;            /* where requests go now; -1 while there is no session */
static unsigned session_number;

static int kernel_fd = -1;         /* our end of the kernel's socket */
static pthread_mutex_t reply_lock = PTHREAD_MUTEX_INITIALIZER;
static unsigned char disk_id[16];
static uint64_t disk_size;
static int attached;

/* A local trim error must not land between a read's header and its data. */
static void kernel_reply(const unsigned char reply[16], const void *data, size_t length)
{
    pthread_mutex_lock(&reply_lock);
    if (write_all(kernel_fd, reply, 16) || (length && write_all(kernel_fd, data, length)))
        say("the kernel no longer takes answers");
    pthread_mutex_unlock(&reply_lock);
}

/* Sends REQUEST in the current session unless it went out there already. Call with send_lock. */
static void send_request(struct request *r)
{
    if (link_fd < 0 || r->session == session_number)
        return;
    if (link_write(link_fd, r->wire, r->wire_size)) {
        say("the computer is gone (%s); %d requests wait", strerror(errno), owed);
        link_fd = -1;
        return;
    }
    r->session = session_number;
    __atomic_store_n(&r->since, seconds(), __ATOMIC_RELAXED);
}

/* Tests (ORCHARD_DISK_USB_LATE_SENDER_ONCE): the kernel's first request reaches the link only once
 * it has been answered, or after 5 s, so a new session's resend has it answered first. */
static int late_sender_once;

/* The kernel's requests, forever: each is kept, then sent if there is a session. */
static void *kernel_thread(void *unused)
{
    (void)unused;
    for (;;) {
        unsigned char header[28];
        if (read_all(kernel_fd, header, sizeof(header))) {
            say("the kernel closed the disk");
            return NULL;
        }
        uint32_t magic = get_be32(header), length = get_be32(header + 24);
        uint32_t type = header[6] << 8 | header[7];
        if (magic != REQUEST_MAGIC || (length > MAX_REQUEST && type != NBD_TRIM)) {
            say("the kernel sent a malformed request");
            return NULL;
        }
        if (length > MAX_REQUEST) {
            /* A trim has no payload, so the next request starts after this header. */
            unsigned char reply[16];
            put_be32(reply, REPLY_MAGIC);
            put_be32(reply + 4, EINVAL);
            memcpy(reply + 8, header + 8, 8);
            kernel_reply(reply, NULL, 0);
            continue;
        }
        struct request *r = calloc(1, sizeof(*r));
        if (!r)
            die("out of memory");
        r->handle = get_be64(header + 8);
        r->type = type;
        r->length = length;
        r->session = 0;
        r->since = seconds();
        r->wire_size = sizeof(header) + (type == NBD_WRITE ? length : 0);
        r->wire = malloc(r->wire_size);
        if (!r->wire)
            die("out of memory");
        memcpy(r->wire, header, sizeof(header));
        if (type == NBD_WRITE && read_all(kernel_fd, r->wire + sizeof(header), length)) {
            say("the kernel closed the disk mid-request");
            return NULL;
        }
        if (type != NBD_DISC) {
            r->sending = 1;
            pthread_mutex_lock(&list_lock);
            if (tail)
                tail->next = r;
            else
                head = r;
            tail = r;
            owed++;
            pthread_mutex_unlock(&list_lock);
            if (late_sender_once) {
                late_sender_once = 0;
                say("request %" PRIu64 " waits for its answer before it goes out", r->handle);
                for (int answered = 0, waited = 0; !answered && waited < 5000; waited++) {
                    usleep(1000);
                    pthread_mutex_lock(&list_lock);
                    answered = r->answered;
                    pthread_mutex_unlock(&list_lock);
                }
            }
        }
        pthread_mutex_lock(&send_lock);
        /* A session's resend may have sent it already, and its answer come. */
        pthread_mutex_lock(&list_lock);
        int answered = r->answered;
        pthread_mutex_unlock(&list_lock);
        if (!answered)
            send_request(r);
        pthread_mutex_unlock(&send_lock);
        if (type == NBD_DISC) {
            /* No answer comes: the disk is detached. Keep running, the gadget stays up. */
            free(r->wire);
            free(r);
            say("the disk was detached");
            continue;
        }
        pthread_mutex_lock(&list_lock);
        r->sending = 0;
        answered = r->answered;
        pthread_mutex_unlock(&list_lock);
        if (answered) {
            free(r->wire);
            free(r);
        }
    }
}

/* The request owed under HANDLE, or NULL. Only the session thread takes requests off the list,
 * so what this returns stays valid there. */
static struct request *find(uint64_t handle)
{
    pthread_mutex_lock(&list_lock);
    struct request *r = head;
    while (r && r->handle != handle)
        r = r->next;
    pthread_mutex_unlock(&list_lock);
    return r;
}

/* Takes R, answered, off the list. 1 if it is the caller's to free; 0 if the kernel thread is
 * still sending it and frees it once done. */
static int take(struct request *r)
{
    pthread_mutex_lock(&list_lock);
    struct request *before = NULL;
    for (struct request *p = head; p && p != r; p = p->next)
        before = p;
    if (before)
        before->next = r->next;
    else
        head = r->next;
    if (tail == r)
        tail = before;
    owed--;
    int mine = !r->sending;
    r->answered = 1;
    pthread_mutex_unlock(&list_lock);
    return mine;
}

/* --- asking the computer for a new session ------------------------------------------------- */

/* The computer only notices that a session is over when its link fails. On USB the IN endpoint,
 * opened a second time without blocking, is halted: the computer's waiting read fails, and it
 * starts a new session, whose Hello clears the halt here. In tests the session's socket is shut for
 * sending: the computer's read ends, and what it still sends arrives, as on USB. */
static pthread_mutex_t stall_lock = PTHREAD_MUTEX_INITIALIZER;
static int stall_fd = -1;
static int halted;

static void set_stall_fd(int fd)
{
    pthread_mutex_lock(&stall_lock);
    stall_fd = fd;
    pthread_mutex_unlock(&stall_lock);
}

/* 1 once the computer's link fails; 0 while there is no link to fail (unplugged); -1 while the
 * endpoint is still busy sending something, which it can't be halted in the middle of. */
static int stall(void)
{
    int done = 0;
    pthread_mutex_lock(&stall_lock);
    if (stall_fd >= 0 && cfg.test) {
        done = shutdown(stall_fd, SHUT_WR) == 0;
    } else if (stall_fd >= 0) {
        /* FunctionFS halts an endpoint read in the wrong direction, and says EBADMSG. */
        char none;
        if (read(stall_fd, &none, 0) < 0 && errno == EBADMSG) {
            done = halted = 1;
        } else if (errno == EAGAIN) {
            /* A write to the computer holds the endpoint, or it is disabled (unplugged). */
            if (pthread_mutex_trylock(&send_lock))
                done = -1;
            else
                pthread_mutex_unlock(&send_lock);
        }
    }
    pthread_mutex_unlock(&stall_lock);
    return done;
}

/* A new session: the computer reads the IN endpoint again. */
static void unstall(void)
{
    pthread_mutex_lock(&stall_lock);
    if (halted && stall_fd >= 0 && !cfg.test) {
        if (ioctl(stall_fd, FUNCTIONFS_CLEAR_HALT) == 0)
            halted = 0;
        else
            say("clearing the halt: %s", strerror(errno));
    }
    pthread_mutex_unlock(&stall_lock);
}

static long stuck_seconds = STUCK_SECONDS;

/* Requests wait, the oldest went out long ago, and nothing has come from the computer since: ask it
 * for a new session, which sends them again. Once per quiet spell. */
static void *watch_thread(void *unused)
{
    (void)unused;
    int asked = 0;
    for (;;) {
        sleep(1);
        pthread_mutex_lock(&list_lock);
        int waiting = owed;
        long since = head ? __atomic_load_n(&head->since, __ATOMIC_RELAXED) : 0;
        uint32_t type = head ? head->type : 0, length = head ? head->length : 0;
        pthread_mutex_unlock(&list_lock);
        long now = seconds(), quiet = now - __atomic_load_n(&heard, __ATOMIC_RELAXED);
        if (!waiting || now - since < stuck_seconds || quiet < stuck_seconds) {
            asked = 0;
            continue;
        }
        if (asked)
            continue;
        int stalled = stall();
        if (!stalled)
            continue;
        asked = 1;
        if (stalled < 0) {
            /* The computer can't be told: what goes to it doesn't leave this device. */
            say("nothing from the computer for %ld s while %d requests wait, and a request to it has "
                "not gone out: the USB controller isn't sending on the disk's IN endpoint", quiet, waiting);
            continue;
        }
        say("nothing from the computer for %ld s while %d requests wait (the oldest a %s of %" PRIu32
            " bytes); asking it for a new session", quiet, waiting,
            type == NBD_READ ? "read" : type == NBD_WRITE ? "write" : "request", length);
    }
    return NULL;
}

/* --- attaching the disk ---------------------------------------------------------------------- */

static void record_attached(const char *node)
{
    char path[300], temporary[310];
    join(path, sizeof(path), cfg.run, "disk");
    snprintf(temporary, sizeof(temporary), "%s.new", path);
    int fd = open(temporary, O_WRONLY | O_CREAT | O_TRUNC, 0644);
    if (fd < 0 || dprintf(fd, "%s\n", node) < 0 || close(fd) || rename(temporary, path))
        die("disk record");
}

#ifdef __linux__
/* Generic netlink, the few messages the network block device needs. */
struct nl { int fd; uint32_t seq; char buf[8192]; size_t len; };

static void nl_attr(struct nl *m, uint16_t type, const void *data, size_t size)
{
    struct nlattr *a = (struct nlattr *)(m->buf + m->len);
    a->nla_type = type;
    a->nla_len = NLA_HDRLEN + size;
    memcpy((char *)a + NLA_HDRLEN, data, size);
    m->len += NLA_ALIGN(a->nla_len);
}

static size_t nl_nest(struct nl *m, uint16_t type)
{
    size_t at = m->len;
    struct nlattr *a = (struct nlattr *)(m->buf + m->len);
    a->nla_type = type | NLA_F_NESTED;
    m->len += NLA_HDRLEN;
    return at;
}

static void nl_end(struct nl *m, size_t at)
{
    ((struct nlattr *)(m->buf + at))->nla_len = m->len - at;
}

static void nl_start(struct nl *m, uint16_t family, uint8_t command, uint8_t version)
{
    memset(m->buf, 0, sizeof(m->buf));
    struct nlmsghdr *h = (struct nlmsghdr *)m->buf;
    h->nlmsg_type = family;
    h->nlmsg_flags = NLM_F_REQUEST | NLM_F_ACK;
    h->nlmsg_seq = ++m->seq;
    struct genlmsghdr *g = NLMSG_DATA(h);
    g->cmd = command;
    g->version = version;
    m->len = NLMSG_HDRLEN + GENL_HDRLEN;
}

/* Sends the message and reads the answer into the buffer; 0, or -1 with errno set. */
static int nl_talk(struct nl *m)
{
    ((struct nlmsghdr *)m->buf)->nlmsg_len = m->len;
    if (send(m->fd, m->buf, m->len, 0) < 0)
        return -1;
    for (;;) {
        ssize_t n = recv(m->fd, m->buf, sizeof(m->buf), 0);
        if (n < 0)
            return -1;
        struct nlmsghdr *h = (struct nlmsghdr *)m->buf;
        if (!NLMSG_OK(h, (size_t)n))
            return errno = EPROTO, -1;
        if (h->nlmsg_type == NLMSG_ERROR) {
            int error = ((struct nlmsgerr *)NLMSG_DATA(h))->error;
            return error ? (errno = -error, -1) : 0;
        }
        /* The data message comes first, then the ack. Keep the data; read the ack. */
        static char keep[8192];
        memcpy(keep, m->buf, n);
        m->len = n;
        ssize_t ack = recv(m->fd, m->buf, sizeof(m->buf), 0);
        memcpy(m->buf, keep, n);
        if (ack < 0)
            return -1;
        return 0;
    }
}

/* The attribute TYPE of the answer's top level, or NULL. */
static struct nlattr *nl_find(struct nl *m, uint16_t type)
{
    struct nlmsghdr *h = (struct nlmsghdr *)m->buf;
    char *p = (char *)NLMSG_DATA(h) + GENL_HDRLEN, *end = m->buf + h->nlmsg_len;
    while (p + NLA_HDRLEN <= end) {
        struct nlattr *a = (struct nlattr *)p;
        if (a->nla_len < NLA_HDRLEN || p + a->nla_len > end)
            break;
        if ((a->nla_type & NLA_TYPE_MASK) == type)
            return a;
        p += NLA_ALIGN(a->nla_len);
    }
    return NULL;
}

/* The network block device's netlink family on a fresh socket in M, or -1. */
static int nbd_family(struct nl *m)
{
    m->fd = socket(AF_NETLINK, SOCK_RAW | SOCK_CLOEXEC, NETLINK_GENERIC);
    if (m->fd < 0)
        return -1;
    nl_start(m, GENL_ID_CTRL, CTRL_CMD_GETFAMILY, 1);
    nl_attr(m, CTRL_ATTR_FAMILY_NAME, NBD_GENL_FAMILY_NAME, sizeof(NBD_GENL_FAMILY_NAME));
    if (nl_talk(m))
        return close(m->fd), -1;
    struct nlattr *id = nl_find(m, CTRL_ATTR_FAMILY_ID);
    if (!id)
        return close(m->fd), errno = ENOENT, -1;
    return *(uint16_t *)((char *)id + NLA_HDRLEN);
}

/* The attached disk's number (nbdN), for letting it go. */
static int nbd_number = -1;

static void set_queue_limit(unsigned number, const char *attribute, unsigned value)
{
    char path[100], setting[16];
    snprintf(path, sizeof(path), "/sys/block/nbd%u/queue/%s", number, attribute);
    int length = snprintf(setting, sizeof(setting), "%u", value);
    int sys = open(path, O_WRONLY | O_CLOEXEC);
    ssize_t written = sys < 0 ? -1 : write(sys, setting, length);
    if (written != length)
        say("%s: %s (requests may be larger)", path, strerror(written < 0 ? errno : EIO));
    if (sys >= 0)
        close(sys);
}

/* Gives the kernel's network block device SOCKET as a disk of SIZE bytes; the node it became. */
static int kernel_attach(int socket_fd, uint64_t size, char *node, size_t node_size)
{
    struct nl m = {0};
    int found = nbd_family(&m);
    if (found < 0)
        return -1;
    uint16_t family = (uint16_t)found;
    nl_start(&m, family, NBD_CMD_CONNECT, NBD_GENL_VERSION);
    uint64_t block = BLOCK;
    /* Flush and FUA reach the computer's fsync; trim punches holes in the file. No timeout: a
     * request waits as long as the link is gone (the kernel logs it every 30 s). */
    uint64_t flags = 1 << 0 | 1 << 2 | 1 << 3 | 1 << 5;
    uint32_t fd = socket_fd;
    nl_attr(&m, NBD_ATTR_SIZE_BYTES, &size, sizeof(size));
    nl_attr(&m, NBD_ATTR_BLOCK_SIZE_BYTES, &block, sizeof(block));
    nl_attr(&m, NBD_ATTR_SERVER_FLAGS, &flags, sizeof(flags));
    size_t sockets = nl_nest(&m, NBD_ATTR_SOCKETS);
    size_t item = nl_nest(&m, NBD_SOCK_ITEM);
    nl_attr(&m, NBD_SOCK_FD, &fd, sizeof(fd));
    nl_end(&m, item);
    nl_end(&m, sockets);
    if (nl_talk(&m))
        return close(m.fd), -1;
    struct nlattr *index = nl_find(&m, NBD_ATTR_INDEX);
    close(m.fd);
    if (!index)
        return errno = EPROTO, -1;
    unsigned number = *(uint32_t *)((char *)index + NLA_HDRLEN);
    nbd_number = (int)number;
    snprintf(node, node_size, "/dev/nbd%u", number);
    return 0;
}

/* Lets the disk go (NBD_CMD_DISCONNECT): the kernel sends its disconnect request, which reaches
 * the computer, and the computer stops serving. For a clean shutdown, once the root is read-only. */
static int kernel_detach(void)
{
    if (nbd_number < 0)
        return errno = ENODEV, -1;
    struct nl m = {0};
    int family = nbd_family(&m);
    if (family < 0)
        return -1;
    uint32_t index = (uint32_t)nbd_number;
    nl_start(&m, (uint16_t)family, NBD_CMD_DISCONNECT, NBD_GENL_VERSION);
    nl_attr(&m, NBD_ATTR_INDEX, &index, sizeof(index));
    int failed = nl_talk(&m);
    close(m.fd);
    return failed ? -1 : 0;
}

/* Changing queue limits can wait for outstanding I/O, including the first partition scan.
 * Leave both forwarding threads free to serve it before publishing the disk. */
static void *disk_thread(void *node)
{
    /* 512 KiB per read or write keeps the queue to tens of MiB while the link is gone. */
    set_queue_limit(nbd_number, "max_sectors_kb", KERNEL_REQUEST >> 10);
    set_queue_limit(nbd_number, "discard_max_bytes", MAX_REQUEST);
    record_attached(node);

    /* The shutdown hook sends SIGUSR1 once the root is read-only. */
    sigset_t set;
    sigemptyset(&set);
    sigaddset(&set, SIGUSR1);
    for (;;) {
        int signal_number;
        if (sigwait(&set, &signal_number))
            continue;
        if (kernel_detach())
            say("letting the disk go: %s", strerror(errno));
        else
            say("letting the disk go");
    }
    return NULL;
}
#endif

static int listen_on(const char *name)
{
    char path[300];
    join(path, sizeof(path), cfg.dir, name);
    int listener = socket(AF_UNIX, SOCK_STREAM, 0);
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    if (strlen(path) >= sizeof(address.sun_path)) {
        errno = ENAMETOOLONG;
        die(path);
    }
    strcpy(address.sun_path, path);
    unlink(path);
    if (listener < 0 || bind(listener, (struct sockaddr *)&address, sizeof(address)) || listen(listener, 1))
        die(path);
    return listener;
}

/* Makes the disk the computer named: the kernel's end of a socket pair, our end kept. */
static int attach(uint64_t size)
{
    static char node[64];
    if (cfg.test && !cfg.kernel) {
        int listener = listen_on("nbd");
        record_attached("test");
        kernel_fd = accept(listener, NULL, NULL);
        close(listener);
        if (kernel_fd < 0)
            return -1;
        snprintf(node, sizeof(node), "test");
    } else {
#ifdef __linux__
        int pair[2];
        if (socketpair(AF_UNIX, SOCK_STREAM | SOCK_CLOEXEC, 0, pair))
            return -1;
        if (kernel_attach(pair[1], size, node, sizeof(node))) {
            int saved = errno;
            close(pair[0]);
            close(pair[1]);
            return errno = saved, -1;
        }
        close(pair[1]);          /* the kernel holds its own reference */
        kernel_fd = pair[0];
        pthread_t disk;
        if (pthread_create(&disk, NULL, disk_thread, node))
            die("thread");
        pthread_detach(disk);
#else
        return errno = ENOSYS, -1;
#endif
    }
    pthread_t thread;
    if (pthread_create(&thread, NULL, kernel_thread, NULL))
        die("thread");
    pthread_detach(thread);
    say("disk of %" PRIu64 " bytes attached as %s", size, node);
    return 0;
}

/* --- sessions -------------------------------------------------------------------------------- */

static pthread_mutex_t epoch_lock = PTHREAD_MUTEX_INITIALIZER;
static unsigned epoch;

static unsigned current_epoch(void)
{
    pthread_mutex_lock(&epoch_lock);
    unsigned e = epoch;
    pthread_mutex_unlock(&epoch_lock);
    return e;
}

/* What came from the computer, read in whole transfers and taken apart here. */
static struct { unsigned char *data; size_t start, end; } in;
#define IN_SIZE ((1u << 20) + 4096)

/* A read's data on its way to the kernel: as large as the kernel asks for, kept for every session.
 * It grows only if the kernel asks for more, up to MAX_REQUEST. */
static struct { unsigned char *data; size_t size; } answer_data;

/* Tests (ORCHARD_DISK_USB_NO_ROOM_ONCE): the first time the answer buffer has to grow, it can't. */
static int no_room_once;

static int fill(int fd, size_t want, unsigned started)
{
    unsigned zeros = 0, tries = 0;
    while (in.end - in.start < want) {
        if (in.start) {
            memmove(in.data, in.data + in.start, in.end - in.start);
            in.end -= in.start;
            in.start = 0;
        }
        /* Whole packets: a USB read shorter than the computer's packet would overflow. At most a
         * link piece, which also takes one of the computer's ARM32 OUT chunks whole (large
         * FunctionFS OUT requests lose framing on 32-bit DWC2). */
        size_t space = (IN_SIZE - in.end) / 512 * 512;
        if (space > link_piece)
            space = link_piece;
        ssize_t n = no_buffer(space) ? -1 : read(fd, in.data + in.end, space);
        if (current_epoch() != started)
            return -1;
        if (n < 0 && (errno == EINTR || try_again(&tries)))
            continue;
        tries = 0;
        /* FunctionFS can deliver a stray ZLP as a zero-byte read. A socket zero is EOF. */
        if (n == 0 && !cfg.test && ++zeros < 4)
            continue;
        if (n <= 0)
            return -1;
        zeros = 0;
        in.end += n;
        __atomic_store_n(&heard, seconds(), __ATOMIC_RELAXED);
    }
    return 0;
}

static int take_bytes(int fd, void *out, size_t size, unsigned started)
{
    /* A read's data can be larger than the buffer: hand it on in pieces. */
    char *p = out;
    while (size) {
        size_t piece = size < IN_SIZE / 2 ? size : IN_SIZE / 2;
        if (fill(fd, piece, started))
            return -1;
        memcpy(p, in.data + in.start, piece);
        in.start += piece;
        p += piece;
        size -= piece;
    }
    return 0;
}

/* Drops what the computer sends until the session's link ends or a new session starts: the next
 * Hello is taken at the start of a session, never from the middle of the last one's messages. */
static void drain(int from, unsigned started)
{
    while (current_epoch() == started && fill(from, in.end - in.start + 1, started) == 0)
        in.start = in.end;
}

/* One session: Hello, the requests still owed, then answers until the link goes. OUT is where
 * requests go (the IN endpoint, or the test connection). */
static void session(int from, int out)
{
    unsigned started = current_epoch();
    in.start = in.end = 0;
    unsigned char hello[HELLO], answer[HELLO] = {'O', 'R', 'D', 'K'};
    if (take_bytes(from, hello, sizeof(hello), started))
        return;
    unstall();
    put_le32(answer + 4, VERSION);
    if (memcmp(hello, "ORDK", 4) || get_le32(hello + 4) != VERSION) {
        say("not a disk Hello, or another version (%u)", get_le32(hello + 4));
        put_le32(answer + 8, NOT_ATTACHED);
        link_write(out, answer, sizeof(answer));
        return;
    }
    uint64_t size = get_le64(hello + 8);
    int status = ATTACHED;
    if (!attached) {
        if (size < BLOCK || size % BLOCK) {
            status = NOT_ATTACHED;
            say("a disk of %" PRIu64 " bytes is not whole blocks", size);
        } else if (attach(size)) {
            status = NOT_ATTACHED;
            say("attaching the disk: %s", strerror(errno));
        } else {
            memcpy(disk_id, hello + 16, 16);
            disk_size = size;
            attached = 1;
        }
    } else if (memcmp(disk_id, hello + 16, 16)) {
        status = OTHER_DISK;
    } else if (size != disk_size) {
        status = OTHER_SIZE;
    }
    put_le32(answer + 8, status);
    if (ARM32 && !cfg.test)
        put_le32(answer + 12, ARM32_OUT_CHUNKS);
    if (attached)
        memcpy(answer + 16, disk_id, 16);
    pthread_mutex_lock(&send_lock);
    if (link_write(out, answer, sizeof(answer))) {
        pthread_mutex_unlock(&send_lock);
        return;
    }
    if (status != ATTACHED) {
        pthread_mutex_unlock(&send_lock);
        say("refused the computer's disk (status %d); waiting for another session", status);
        drain(from, started);
        return;
    }
    /* Everything still owed, in its order, then whatever the kernel sends next. */
    link_fd = out;
    session_number++;
    pthread_mutex_lock(&list_lock);
    int resend = owed;
    for (struct request *r = head; r && link_fd >= 0; r = r->next)
        send_request(r);
    pthread_mutex_unlock(&list_lock);
    pthread_mutex_unlock(&send_lock);
    say("session %u: the computer serves the disk%s", session_number, resend ? "; owed requests sent again" : "");
    int ask = 0;
    for (;;) {
        unsigned char reply[16];
        if (take_bytes(from, reply, sizeof(reply), started))
            break;
        if (get_be32(reply) != REPLY_MAGIC) {
            say("the computer sent a malformed answer; asking it for a new session");
            ask = 1;
            break;
        }
        uint32_t error = get_be32(reply + 4);
        struct request *r = find(get_be64(reply + 8));
        if (!r) {
            say("an answer for nothing owed; asking it for a new session");
            ask = 1;
            break;
        }
        size_t length = r->type == NBD_READ && !error ? r->length : 0;
        if (length > answer_data.size) {
            unsigned char *more = no_room_once ? NULL : realloc(answer_data.data, length);
            no_room_once = 0;
            if (!more) {
                say("no memory for a %zu-byte answer; asking it for a new session", length);
                ask = 1;
                break;
            }
            answer_data.data = more;
            answer_data.size = length;
        }
        if (length && take_bytes(from, answer_data.data, length, started))
            break;          /* cut off mid-answer: still owed, for the next session */
        if (take(r)) {
            free(r->wire);
            free(r);
        }
        kernel_reply(reply, answer_data.data, length);
    }
    pthread_mutex_lock(&send_lock);
    if (link_fd == out)
        link_fd = -1;
    pthread_mutex_unlock(&send_lock);
    /* The computer still waits on this session; without this, both sides would wait. What it still
     * sends belongs to this session: an answer's data, answers already on their way. */
    if (ask && current_epoch() == started) {
        stall();
        drain(from, started);
    }
    pthread_mutex_lock(&list_lock);
    int waiting = owed;
    pthread_mutex_unlock(&list_lock);
    say("session %u ended; %d requests wait for the computer", session_number, waiting);
}

static void serve_socket(void)
{
    int listener = listen_on("socket");
    say("ready");
    for (;;) {
        int fd = accept(listener, NULL, NULL);
        if (fd < 0) {
            if (errno == EINTR)
                continue;
            die("accept");
        }
        pthread_mutex_lock(&epoch_lock);
        epoch++;
        pthread_mutex_unlock(&epoch_lock);
        set_stall_fd(fd);
        /* As on USB, a session that ends with the link still up is followed by another on it. */
        char next;
        do
            session(fd, fd);
        while (recv(fd, &next, 1, MSG_PEEK) > 0);
        pthread_mutex_lock(&send_lock);
        if (link_fd == fd)
            link_fd = -1;
        pthread_mutex_unlock(&send_lock);
        set_stall_fd(-1);
        close(fd);
    }
}

#ifdef __linux__
/* The interface: vendor class 0xff, subclass 0x4f, protocol 0x02, bulk OUT then bulk IN. */
struct speed {
    struct usb_interface_descriptor interface;
    struct usb_endpoint_descriptor_no_audio out, in;
} __attribute__((packed));

static struct speed speed(unsigned packet)
{
    struct speed s = {
        .interface = {.bLength = sizeof(s.interface), .bDescriptorType = USB_DT_INTERFACE, .bNumEndpoints = 2,
                      .bInterfaceClass = 0xff, .bInterfaceSubClass = 0x4f, .bInterfaceProtocol = 0x02, .iInterface = 1},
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
            if (events[i].type == FUNCTIONFS_ENABLE || events[i].type == FUNCTIONFS_DISABLE) {
                /* A new configuration, SET_INTERFACE or a replug: a fresh session either way. */
                pthread_mutex_lock(&epoch_lock);
                epoch++;
                pthread_mutex_unlock(&epoch_lock);
                say(events[i].type == FUNCTIONFS_ENABLE ? "computer attached" : "computer detached");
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
        char name[sizeof("Orchard Disk")];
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
    memcpy(strings.name, "Orchard Disk", sizeof(strings.name));
    static int ep0;
    ep0 = open(FFS_DIR "/ep0", O_RDWR | O_CLOEXEC);
    if (ep0 < 0 || write(ep0, &descriptors, sizeof(descriptors)) != sizeof(descriptors) ||
        write(ep0, &strings, sizeof(strings)) != sizeof(strings))
        die("FunctionFS descriptors");
    int out = open(FFS_DIR "/ep1", O_RDONLY | O_CLOEXEC), in_ep = open(FFS_DIR "/ep2", O_WRONLY | O_CLOEXEC);
    if (out < 0 || in_ep < 0)
        die("FunctionFS endpoints");
    int halt = open(FFS_DIR "/ep2", O_RDWR | O_NONBLOCK | O_CLOEXEC);
    if (halt < 0)
        say("FunctionFS IN endpoint for halting: %s (a stuck session waits for a replug)", strerror(errno));
    set_stall_fd(halt);
    pthread_t thread;
    pthread_create(&thread, NULL, ep0_thread, &ep0);
    say("ready");
    for (;;) {
        session(out, in_ep);
        usleep(50000);      /* not attached: reads fail until the computer enables the interface */
    }
}
#endif

int main(int argc, char **argv)
{
    if (argc >= 3 && !strcmp(argv[1], "--test") && (argc == 3 || (argc == 4 && !strcmp(argv[3], "--kernel")))) {
        cfg.test = 1;
        cfg.kernel = argc == 4;
        snprintf(cfg.dir, sizeof(cfg.dir), "%s", argv[2]);
        join(cfg.run, sizeof(cfg.run), argv[2], "run");
    } else if (argc == 1) {
        snprintf(cfg.run, sizeof(cfg.run), "/run/orchard");
    } else {
        fputs("usage: orchard-disk-usb [--test DIR [--kernel]]\n", stderr);
        return 2;
    }
    signal(SIGPIPE, SIG_IGN);
    mkdir(cfg.run, 0755);
    in.data = malloc(IN_SIZE);
    answer_data.size = KERNEL_REQUEST;
    answer_data.data = malloc(answer_data.size);
    if (!in.data || !answer_data.data)
        die("out of memory");
    long page = sysconf(_SC_PAGESIZE);
    if (page >= 4096 && page % 512 == 0)
        link_piece = 2 * (size_t)page;
    /* Tests wait less for a stuck session, can be short of memory, and can hold a request back. */
    const char *stuck = getenv("ORCHARD_DISK_USB_STUCK");
    if (cfg.test && stuck && atol(stuck) > 0)
        stuck_seconds = atol(stuck);
    short_of_memory = cfg.test && getenv("ORCHARD_DISK_USB_SHORT_OF_MEMORY");
    late_sender_once = cfg.test && getenv("ORCHARD_DISK_USB_LATE_SENDER_ONCE");
    no_room_once = cfg.test && getenv("ORCHARD_DISK_USB_NO_ROOM_ONCE");

#ifdef __linux__
    /* The disk may be the system's root: this program must never wait on it to page itself in or
     * on the kernel freeing memory for it. */
    if (!cfg.test || cfg.kernel) {
        /* Its argv[0] starting with '@' keeps systemd from killing it at shutdown, as the root's
         * storage daemon; it stays until the device powers off. */
        if (argv[0][0] && argv[0][0] != '@')
            argv[0][0] = '@';
        sigset_t set;
        sigemptyset(&set);
        sigaddset(&set, SIGUSR1);
        pthread_sigmask(SIG_BLOCK, &set, NULL);
        if (mlockall(MCL_CURRENT | MCL_FUTURE))
            say("mlockall: %s", strerror(errno));
        if (prctl(PR_SET_IO_FLUSHER, 1, 0, 0, 0))
            say("PR_SET_IO_FLUSHER: %s", strerror(errno));
    }
#endif
    /* After SIGUSR1 is blocked: it belongs to the disk thread. */
    heard = seconds();
    pthread_t watcher;
    if (pthread_create(&watcher, NULL, watch_thread, NULL))
        die("thread");
    pthread_detach(watcher);
    if (cfg.test)
        serve_socket();
#ifdef __linux__
    serve_usb();
#else
    fputs("orchard-disk-usb: FunctionFS needs Linux; use --test DIR\n", stderr);
#endif
    return 1;
}
